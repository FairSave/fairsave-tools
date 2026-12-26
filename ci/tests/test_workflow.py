"""Правила workflow: то, что легко сломать правкой и не заметить до выпуска."""
import os
import re
import unittest

from support import PINS, REPO, Case, fslib, policy, published
import legs
import plan

try:
    import yaml
except ImportError:
    if os.environ.get('CI'):
        raise
    yaml = None

WORKFLOWS = os.path.join(REPO, '.github', 'workflows')
LIVE = policy.load()
NEEDS = {
    'checks': set(), 'plan': {'checks'}, 'attention': {'plan'},
    'build-macos': {'plan'}, 'pin-windows': {'plan'}, 'pin-deno': {'plan'},
    'make-manifest': {'plan', 'build-macos', 'pin-windows', 'pin-deno'},
    'sign': {'plan', 'make-manifest'}, 'publish': {'plan', 'make-manifest', 'sign'},
}
CONDITIONS = {  # success() по умолчанию ложно, если пропущен хоть один предок
    'attention': "needs.plan.outputs.attention != ''",
    'make-manifest': "${{ !cancelled() && needs.plan.outputs.publish == 'true' }}",
    'sign': "${{ !cancelled() && needs.make-manifest.result == 'success' && "
            "needs.make-manifest.outputs.changed == 'true' }}",
    'publish': "${{ !cancelled() && needs.sign.result == 'success' }}",
}
SECRETS = ('TOOLS_MINISIGN_KEY', 'TOOLS_MINISIGN_PASSWORD')


def common(wf):
    """Для любого workflow репозитория."""
    if wf.get('permissions') != {}:
        yield 'top-level permissions must be {}'
    if 'pull_request_target' in wf[True]:  # YAML 1.1 читает ключ on как true
        yield 'pull_request_target runs foreign code with our rights'
    for name, job in wf['jobs'].items():
        if 'permissions' not in job:
            yield f'{name}: no explicit permissions'
        if 'timeout-minutes' not in job and 'uses' not in job:
            yield f'{name}: no timeout'
        for step in [job, *job.get('steps', [])]:
            uses, run = step.get('uses', ''), step.get('run', '')
            if uses and not re.fullmatch(r'\./\.github/workflows/[\w-]+\.yml|[\w.-]+/[\w./-]+@[0-9a-f]{40}', uses):
                yield f'{name}: {uses} is not pinned to a commit'
            if uses.startswith('actions/checkout@') and step.get('with', {}).get('persist-credentials') is not False:
                yield f'{name}: checkout leaves the token in the working copy'
            if '${{' in run:
                yield f'{name}: an expression inside run: becomes code - pass it via env'
            if re.search(r'\|\s*tee\b', run):
                yield f'{name}: tee hides the exit code of the command before it'


def release(wf, text):
    """Для tools-release.yml."""
    jobs = wf['jobs']
    if set(wf[True]) != {'schedule', 'workflow_dispatch'}:
        yield 'a release starts by schedule or by hand'
    if wf['concurrency'].get('cancel-in-progress') is not True:
        yield 'a run that waits for approval would hold the queue'
    needs = {name: {job['needs']} if isinstance(job.get('needs'), str) else set(job.get('needs', []))
             for name, job in jobs.items()}
    if needs != NEEDS:
        yield f'needs: {needs}'
    for name, job in jobs.items():
        if job.get('permissions') != {'contents': 'write' if name == 'publish' else 'read'}:
            yield f'{name}: only publish writes, and only contents'
        if (job.get('environment') == 'release') != (name == 'sign'):
            yield f'{name}: only sign runs in the release environment'
        if name in CONDITIONS and job.get('if') != CONDITIONS[name]:
            yield f'{name}: if must be {CONDITIONS[name]}'
        for step in job.get('steps', []):
            if step.get('uses', '').startswith('actions/download-artifact@') and 'artifact-ids' not in step['with']:
                yield f'{name}: an artifact taken by name may be another one'
            if 'secrets.' in str(step) and name != 'sign':
                yield f'{name}: secrets outside sign'
    for secret in SECRETS:
        if text.count(f'secrets.{secret}') != 1:
            yield f'{secret} must be used exactly once'
    if jobs['build-macos']['env'].get('DEVELOPER_DIR') != '${{ matrix.developer_dir }}':
        yield 'build-macos: the Xcode comes from ci/pins.json'
    # Необъявленный выход читается как пустая строка: и план, и отчёты матриц пропали бы молча
    d = plan.decide(published(), LIVE, 0, {'ffmpeg': [], 'deno': [], 'btbn': [], 'moved': None})
    planned = set(d) - {'reasons', 'days_left'}
    if set(jobs['plan']['outputs']) != planned:
        yield f'plan: outputs must be {sorted(planned)}'
    for job, targets in (('build-macos', LIVE['ffmpeg']['targets']), ('pin-windows', LIVE['windows']['targets']),
                         ('pin-deno', LIVE['deno']['targets'])):
        if set(jobs[job]['outputs']) != {legs.output(t['platform']) for t in targets}:
            yield f'{job}: outputs must be the platforms of ci/pins.json'


