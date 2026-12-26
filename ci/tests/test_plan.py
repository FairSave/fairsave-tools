"""План выпуска: что собирать и прибивать при таких upstream, политике и опубликованном манифесте."""
import copy
import os
import unittest
from unittest import mock

from support import BTBN, NOW, OURS, PINS, TODAY, Case, fx, published
import btbn
import fslib
import plan
import policy

OCT, NOV, DEC = 'autobuild-2026-10-31-12-59', 'autobuild-2026-11-30-12-45', 'autobuild-2026-12-31-12-40'
WINDOWS = ['windows-x86_64', 'windows-aarch64']
UPSTREAM = {'ffmpeg': ['9.1'], 'deno': [('2.9.8', 49.0)], 'btbn': [(NOV, 10.5, WINDOWS), (OCT, 40.5, WINDOWS)],
            'moved': None}
MACOS = ['macos-aarch64', 'macos-x86_64']


def steady(**over):
    """Опубликовано всё, что предлагает UPSTREAM."""
    m = published()
    for c in m['components']:
        c['archive']['urls'] = [u.replace('https://github.com/BtbN/FFmpeg-Builds/releases/download/', BTBN)
                                for u in c['archive']['urls']]
    m['expires'] = NOW + 100 * 86400
    return dict(m, **over)


def without(m, name, platform):
    return dict(m, components=[c for c in m['components'] if (c['name'], c['platform']) != (name, platform)])


def bad(component, value):
    """Политика, в которой версия (для Windows — тег обеих платформ) числится плохой."""
    pins = copy.deepcopy(PINS)
    known = pins[component]['known_bad']
    if component == 'windows':
        for platform in pins['windows']['btbn_arch']:
            known.setdefault(platform, []).append(value)
    else:
        known.append(value)
    return pins


