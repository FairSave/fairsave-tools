#!/usr/bin/env python3
"""Структурная проверка .github/workflows/tools-release.yml — то, что легко сломать правкой:

  * граф: plan -> {build-macos, pin-windows, pin-deno} -> make-manifest -> sign -> verify -> publish;
  * ключ подписи живёт ТОЛЬКО в job sign: environment «release» и секреты TOOLS_MINISIGN_* —
    больше нигде; права по умолчанию пустые, contents: write — только у publish;
  * каждое действие прибито полным SHA коммита (теги можно передвинуть);
  * ${{ inputs.* }} не подставляется прямо в run: (инъекция шаблона) — только через env;
  * sign/verify/publish явно требуют успеха предыдущего job: при пропущенном предке
    success() по умолчанию пропустил бы и их (поведение GitHub для транзитивных needs);
    sign ещё и changed == 'true' от make-manifest: тот же состав — запроса одобрения нет;
  * сборка macOS задаёт MACOSX_DEPLOYMENT_TARGET и прибитую Xcode (DEVELOPER_DIR из
    ci/pins.json через матрицу): без неё байты зависят от умолчания образа раннера;
  * `| tee` — только с pipefail (`shell: bash` или `set -o pipefail`): run: по
    умолчанию — bash -e без pipefail, и код шага — код tee, то есть 0 при любом
    отказе проверки перед одобрением (ревью r1).
Нужен PyYAML (pip install pyyaml); без него — код 2.

Использование: check_workflow.py [.github/workflows/tools-release.yml]
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT = os.path.join(os.path.dirname(HERE), '.github', 'workflows', 'tools-release.yml')

EXPECTED_NEEDS = {
    'plan': set(),
    'build-macos': {'plan'},
    'pin-windows': {'plan'},
    'pin-deno': {'plan'},
    'make-manifest': {'plan', 'build-macos', 'pin-windows', 'pin-deno'},
    'sign': {'plan', 'make-manifest'},
    'verify': {'plan', 'sign'},
    'publish': {'plan', 'verify'},
}
RUNNERS = {'ubuntu-24.04', 'macos-15', 'macos-15-intel', 'windows-2025', 'windows-11-arm'}


def load(path):
    try:
        import yaml
    except ImportError:
        print('check_workflow: PyYAML is not installed', file=sys.stderr)
        sys.exit(2)

    class Loader(yaml.SafeLoader):
        pass
    # YAML 1.1 читает ключ `on:` как True — для проверки нужен текст.
    Loader.yaml_implicit_resolvers = {k: [r for r in v if r[0] != 'tag:yaml.org,2002:bool']
                                      for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()}
    with open(path, encoding='utf-8') as f:
        return yaml.load(f, Loader=Loader)


def problems(wf, text):
    p = []
    jobs = wf.get('jobs', {})
    if set(jobs) != set(EXPECTED_NEEDS):
        p.append(f'jobs are {sorted(jobs)}, expected {sorted(EXPECTED_NEEDS)}')
    if wf.get('permissions') != {}:
        p.append('top-level permissions must be {} (each job asks for what it needs)')
    trig = wf.get('on', {})
    if 'schedule' not in trig or 'workflow_dispatch' not in trig:
        p.append('triggers must be schedule + workflow_dispatch')
    if 'pull_request' in trig or 'pull_request_target' in trig:
        p.append('no pull_request triggers: the release workflow never runs PR code')
    if (wf.get('concurrency') or {}).get('cancel-in-progress') not in (False, 'false'):
        p.append('concurrency.cancel-in-progress must be false (serials must not race)')
    for name, job in jobs.items():
        needs = job.get('needs', [])
        needs = {needs} if isinstance(needs, str) else set(needs)
        if name in EXPECTED_NEEDS and needs != EXPECTED_NEEDS[name]:
            p.append(f'{name}: needs {sorted(needs)}, expected {sorted(EXPECTED_NEEDS[name])}')
        perms = job.get('permissions')
        if perms is None:
            p.append(f'{name}: no explicit permissions')
        elif perms.get('contents') == 'write' and name != 'publish':
            p.append(f'{name}: contents: write outside publish')
        env_name = job.get('environment')
        if (env_name == 'release') != (name == 'sign'):
            p.append(f'{name}: environment {env_name!r} (only sign runs in "release")')
        runner = str(job.get('runs-on', ''))
        if not (runner in RUNNERS or runner.startswith('${{ matrix.')):
            p.append(f'{name}: unexpected runner {runner!r}')
        if 'timeout-minutes' not in job:
            p.append(f'{name}: no timeout-minutes')
        for i, step in enumerate(job.get('steps', [])):
            uses = step.get('uses')
            if uses and not re.fullmatch(r'[\w.-]+/[\w./-]+@[0-9a-f]{40}', uses):
                p.append(f'{name} step {i}: {uses} is not pinned to a full commit SHA')
            run = step.get('run', '')
            if re.search(r'\$\{\{\s*(inputs|github\.event)\.', run):
                p.append(f'{name} step {i}: ${{{{ inputs.* }}}} directly in run: (template injection) - pass it via env')
            if 'secrets.' in str(step.get('env', {})) and name != 'sign':
                p.append(f'{name} step {i}: secrets outside the sign job')
            pipefail = re.search(r'(?m)^\s*set\b[^\n#]*\bpipefail\b', run)
            if re.search(r'\|\s*tee\b', run) and step.get('shell') != 'bash' and not pipefail:
                p.append(f'{name} step {i}: `| tee` without pipefail hides the exit code - use shell: bash or set -o pipefail')
        if name in ('sign', 'verify', 'publish'):
            prev = {'sign': 'make-manifest', 'verify': 'sign', 'publish': 'verify'}[name]
            cond = str(job.get('if', ''))
            if f"needs.{prev}.result == 'success'" not in cond or '!cancelled()' not in cond:
                p.append(f"{name}: if must be !cancelled() && needs.{prev}.result == 'success'")
            # Ревью r2: состав тот же и переподписывать рано (кандидат BtbN отвергнут) —
            # подписывать нечего; без этого условия владелец получал запрос одобрения каждый день
            if name == 'sign' and "needs.make-manifest.outputs.changed == 'true'" not in cond:
                p.append("sign: if must also require needs.make-manifest.outputs.changed == 'true' "
                         "(the same content as published - nothing to sign)")
    mac = jobs.get('build-macos', {})
    if (mac.get('env') or {}).get('MACOSX_DEPLOYMENT_TARGET') != '11.0':
        p.append('build-macos: MACOSX_DEPLOYMENT_TARGET must be "11.0"')
    if re.sub(r'\s', '', str((mac.get('env') or {}).get('DEVELOPER_DIR', ''))) != '${{matrix.developer_dir}}':
        p.append('build-macos: DEVELOPER_DIR must be ${{ matrix.developer_dir }} (the Xcode pinned in ci/pins.json)')
    if text.count('secrets.TOOLS_MINISIGN_KEY') != 1 or text.count('secrets.TOOLS_MINISIGN_PASSWORD') != 1:
        p.append('the signing secrets must appear exactly once (in the sign job)')
    return p


def main(argv=None):
    path = (argv or sys.argv[1:] or [DEFAULT])[0]
    with open(path, encoding='utf-8') as f:
        text = f.read()
    p = problems(load(path), text)
    for x in p:
        print(f'WORKFLOW: {x}')
    if not p:
        print(f'workflow OK: {path}')
    return 1 if p else 0


if __name__ == '__main__':
    sys.exit(main())