def fields(value):
    """Поля политики без значений, пояснений и ключей, которые вписывает владелец."""
    if not isinstance(value, dict):
        return type(value).__name__
    return {k: '…' if k in ('known_sha256', 'known_bad') else fields(v) for k, v in value.items() if k[0] != '_'}


def problems(name, text):
    wf = yaml.safe_load(text)
    found = list(common(wf))
    return found + list(release(wf, text)) if name == 'tools-release.yml' else found


class Политика(Case):
    def test_живая_и_снятая_для_тестов_одного_вида(self):
        self.assertEqual(fields(LIVE), fields(PINS), 'обновите fixtures/pins-….json')


@unittest.skipUnless(yaml, 'нужен PyYAML (ci/tests/requirements.txt)')
class Workflow(Case):
    def setUp(self):
        self.texts = {n: fslib.read_text(os.path.join(WORKFLOWS, n)) for n in sorted(os.listdir(WORKFLOWS))}

    def test_правила_соблюдены(self):
        self.assertEqual(sorted(self.texts), ['checks.yml', 'tools-release.yml'])
        for name, text in self.texts.items():
            self.assertEqual(problems(name, text), [], name)
        self.assertEqual(len({re.search(r'RUST_TOOLCHAIN: "(.+)"', t).group(1) for t in self.texts.values()}), 1)

    def test_каждая_поломка_ловится(self):
        good = self.texts['tools-release.yml']
        plan_reads = 'timeout-minutes: 10\n    permissions:\n      contents: read'
        for needle, old, new in (
            ('only sign runs', '    environment: release\n', ''),
            ('is not pinned to a commit', 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1', 'actions/checkout@v7'),
            ('leaves the token', '          persist-credentials: false\n', '          fetch-depth: 1\n'),
            ('becomes code', '--force-ffmpeg "$FORCE_FFMPEG"', '--force-ffmpeg "${{ inputs.force_ffmpeg }}"'),
            ('plan: only publish writes', plan_reads, plan_reads.replace('read', 'write')),
            ('no explicit permissions', plan_reads, 'timeout-minutes: 10'),
            ('hold the queue', 'cancel-in-progress: true', 'cancel-in-progress: false'),
            ('the Xcode comes from', '      DEVELOPER_DIR: ${{ matrix.developer_dir }}\n', ''),
            ('sign: if must be', " && needs.make-manifest.outputs.changed == 'true' }}", ' }}'),
            ('taken by name', '          artifact-ids: ${{ needs.sign.outputs.signature }}\n', '          name: signature\n'),
            ('hides the exit code', 'ci/check-release.sh --unsigned\n', 'ci/check-release.sh --unsigned | tee out.txt\n'),
            ('must be used exactly once', 'KEY: ${{ secrets.TOOLS_MINISIGN_KEY }}', 'KEY: ""'),
            ('secrets outside sign', 'GH_TOKEN: ${{ github.token }}\n    steps:\n',
             'GH_TOKEN: ${{ github.token }}\n    steps:\n      - run: "true"\n        env: {K: "${{ secrets.X }}"}\n'),
            ('plan: outputs must be', '      label: ${{ steps.plan.outputs.label }}\n', ''),
            ('pin-windows: outputs must be', '      leg_windows_aarch64: ${{ steps.leg.outputs.leg_windows_aarch64 }}\n', ''),
            ('needs:', 'needs: [plan, make-manifest, sign]', 'needs: [plan, sign]'),
            ('starts by schedule or by hand', '  workflow_dispatch:\n', '  pull_request:\n  workflow_dispatch:\n'),
        ):
            with self.subTest(needle):
                self.assertIn(old, good)
                got = problems('tools-release.yml', good.replace(old, new, 1))
                self.assertTrue([p for p in got if needle in p], got)


if __name__ == '__main__':
    unittest.main()
