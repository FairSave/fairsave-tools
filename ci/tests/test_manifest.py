"""Отчёты матриц и следующий манифест."""
import copy
import json
import os
import unittest
from unittest import mock

from support import BTBN, NOW, OURS, PINS, Case, built, published
import fslib
import legs
import make_manifest

PREFIX = f'{OURS}tools-2/'
DEC = 'autobuild-2026-12-31-12-40'


def report(entry, artifact='7'):
    return json.dumps({'artifact': artifact, 'entry': entry})


def windows(tag=DEC, platform='windows-x86_64'):
    e = built('ffmpeg', '9.1-btbn20261231', platform)
    e['archive'] = dict(e['archive'], urls=[f'{BTBN}{tag}/a.zip'])
    return e


def needs(macos=(), denos=(), win=(), results=None, **reports):
    """Как toJSON(needs): назначенные платформы и ответы job'ов (build_macos={платформа: ответ}); кто промолчал — упал."""
    outputs = {'label': 'fs2', 'ffmpeg': '9.1', 'deno': '2.9.9',
               'macos_matrix': json.dumps([{'platform': p} for p in macos]),
               'deno_matrix': json.dumps([{'platform': p} for p in denos]),
               'windows_matrix': json.dumps([dict(platform=p, candidates=DEC) for p in win])}
    out = {'plan': {'result': 'success', 'outputs': outputs}}
    for job, planned in (('build-macos', macos), ('pin-windows', win), ('pin-deno', denos)):
        given = reports.get(job.replace('-', '_'), {})
        done = 'success' if len(given) == len(planned) else 'failure'
        out[job] = {'result': done if planned else 'skipped',
                    'outputs': {legs.output(p): r for p, r in given.items()}}
    for job, result in (results or {}).items():
        out[job]['result'] = result
    return out


class Отчёты(Case):
    def test_все_назначенные_отчитались(self):
        mac, win, deno = built('ffmpeg', '9.1-fs2', 'macos-aarch64'), windows(), built('deno', '2.9.9', 'macos-aarch64')
        got = legs.collect(needs(
            macos=['macos-aarch64'], win=['windows-x86_64'], denos=['macos-aarch64'],
            build_macos={'macos-aarch64': report(mac, '11')}, pin_windows={'windows-x86_64': report(win, '12')},
            pin_deno={'macos-aarch64': report(deno, '')}))
        self.assertEqual(got, ([mac, win, deno], ['11', '12']))
        self.assertEqual(legs.collect(needs()), ([], []), 'переподпись: собирать нечего')

    def test_упавшая_платформа_остальных_не_держит(self):
        mac = built('ffmpeg', '9.1-fs2', 'macos-aarch64')
        with mock.patch.object(fslib, 'gh_warning') as warning:
            got = legs.collect(needs(macos=['macos-aarch64', 'macos-x86_64'], win=['windows-x86_64'],
                                     build_macos={'macos-aarch64': report(mac)}))
        self.assertEqual(got, ([mac], ['7']))
        self.assertEqual([call.args[0] for call in warning.call_args_list],
                         ['build-macos: macos-x86_64 did not pass, what is published for it stays',
                          'pin-windows: windows-x86_64 did not pass, what is published for it stays'])

    def test_отказы(self):
        mac = built('ffmpeg', '9.1-fs2', 'macos-aarch64')
        one = dict(macos=['macos-aarch64'])
        cases = [
            ('was planned and reported nothing', dict(one, results={'build-macos': 'success'})),
            ('nobody planned', dict(one, build_macos={'macos-aarch64': report(dict(mac, version='9.1-fs3'))})),
            ('nobody planned', dict(one, build_macos={'macos-aarch64': report(dict(mac, platform='macos-x86_64'))})),
            ('nobody planned', dict(one, build_macos={'macos-aarch64': report(dict(mac, name='deno'))})),
            ('nobody planned', dict(win=['windows-x86_64'],
                                    pin_windows={'windows-x86_64': report(windows('autobuild-2026-11-30-12-45'))})),
        ]
        for needle, given in cases:
            with self.subTest(needle):
                self.refuses(needle, legs.collect, needs(**given))

    def test_выход_job_читается_обратно(self):
        d = self.tmp()
        entry, out = os.path.join(d, 'e.json'), os.path.join(d, 'output')
        fslib.dump_json(windows(), entry)
        with mock.patch.dict(os.environ, GITHUB_OUTPUT=out), \
                mock.patch('sys.argv', ['legs.py', 'windows-x86_64', '12', entry]):
            legs.main()
        name, _, value = fslib.read_text(out).strip().partition('=')
        self.assertEqual(name, 'leg_windows_x86_64')
        self.assertEqual(json.loads(value), {'artifact': '12', 'entry': windows()})