class План(Case):
    def decide(self, cur=None, pins=PINS, forced=None, heartbeat=False, **upstream):
        return plan.decide(cur or steady(), pins, NOW, dict(UPSTREAM, **upstream), forced, heartbeat)

    def легли(self, d):
        """Что назначено: {компонент: (версия, платформы)}, у Windows — {платформа: кандидаты}."""
        got = {}
        for name, matrix in (('ffmpeg', 'macos_matrix'), ('deno', 'deno_matrix')):
            if d[matrix]:
                got[name] = (d[name], [t['platform'] for t in d[matrix]])
        if d['windows_matrix']:
            got['windows'] = {t['platform']: t['candidates'].split() for t in d['windows_matrix']}
        return got

    def test_что_назначает(self):
        four = [t['platform'] for t in PINS['deno']['targets']]
        no_arm_deno = without(steady(), 'deno', 'windows-aarch64')
        rolled_back = steady()
        for c in rolled_back['components']:
            if c['name'] == 'deno':
                c['version'] = '2.9.7'
        spare = steady()
        spare['components'].append(dict(spare['components'][0], version='9.0.3-fs1', min_os='10.15'))
        both = lambda *tags: {p: list(tags) for p in WINDOWS}
        cases = [
            ('всё свежее', {}, {}),
            ('запасная запись для старых систем новой сборки не просит', dict(cur=spare), {}),
            ('новая версия FFmpeg', dict(ffmpeg=['9.1.1', '9.1']), {'ffmpeg': ('9.1.1', MACOS)}),
            ('плохая версия FFmpeg без замены', dict(pins=bad('ffmpeg', '9.1')), {}),
            ('плохая 9.1.1 опубликована не была', dict(pins=bad('ffmpeg', '9.1.1'), ffmpeg=['9.1.1', '9.1']), {}),
            ('новый deno отлежался', dict(deno=[('2.9.9', 2.9)]), {'deno': ('2.9.9', four)}),
            ('новый deno ещё свежий', dict(deno=[('2.9.9', 0.6), ('2.9.8', 49.0)]), {}),
            ('возраст неизвестен — не берём', dict(deno=[('2.9.9', None), ('2.9.8', 49.0)]), {}),
            ('свежий deno по слову владельца', dict(forced={'deno': '2.9.9'}), {'deno': ('2.9.9', four)}),
            ('deno нет на одной платформе', dict(cur=no_arm_deno, deno=[('2.9.9', 0.6), ('2.9.8', 49.0)]),
             {'deno': ('2.9.8', ['windows-aarch64'])}),
            ('откат: опубликованный deno плохой', dict(pins=bad('deno', '2.9.8'), deno=[('2.9.8', 49.0), ('2.9.7', 85.0)]),
             {'deno': ('2.9.7', four)}),
            ('откат не отменяется следующим планом',
             dict(cur=rolled_back, pins=bad('deno', '2.9.8'), deno=[('2.9.8', 56.0), ('2.9.7', 92.0)]), {}),
            ('BtbN переехал: та же сборка по новому адресу', dict(cur=dict(published(), expires=NOW + 100 * 86400)),
             {'windows': both(NOV)}),
            ('новая сборка BtbN', dict(btbn=[(DEC, 8.0, WINDOWS), (NOV, 40.0, WINDOWS)]), {'windows': both(DEC)}),
            ('новая сборка BtbN только для одной платформы', dict(btbn=[(DEC, 8.0, WINDOWS[:1]), (NOV, 40.0, WINDOWS)]),
             {'windows': {'windows-x86_64': [DEC]}}),
            ('свежая сборка BtbN ждёт', dict(btbn=[(DEC, 1.0, WINDOWS), (NOV, 32.0, WINDOWS)]), {}),
            ('откат: опубликованная сборка BtbN плохая', dict(pins=bad('windows', NOV)), {'windows': both(OCT)}),
            ('в прежнем теге BtbN нашей линии нет', dict(pins=bad('windows', NOV), btbn=[(NOV, 10.5, WINDOWS), (OCT, 40.5, [])]),
             {}),
            ('тег BtbN по слову владельца', dict(forced={'windows': OCT}), {'windows': both(OCT)}),
        ]
        for name, given, want in cases:
            with self.subTest(name):
                d = self.decide(**given)
                self.assertEqual(self.легли(d), want, d['reasons'])
                self.assertEqual((d['serial'], d['label'], d['publish']), (2, 'fs2', bool(want)))

    def test_сумма_ffmpeg_только_у_известной_версии(self):
        d = self.decide(cur=without(steady(), 'ffmpeg', 'macos-aarch64'))
        self.assertEqual(d['ffmpeg_sha256'], PINS['ffmpeg']['known_sha256']['9.1'])
        self.assertEqual(self.decide(ffmpeg=['9.1.1'])['ffmpeg_sha256'], '')

    def test_конец_срока_и_просьба_владельца_переподписывают_тот_же_состав(self):
        for given in (dict(cur=steady(expires=NOW + 10 * 86400)), dict(heartbeat=True)):
            d = self.decide(**given)
            self.assertEqual((self.легли(d), d['heartbeat'], d['publish']), ({}, True, True))

    def test_старая_версия_по_слову_владельца_предупреждает(self):
        for forced, needle in (({'deno': '2.9.7'}, 'list 2.9.8 in known_bad'), ({'windows': OCT}, f'list {NOV} in known_bad')):
            with mock.patch.object(fslib, 'gh_warning') as warning:
                self.decide(forced=forced)
            self.assertIn(needle, warning.call_args.args[0])

    def test_по_слову_владельца_берётся_не_всё(self):
        for needle, forced, pins in (
            ('deno 2.9.7 is in known_bad', {'deno': '2.9.7'}, bad('deno', '2.9.7')),
            ('ffmpeg 9.1 is in known_bad', {'ffmpeg': '9.1'}, bad('ffmpeg', '9.1')),
            (f'windows-x86_64: {OCT} is in known_bad', {'windows': OCT}, bad('windows', OCT)),
            ('daily builds', {'windows': 'autobuild-2026-12-09-12-43'}, PINS),  # проживёт две недели
        ):
            with self.subTest(needle):
                self.refuses(needle, self.decide, pins=pins, forced=forced)

    def test_что_само_не_поправится(self):
        early = NOW - 5 * 86400  # 6 декабря: ноябрьская сборка ещё может выйти
        for name, now, given, want in (
            ('всё на месте', NOW, {}, []),
            ('прежний тег без нашей линии', NOW, dict(btbn=[(NOV, 10.5, WINDOWS), (OCT, 40.5, [])]), []),
            ('один deno ещё без архива', NOW, dict(deno=[('2.9.9', None), ('2.9.8', 49.0)]), []),
            ('ноябрьская ещё впереди', early, dict(btbn=[(OCT, 35.5, WINDOWS)]), []),
            ('ноябрьской так и нет', NOW, dict(btbn=[(OCT, 40.5, WINDOWS)]), ['FFmpeg-Builds has no build of 2026-11']),
            ('тегов нет', NOW, dict(btbn=[]), ['FFmpeg-Builds has no build of 2026-11']),
            ('в новом теге нет нашей линии', NOW, dict(btbn=[(NOV, 10.5, WINDOWS[:1]), (OCT, 40.5, WINDOWS)]),
             [f'{NOV} of BtbN has no 9.1 build for windows-aarch64']),
            ('BtbN переехал', NOW, dict(btbn=[], moved='https://github.com/Other/FFmpeg-Builds'),
             ['has moved to https://github.com/Other/FFmpeg-Builds: update windows.repo']),
            ('листинг ffmpeg.org пуст', NOW, dict(ffmpeg=[]), ['lists no FFmpeg 9.1']),
            ('тегов deno нет', NOW, dict(deno=[]), ['the newest releases of denoland/deno have no archive']),
            ('deno переименовал архивы', NOW, dict(deno=[('2.9.9', None), ('2.9.8', None), ('2.9.7', 85.0)]),
             ['the newest releases of denoland/deno have no archive']),
            ('плохую нечем заменить', NOW, dict(pins=bad('ffmpeg', '9.1')),
             [f'ffmpeg 9.1-fs1 for {p} is known bad and stays published' for p in MACOS]),
            ('плохую заменит этот прогон', NOW, dict(pins=bad('windows', NOV)), []),
        ):
            with self.subTest(name):
                pins = given.pop('pins', PINS)
                got = plan.decide(steady(), pins, now, dict(UPSTREAM, **given))['attention']
                self.assertEqual(len(got), len(want), got)
                for line, needle in zip(got, want):
                    self.assertIn(needle, line)

    def test_плохая_запасная_запись_уходит_отдельным_выпуском(self):
        spare = steady()
        spare['components'].append(dict(spare['components'][0], version='9.0.3-fs1', min_os='10.15'))
        d = self.decide(cur=spare, pins=bad('ffmpeg', '9.0.3'))
        self.assertEqual((self.легли(d), d['publish'], d['attention']), ({}, True, []))
        self.assertEqual(d['reasons'], [f'ffmpeg 9.0.3-fs1 for {spare["components"][0]["platform"]}: known bad, dropped'])

    def test_сводка(self):
        text = plan.summary(self.decide(deno=[('2.9.9', 0.6), ('2.9.8', 49.0)]), dict(UPSTREAM, deno=[('2.9.9', 0.6)]))
        self.assertIn('serial 2, the published one expires in 100 days', text)
        self.assertIn('deno 2.9.9 waits: 0.6 of 2 days old', text)
        self.assertIn('- nothing to do', plan.summary(self.decide(), UPSTREAM))

    def test_выходы_шага(self):
        d = self.tmp()
        current, output = os.path.join(d, 'current.json'), os.path.join(d, 'output')
        fslib.dump_json(steady(), current)
        with mock.patch.object(policy, 'load', return_value=bad('ffmpeg', '9.1')), \
                mock.patch.object(plan, 'fetch_upstream', return_value=UPSTREAM), \
                mock.patch.object(plan.time, 'time', return_value=NOW), \
                mock.patch.dict(os.environ, GITHUB_OUTPUT=output):
            plan.main(['--current', current])
        got = dict(line.split('=', 1) for line in fslib.read_text(output).splitlines())
        self.assertEqual((got['serial'], got['macos_matrix'], got['publish'], got['heartbeat']), ('2', '[]', 'false', 'false'))
        self.assertEqual(got['attention'].count(' is known bad and stays published'), 2)
        self.assertIn('; ', got['attention'])

    def test_принудительная_версия_проверяется_до_сети(self):
        for args in (['--force-deno', 'v2.9.9'], ['--force-ffmpeg', '9.1; rm'], ['--force-windows', 'latest']):
            self.refuses('does not look like', plan.main, ['--current', 'x.json', *args])


class Upstream(Case):
    def test_версии_из_снятых_ответов(self):
        html = ''.join(f'<a {h}>' for h in fx('ffmpeg-releases-hrefs-2026-12-09.txt').split())
        self.assertEqual(plan.ffmpeg_versions(html, '9.1'), ['9.1'])
        self.assertEqual(plan.ffmpeg_versions(html, '9.0'), ['9.0.3', '9.0.2', '9.0.1', '9.0'])
        tags = btbn.parse_ls_remote(fx('deno-ls-remote-2026-12-09.txt'))
        self.assertEqual(plan.deno_versions(tags, 2, '2.4.3')[:3], ['2.9.9', '2.9.8', '2.9.7'])
        self.assertEqual(plan.deno_versions(tags, 2, '2.9.8'), ['2.9.9', '2.9.8'])
        self.assertEqual(plan.deno_versions(tags, 1, '1.0.0')[0], '1.46.3', 'std/…, v1.0.0-rc1 и другая мажорная — мимо')

    def test_возраст_спрашивается_до_первой_годной(self):
        ages = {'3': 0.5, '2': None, '1': 40.0, '0': 90.0}
        with mock.patch.object(fslib, 'age_days', side_effect=lambda url: ages[url]):
            def ask(bad=(), limit=8):
                return plan.offers_until_ripe(['3', '2', '1', '0'], lambda v: v, 2, bad, limit)
            self.assertEqual(ask(), [('3', 0.5), ('2', None), ('1', 40.0)])
            self.assertEqual(ask(bad=['1'])[-1], ('0', 90.0))
            self.assertEqual(ask(limit=2), [('3', 0.5), ('2', None)])

    def test_переехавший_репозиторий_btbn_не_спрашивается(self):
        home = 'https://github.com/Other/FFmpeg-Builds'
        with mock.patch.object(fslib, 'redirect_of', return_value=home), \
                mock.patch.object(fslib, 'http_get', return_value=b''), \
                mock.patch.object(btbn, 'ls_remote_tags', return_value=[]) as tags:
            got = plan.fetch_upstream(PINS, TODAY)
        self.assertEqual((got['moved'], got['btbn']), (home, []))
        tags.assert_called_once_with('denoland/deno')