class Манифест(Case):
    def build(self, entries, cur=None, serial=2):
        return make_manifest.build(cur or published(), entries, serial, PREFIX, PINS, NOW)

    def test_запись_сборщика_становится_записью_релиза(self):
        m = self.build([built('ffmpeg', '9.1-fs2', 'macos-aarch64'), built('deno', '2.9.9', 'macos-aarch64')])
        self.assertEqual((m['serial'], m['issued'], m['expires']), (2, NOW, NOW + PINS['valid_days'] * 86400))
        ffmpeg = m['components'][0]
        self.assertEqual(ffmpeg['archive']['urls'], [f'{PREFIX}ffmpeg-9.1-fs2-macos-aarch64.zip'])
        self.assertEqual(ffmpeg['source'], f'{PREFIX}ffmpeg-9.1.tar.xz')
        self.assertFalse({'canary', 'source_file'} & set(ffmpeg))
        self.assertEqual(set(ffmpeg['archive']), {'urls', 'size', 'sha256'})
        self.assertEqual(list(ffmpeg)[:6], ['name', 'version', 'reports', 'platform', 'min_app', 'min_os'])
        # Новые — первыми, остальное перенесено как есть
        self.assertEqual([(c['name'], c['version'], c['platform']) for c in m['components']][:2],
                         [('ffmpeg', '9.1-fs2', 'macos-aarch64'), ('deno', '2.9.9', 'macos-aarch64')])
        kept = [c for c in published()['components'] if (c['name'], c['platform']) not in
                (('ffmpeg', 'macos-aarch64'), ('deno', 'macos-aarch64'))]
        self.assertEqual(m['components'][2:], kept)

    def test_зеркало_идёт_вторым_адресом(self):
        deno = built('deno', '2.9.9', 'macos-aarch64')
        upstream = deno['archive']['urls']
        deno['archive'] = dict(deno['archive'], file='deno.zip')
        self.assertEqual(self.build([deno])['components'][0]['archive']['urls'], upstream + [PREFIX + 'deno.zip'])

    def test_прежняя_запись_остаётся_для_тех_кому_новая_не_подойдёт(self):
        def versions(entry, *older):
            cur = dict(published(), components=list(older) or published()['components'][:1])
            return [c['version'] for c in self.build([entry], cur)['components']]
        old = published()['components'][0]
        same = built('ffmpeg', '9.1-fs2', 'macos-aarch64')
        higher = built('ffmpeg', '9.1-fs2', 'macos-aarch64', min_os='13.0')
        self.assertEqual(versions(same), ['9.1-fs2'])
        self.assertEqual(versions(higher), ['9.1-fs2', '9.1-fs1'])
        self.assertEqual(versions(built('ffmpeg', '9.1-fs2', 'macos-aarch64', min_app='1.0.0')), ['9.1-fs2', '9.1-fs1'])
        many = [dict(old, version=f'9.0-fs{n}') for n in (4, 3, 2, 1)]
        self.assertEqual(versions(higher, *many), ['9.1-fs2', '9.0-fs4', '9.0-fs3'], f'не больше {PINS["keep_old"]}')
        known = copy.deepcopy(PINS)
        known['ffmpeg']['known_bad'] = ['9.0']
        kept = make_manifest.build(dict(published(), components=many), [higher], 2, PREFIX, known, NOW)
        self.assertEqual([c['version'] for c in kept['components']], ['9.1-fs2'], 'плохую не держим и запасной')

    def test_плохая_уходит_если_есть_кому_её_заменить(self):
        pins = copy.deepcopy(PINS)
        pins['ffmpeg']['known_bad'] = ['9.1']
        pins['windows']['known_bad']['windows-x86_64'] = ['autobuild-2026-11-30-12-45']

        def ffmpegs(new):
            m = make_manifest.build(published(), new, 2, PREFIX, pins, NOW)
            return {c['platform']: c['version'] for c in m['components'] if c['name'] == 'ffmpeg'}
        was = ffmpegs([])
        self.assertEqual(was['windows-x86_64'], '9.1-btbn20261130', 'другой нет — остаётся')
        new = [built('ffmpeg', '9.0.3-fs2', 'macos-aarch64', min_os='13.0'), windows()]
        self.assertEqual(ffmpegs(new), dict(was, **{'macos-aarch64': '9.0.3-fs2', 'windows-x86_64': '9.1-btbn20261231'}))

    def test_отказы(self):
        fine = built('ffmpeg', '9.1-fs2', 'macos-aarch64')
        self.refuses('did not pass a canary', self.build, [{k: v for k, v in fine.items() if k != 'canary'}])
        self.refuses('did not pass a canary', self.build, [dict(fine, canary='yes')])
        self.refuses('two new entries', self.build, [fine, dict(fine, version='9.1-fs3')])
        self.refuses('start a new run', self.build, [fine], serial=3)

    def test_платформа_без_ffmpeg_или_deno_видна(self):
        full = published()
        self.assertEqual(make_manifest.missing_targets(full, PINS), [])
        for gone in (('ffmpeg', 'windows-aarch64'), ('deno', 'macos-x86_64')):
            left = [c for c in full['components'] if (c['name'], c['platform']) != gone]
            self.assertEqual(make_manifest.missing_targets(dict(full, components=left), PINS), [gone])