class BtbN(Case):
    def test_последний_тег_закончившихся_месяцев(self):
        tags = btbn.parse_ls_remote(fx('btbn-ls-remote-2026-12-09.txt'))
        self.assertIn('latest', tags)
        ends = btbn.month_end_tags(tags, TODAY)
        self.assertEqual(ends[:3], [NOV, OCT, 'autobuild-2026-09-30-13-08'])
        self.assertEqual(btbn.month_end_tags(tags, '2027-01-01')[0], 'autobuild-2026-12-09-12-43')

    def test_сборка_из_настоящих_сумм(self):
        nov = fx('checksums-autobuild-2026-11-30-12-45.sha256')
        x64 = btbn.find_asset(nov, '9.1', 'win64', 'lgpl-shared')
        self.assertEqual(x64, {'asset': 'ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip', 'ffver': '9.1',
                               'sha256': '6a8af335105d39a89a4314b03d913e5e2d37a54301ba3c88e9d4a02b04fdced7',
                               'describe': 'n9.1-7-gb19b76de55', 'hash': 'b19b76de55'})
        self.assertEqual(btbn.version_for(x64, NOV), '9.1-btbn20261130')
        self.assertEqual(btbn.reports_for(x64, NOV), 'n9.1-7-gb19b76de55-20261130')
        self.assertEqual(btbn.source_for(x64), 'https://github.com/FFmpeg/FFmpeg/commit/b19b76de55')
        sep = btbn.find_asset(fx('checksums-autobuild-2026-09-30-13-08.sha256'), '9.0', 'winarm64', 'lgpl-shared')
        self.assertEqual(sep['asset'], 'ffmpeg-n9.0.2-17-g2a571b6068-winarm64-lgpl-shared-9.0.zip')
        with self.assertRaisesRegex(LookupError, r'win64-lgpl-shared-9\.0 asset, found \[\]'):
            btbn.find_asset(nov, '9.0', 'win64', 'lgpl-shared')
        self.assertEqual(btbn.platforms_with(nov, PINS['windows']), WINDOWS)
        self.assertEqual(btbn.platforms_with(fx('checksums-autobuild-2026-09-30-13-08.sha256'), PINS['windows']), [])

    def test_тег_из_адреса(self):
        self.assertEqual(btbn.tag_from_url(btbn.asset_url('BtbN/FFmpeg-Builds', NOV, 'a.zip')), NOV)
        self.assertIsNone(btbn.tag_from_url(f'{OURS}tools-1/ffmpeg.zip'))


if __name__ == '__main__':
    unittest.main()