class Шаг(Case):
    """make_manifest.py целиком: NEEDS из окружения, выходы шага."""

    def run_step(self, given, *extra, cur=None, pins=PINS):
        d = self.tmp()
        current, out, output = (os.path.join(d, n) for n in ('current.json', 'next.json', 'output'))
        fslib.dump_json(cur or published(), current)
        with mock.patch.dict(os.environ, NEEDS=json.dumps(given), GITHUB_OUTPUT=output), \
                mock.patch.object(make_manifest.policy, 'load', return_value=pins), \
                mock.patch.object(make_manifest, 'recount') as recount:
            make_manifest.main(['--current', current, '--serial', '2', '--url-prefix', PREFIX, '--out', out, *extra])
        recount.assert_called_once_with(legs.collect(given)[0], pins)
        return fslib.read_text(output), fslib.load_json(out)

    def test_подписывать_есть_что_только_при_новом_составе_или_переподписи(self):
        self.assertEqual(self.run_step(needs(win=['windows-x86_64']))[0], 'changed=false\nartifacts=\n')
        self.assertEqual(self.run_step(needs(), '--heartbeat', 'true')[0], 'changed=true\nartifacts=\n')
        new = needs(win=['windows-x86_64'], pin_windows={'windows-x86_64': report(windows())})
        output, m = self.run_step(new, '--heartbeat', 'false')
        self.assertEqual(output, 'changed=true\nartifacts=7\n')
        self.assertEqual(m['components'][0]['version'], '9.1-btbn20261231')

    def test_без_инструмента_для_платформы_не_идёт_дальше(self):
        cur = published()
        cur['components'] = [c for c in cur['components'] if c['name'] != 'deno']
        self.refuses('deno for macos-aarch64, deno for macos-x86_64', self.run_step, needs(), cur=cur)


if __name__ == '__main__':
    unittest.main()
