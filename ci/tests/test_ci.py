"""Тесты CI-скриптов на НАСТОЯЩИХ снятых данных (ci/tests/fixtures):

  macos-fs1-*           вывод нашей сборки 9.0.2-fs1 (arm64), снят 2026-10-21
  btbn-win64-*          вывод BtbN n9.0.2-28-g669f5ab083 win64 LGPL под Wine (research windows-lgpl, CRLF)
  homebrew-8.0.1-gpl-*  Homebrew ffmpeg 8.0.1 (GPL) — те же файлы, что у тестов приложения
  tyrrrz-9.0.2-nonfree-L-firstline.txt  первая строка `-L` nonfree-сборки (research macos-lgpl inventory)
  btbn-ls-remote-2026-10-21.txt, checksums-autobuild-*.sha256  git ls-remote и checksums.sha256 BtbN
  ffmpeg-releases-hrefs-2026-10-21.txt  ссылки листинга https://ffmpeg.org/releases/
  ffmpeg-releases-hrefs-2026-12-09.txt, btbn-ls-remote-2026-12-09.txt,
  checksums-autobuild-2026-11-30-12-45.sha256  то же 09.12: FFmpeg 9.1 и 9.0.3, у BtbN с ноября — только 9.1
  deno-latest-302-2026-10-21.txt, deno-*.sha256sum  редирект latest и файлы сумм deno 2.9.7
  deno-ls-remote-2026-12-09.txt  git ls-remote --tags denoland/deno (последний — v2.9.9, вышел в тот день)
  entries/ffmpeg-macos-aarch64.entry.json  запись настоящей сборки fs1 (+ отметка её настоящей канарейки)
  btbn-win64-20261019-parse-only.entry.json  запись pin_windows.py по настоящему zip, канарейка НЕ запускалась

Запуск: python3 -m unittest discover -s ci/tests -v
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

CI = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Самопроверка идёт внутри job plan настоящего прогона, и файлы GitHub Actions ей видны:
# pin_windows.main из теста дописал в сводку прогона «BtbN autobuild-2026-08-31-13-27 →
# 9.0.2-btbn1 … 1 B, canary ok» (вживую, 09.12), а запись в GITHUB_ENV или GITHUB_PATH
# поменяла бы следующие шаги. Тесты, которым файл нужен, задают свой (mock.patch.dict).
GITHUB_FILES = ('GITHUB_STEP_SUMMARY', 'GITHUB_OUTPUT', 'GITHUB_ENV', 'GITHUB_PATH', 'GITHUB_STATE')
for _k in GITHUB_FILES:
    os.environ.pop(_k, None)
FIX = os.path.join(CI, 'tests', 'fixtures')
sys.path.insert(0, CI)

import btbn  # noqa: E402
import canary  # noqa: E402
import entry as manifest_entry  # noqa: E402
import fslib  # noqa: E402
import lgpl_bundle  # noqa: E402
import make_manifest  # noqa: E402
import pin_deno  # noqa: E402
import pin_windows  # noqa: E402
import plan  # noqa: E402
import verify_archive  # noqa: E402

PINS = fslib.load_json(os.path.join(CI, 'pins.json'))
TODAY = '2026-10-21'
NOW = 1792540800  # 2026-10-21 00:00 UTC


def fx(name):
    with open(os.path.join(FIX, name), encoding='utf-8', newline='') as f:
        return f.read()


def fxj(name):
    return json.loads(fx(name))


def releases_html(date):
    return ''.join(f'<a {h}>' for h in fx(f'ffmpeg-releases-hrefs-{date}.txt').split())


def upstream(line='9.0'):
    """Факты upstream так, как их достаёт plan.fetch_upstream — из снятых 2026-10-21 ответов.
    Линия политики тогда была 9.0 (на 9.1 перешли 09.12 — см. План.test_переход_на_9_1_после_tools_1)."""
    html = releases_html('2026-10-21')
    loc = next(l.split(': ', 1)[1].strip() for l in fx('deno-latest-302-2026-10-21.txt').splitlines()
               if l.lower().startswith('location:'))
    return {'ffmpeg': plan.newest_ffmpeg(html, line),
            'deno': fslib.tag_from_location(loc).lstrip('v'),
            'deno_age_days': 35.0,  # Last-Modified ассета 2.9.7: 2026-09-16 18:41:11 GMT
            'btbn_tags': btbn.parse_ls_remote(fx('btbn-ls-remote-2026-10-21.txt'))}


class Канарейка(unittest.TestCase):
    def test_списки_настоящей_сборки_macos_покрывают_профиль(self):
        prof = PINS['canary_profiles']['macos']
        got = {'encoders': canary.parse_codec_list(fx('macos-fs1-encoders.txt')),
               'decoders': canary.parse_codec_list(fx('macos-fs1-decoders.txt')),
               'muxers': canary.parse_formats(fx('macos-fs1-muxers.txt')),
               'protocols': canary.parse_protocols(fx('macos-fs1-protocols.txt'))}
        for kind, names in got.items():
            self.assertEqual([n for n in prof[kind] if n not in names], [], kind)
        # те же числа, что напечатала настоящая канарейка этой сборки
        self.assertEqual({k: len(v) for k, v in got.items()},
                         {'encoders': 185, 'decoders': 516, 'muxers': 184, 'protocols': 37})
        self.assertIn('audiotoolbox', got['muxers'], 'строка устройства «  Ed audiotoolbox»')
        self.assertNotIn('Ed', got['muxers'])

    def test_списки_btbn_win64_с_crlf_покрывают_профиль_x64(self):
        prof = PINS['canary_profiles']['windows-x86_64']
        got = {'encoders': canary.parse_codec_list(fx('btbn-win64-encoders.txt')),
               'decoders': canary.parse_codec_list(fx('btbn-win64-decoders.txt')),
               'muxers': canary.parse_formats(fx('btbn-win64-muxers.txt')),
               'protocols': canary.parse_protocols(fx('btbn-win64-protocols.txt'))}
        for kind, names in got.items():
            self.assertEqual([n for n in prof[kind] if n not in names], [], kind)
        self.assertIn('h264_mf', got['encoders'])
        self.assertEqual(len(got['encoders']), 228, 'research: «win64 lgpl 9.0 has 228 encoders»')
        self.assertEqual(len(got['decoders']), 538, 'research: «… and 538 decoders»')

    def test_ворота_лицензии_как_у_приложения(self):
        self.assertIsNone(canary.license_gate(fx('macos-fs1-version.txt'), fx('macos-fs1-L.txt')))
        self.assertIsNone(canary.license_gate(fx('btbn-win64-version.txt'), fx('btbn-win64-L.txt')), 'LGPLv3 BtbN')
        self.assertEqual(canary.license_gate(fx('homebrew-8.0.1-gpl-version.txt'), fx('homebrew-8.0.1-gpl-L.txt')),
                         'license gate: build has --enable-gpl')
        self.assertEqual(canary.license_gate(fx('macos-fs1-version.txt'), fx('tyrrrz-9.0.2-nonfree-L-firstline.txt')),
                         'license gate: ffmpeg -L says nonfree')
        self.assertEqual(canary.license_gate(fx('macos-fs1-version.txt'), fx('homebrew-8.0.1-gpl-L.txt')),
                         'license gate: ffmpeg -L is not LGPL')

    def test_ворота_лицензии_и_у_ffprobe(self):
        # Настоящие `ffprobe -version` / `-L`: сборка fs1 (LGPL) и Homebrew 8.0.1 (GPL).
        # Раньше ворота смотрели только на ffmpeg — GPL-ffprobe в архиве проходил (ревью r1)
        self.assertIsNone(canary.license_gate(fx('macos-fs1-ffprobe-version.txt'), fx('macos-fs1-ffprobe-L.txt'), 'ffprobe'))
        self.assertEqual(canary.license_gate(fx('homebrew-8.0.1-gpl-ffprobe-version.txt'), fx('homebrew-8.0.1-gpl-ffprobe-L.txt'), 'ffprobe'),
                         'license gate: ffprobe build has --enable-gpl')
        self.assertEqual(canary.license_gate(fx('macos-fs1-ffprobe-version.txt'), fx('homebrew-8.0.1-gpl-ffprobe-L.txt'), 'ffprobe'),
                         'license gate: ffprobe -L is not LGPL')

    def test_smart_cut_при_относительном_каталоге(self):
        # Вживую 09.12, windows-2025: pin_windows отдаёт канарейке out\unpacked-…\.canary, а
        # concat ffmpeg считает пути списка от каталога самого списка — путь удваивался, и все
        # кандидаты win64 отвергались «Error opening input». Повторено с настоящим ffmpeg на
        # macOS (относительный work падал, абсолютный проходил). Здесь — то же правило без ffmpeg.
        class Fake:
            def __init__(self):
                self.lists = []

            def run(self, argv, ok_codes=(0,)):
                if '-f' in argv and argv[argv.index('-f') + 1] == 'concat':
                    lst = argv[argv.index('-i') + 1]
                    with open(lst, encoding='utf-8') as f:
                        names = [l.split("'")[1] for l in f.read().splitlines()]
                    self.lists.append([os.path.join(os.path.dirname(lst), n) for n in names])
                    if not all(os.path.isfile(p) for p in self.lists[-1]):
                        return False, 254, '', 'Error opening input: No such file or directory'
                if argv[-1] != '-':
                    open(argv[-1], 'wb').close()
                return True, 0, '2.6\n' if argv[0].endswith('ffprobe') else '', ''

        d = tempfile.mkdtemp(prefix='fs-sc-')
        self.addCleanup(shutil.rmtree, d)
        os.makedirs(os.path.join(d, 'out', 'unpacked-x', '.canary'))
        cwd = os.getcwd()
        os.chdir(d)
        self.addCleanup(os.chdir, cwd)
        r = Fake()
        self.assertIsNone(canary.smart_cut(r, 'ffmpeg', 'ffprobe', os.path.join('out', 'unpacked-x', '.canary')))
        self.assertEqual([[os.path.basename(p) for p in ps] for ps in r.lists], [['sc-head.webm', 'sc-tail.webm']])

    def test_ворота_версии_как_у_приложения(self):
        ours, theirs = fx('macos-fs1-version.txt'), fx('btbn-win64-version.txt')
        self.assertIsNone(canary.version_gate('ffmpeg', ours, '9.0.2-fs1'))
        self.assertIsNone(canary.version_gate('ffmpeg', ours, '9.0.2'), '«9.0.2» + «-fs1»')
        self.assertIsNotNone(canary.version_gate('ffmpeg', ours, '9.0.2-fs'), 'хвост «1» — не разделитель')
        self.assertIsNotNone(canary.version_gate('ffmpeg', ours, '9.0.2-fs10'))
        self.assertIsNotNone(canary.version_gate('ffprobe', ours, '9.0.2-fs1'), 'другая программа')
        self.assertIsNone(canary.version_gate('ffmpeg', theirs, 'n9.0.2-28-g669f5ab083-20261019'))
        self.assertIsNotNone(canary.version_gate('ffmpeg', theirs, '9.0.2'), 'у BtbN впереди «n»')


class BtbN(unittest.TestCase):
    def setUp(self):
        self.tags = btbn.parse_ls_remote(fx('btbn-ls-remote-2026-10-21.txt'))

    def test_последний_тег_законченных_месяцев(self):
        ends = btbn.month_end_tags(self.tags, TODAY)
        self.assertEqual(ends[:4], ['autobuild-2026-09-30-13-08', 'autobuild-2026-08-31-13-27',
                                    'autobuild-2026-07-31-14-10', 'autobuild-2026-06-30-13-34'])
        self.assertTrue(all(not t.startswith('autobuild-2026-10') for t in ends), 'октябрь ещё не кончился')
        self.assertIn('latest', self.tags)
        self.assertNotIn('latest', ends)

    def test_кандидаты_новее_прибитого_и_без_известных_плохих(self):
        ends = btbn.month_end_tags(self.tags, TODAY)
        bad = PINS['windows']['known_bad']['windows-aarch64']
        self.assertEqual(btbn.candidates(ends, None, [], 3), ends[:3])
        self.assertEqual(btbn.candidates(ends, None, bad, 3), ['autobuild-2026-08-31-13-27', 'autobuild-2026-07-31-14-10'])
        self.assertEqual(btbn.candidates(ends, 'autobuild-2026-08-31-13-27', [], 3), ['autobuild-2026-09-30-13-08'])
        self.assertEqual(btbn.candidates(ends, 'autobuild-2026-08-31-13-27', bad, 3), [], 'сентябрь плохой — остаёмся')
        self.assertEqual(btbn.candidates(ends, 'autobuild-2026-09-30-13-08', [], 3), [])

    def test_ассет_ветки_из_настоящего_checksums(self):
        sep = fx('checksums-autobuild-2026-09-30-13-08.sha256')
        x64 = btbn.find_asset(sep, '9.0', 'win64', 'lgpl-shared')
        self.assertEqual(x64, {'asset': 'ffmpeg-n9.0.2-17-g2a571b6068-win64-lgpl-shared-9.0.zip',
                               'sha256': '7157177b8a6cb2174c1650ba8c71b363f2c78cba5330f88c4c02cf5b2b880646',
                               'describe': 'n9.0.2-17-g2a571b6068', 'ffver': '9.0.2', 'hash': '2a571b6068'})
        arm = btbn.find_asset(sep, '9.0', 'winarm64', 'lgpl-shared')
        self.assertEqual(arm['sha256'], 'f3133abf5c2b6ae45bd428d480cf830a9fbda3a3866dc249110e85f99f13b8ce',
                         'тот самый падающий ARM64 (сумма совпала с zip исследования)')
        aug = btbn.find_asset(fx('checksums-autobuild-2026-08-31-13-27.sha256'), '9.0', 'winarm64', 'lgpl-shared')
        self.assertEqual(aug['asset'], 'ffmpeg-n9.0.1-11-ge47273f4d9-winarm64-lgpl-shared-9.0.zip')
        self.assertEqual(btbn.version_for(aug['ffver'], 'autobuild-2026-08-31-13-27'), '9.0.1-btbn20260831')
        self.assertEqual(btbn.source_for(aug), 'https://github.com/FFmpeg/FFmpeg/commit/e47273f4d9')
        with self.assertRaises(LookupError):
            btbn.find_asset(sep, '9.1', 'win64', 'lgpl-shared')

    def test_ожидаемая_версия_совпадает_с_настоящим_бинарником(self):
        info = btbn.find_asset(fx('checksums-autobuild-2026-10-19-13-06.sha256'), '9.0', 'win64', 'lgpl-shared')
        first = fx('btbn-win64-version.txt').splitlines()[0]
        self.assertTrue(canary.reports_version(first, 'ffmpeg version ', btbn.expected_reports(info, 'autobuild-2026-10-19-13-06')))
        self.assertEqual(btbn.expected_reports(info, 'autobuild-2026-10-19-13-06'), 'n9.0.2-28-g669f5ab083-20261019')

    def test_тег_из_url_записи(self):
        e = fxj('btbn-win64-20261019-parse-only.entry.json')
        self.assertEqual(btbn.tag_from_url(e['archive']['urls'][0]), 'autobuild-2026-10-19-13-06')
        self.assertIsNone(btbn.tag_from_url('https://github.com/denoland/deno/releases/download/v2.9.7/deno.zip'))


def manifest_with(*entries, serial=5, expires=NOW + 100 * 86400):
    return {'format': fslib.FORMAT, 'serial': serial, 'issued': NOW - 86400, 'expires': expires, 'components': list(entries)}


def published(e, url):
    """Запись так, как её опубликовал бы make_manifest (без служебных полей)."""
    e = copy.deepcopy(e)
    f = e['archive'].pop('file', None)
    if f:
        e['archive']['urls'] = e['archive'].get('urls', []) + [url + f]
    if 'source_file' in e:
        e['source'] = url + e.pop('source_file')
    e.pop('canary', None)
    e.pop('upstream', None)
    return e


def steady_manifest(expires=NOW + 100 * 86400, deno='2.9.7'):
    """Опубликованный полный состав: ffmpeg и deno на каждой платформе."""
    fs1 = published(fxj('entries/ffmpeg-macos-aarch64.entry.json'), 'https://x/tools-1/')
    x86 = dict(copy.deepcopy(fs1), platform='macos-x86_64')
    win = published(fxj('btbn-win64-20261019-parse-only.entry.json'), '')
    win['archive']['urls'] = ['https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-09-30-13-08/a.zip']
    arm = dict(copy.deepcopy(win), platform='windows-aarch64')
    arm['archive']['urls'] = ['https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-08-31-13-27/b.zip']
    denos = [{'name': 'deno', 'version': deno, 'platform': p, 'min_app': '0.1.0',
              'archive': {'urls': ['u'], 'size': 1, 'sha256': 'a' * 64}} for p in fslib.PLATFORMS]
    return manifest_with(fs1, x86, win, arm, *denos, expires=expires)


class План(unittest.TestCase):
    def test_факты_upstream_из_снятых_ответов(self):
        up = upstream()
        self.assertEqual((up['ffmpeg'], up['deno']), ('9.0.2', '2.9.7'))

    def test_первый_выпуск_собирает_всё(self):
        d = plan.decide(dict(plan.EMPTY), PINS, TODAY, NOW, upstream())
        self.assertEqual((d['serial'], d['label'], d['ffmpeg'], d['deno']), (1, 'fs1', '9.0.2', '2.9.7'))
        self.assertEqual(d['ffmpeg_sha256'], '8c3850283eb25fa026482078a04051e0be17347b09ef81a0849bec15a96e002e')
        self.assertEqual([t['platform'] for t in d['macos_matrix']], ['macos-aarch64', 'macos-x86_64'])
        # Xcode прибита одна на обе архитектуры (README образов macos-15 и macos-15-intel, 2026-10-21:
        # «16.4 (default) … /Applications/Xcode_16.4.app») — матрица несёт её в DEVELOPER_DIR.
        self.assertEqual({t['developer_dir'] for t in d['macos_matrix']},
                         {'/Applications/Xcode_16.4.app/Contents/Developer'})
        self.assertEqual(len(d['deno_matrix']), 4)
        win = {t['platform']: t for t in d['windows_matrix']}
        self.assertEqual(win['windows-x86_64']['candidates'].split(),
                         ['autobuild-2026-09-30-13-08', 'autobuild-2026-08-31-13-27', 'autobuild-2026-07-31-14-10'])
        self.assertEqual(win['windows-aarch64']['candidates'].split()[0], 'autobuild-2026-08-31-13-27')
        self.assertEqual(win['windows-aarch64']['required'], 'true')
        self.assertEqual(win['windows-x86_64']['runner'], 'windows-2025')
        self.assertTrue(d['publish'])

    def steady(self, expires=NOW + 100 * 86400, deno='2.9.7'):
        return steady_manifest(expires, deno)

    def test_всё_свежее_публиковать_нечего(self):
        d = plan.decide(self.steady(), PINS, TODAY, NOW, upstream())
        self.assertEqual((d['ffmpeg'], d['deno'], d['windows_matrix'], d['publish']), ('', '', [], False), d['reasons'])

    def test_скорый_конец_срока_переподписывает_тот_же_состав(self):
        d = plan.decide(self.steady(expires=NOW + 10 * 86400), PINS, TODAY, NOW, upstream())
        self.assertTrue(d['publish'])
        self.assertEqual((d['ffmpeg'], d['deno'], d['windows_matrix']), ('', '', []))
        self.assertIn('heartbeat', ' '.join(d['reasons']))

    def test_свежий_deno_ждёт_а_принудительный_идёт(self):
        up = dict(upstream(), deno='2.9.8', deno_age_days=0.5)
        d = plan.decide(self.steady(), PINS, TODAY, NOW, up)
        self.assertEqual(d['deno'], '')
        self.assertIn('waits', ' '.join(d['reasons']))
        d = plan.decide(self.steady(), PINS, TODAY, NOW, dict(up, deno_age_days=3))
        self.assertEqual(d['deno'], '2.9.8')
        d = plan.decide(self.steady(), PINS, TODAY, NOW, up, force={'deno': '2.9.8'})
        self.assertEqual(d['deno'], '2.9.8')
        d = plan.decide(self.steady(), PINS, TODAY, NOW, dict(up, deno='3.0.0', deno_age_days=30))
        self.assertEqual(d['deno'], '', 'мажор deno — решение человека (yt-dlp прибивает флаги)')

    def test_свежий_deno_при_пустом_месте_уступает_предыдущему(self):
        # Вживую 09.12, первый прогон в 17:59 UTC: ассет deno 2.9.9 — от 03:04 того же дня
        # (0.6 дня), 2.9.8 — от 21.10 15:04 (49 дней). План ждал 2.9.9 два дня и не прибил
        # deno вовсе: первый выпуск собирался без deno, а первый запуск приложения ждёт его.
        tags = btbn.parse_ls_remote(fx('deno-ls-remote-2026-12-09.txt'))
        self.assertEqual(plan.deno_versions(tags, 2)[:3], ['2.9.9', '2.9.8', '2.9.7'])
        self.assertEqual(plan.deno_versions(tags, 1)[0], '1.46.3', 'std/…, v1.0.0-rc1 и чужая мажорная — мимо')
        up = dict(upstream(), deno='2.9.9', deno_age_days=0.62, deno_prev=[('2.9.8', 49.1)])
        d = plan.decide(dict(plan.EMPTY), PINS, TODAY, NOW, up)
        self.assertEqual((d['deno'], len(d['deno_matrix'])), ('2.9.8', 4), d['reasons'])
        self.assertIn('previous 2.9.8', ' '.join(d['reasons']))
        self.assertEqual(plan.decide(self.steady(), PINS, TODAY, NOW, up)['deno'], '', 'deno есть везде — свежий ждёт')
        d = plan.decide(dict(plan.EMPTY), PINS, TODAY, NOW, dict(up, deno_prev=[('2.9.8', 1.5)]))
        self.assertEqual(d['deno'], '', 'предыдущий тоже свежий — ждём (выпуск без deno не соберёт make_manifest)')
        # Отката нет: где-то опубликован 2.9.9, а запасной 2.9.8 старше — пустое место ждёт свежий.
        cur = self.steady(deno='2.9.9')
        cur['components'] = [c for c in cur['components'] if (c['name'], c['platform']) != ('deno', 'windows-aarch64')]
        self.assertEqual(plan.decide(cur, PINS, TODAY, NOW, up)['deno'], '')

    def test_переход_на_9_1_после_tools_1(self):
        # Решение владельца 09.12: «обнови ffmpeg». Политика — линия 9.1 и для нашей сборки
        # macOS, и для BtbN: с ноября BtbN собирает только 9.1, 8.1 и master (снято 09.12).
        self.assertEqual((PINS['ffmpeg']['line'], PINS['windows']['line']), ('9.1', '9.1'))
        html = releases_html('2026-12-09')
        self.assertEqual(plan.newest_ffmpeg(html, '9.1'), '9.1', 'у x.y-релиза нет «.0»: ffmpeg-9.1.tar.xz')
        self.assertEqual(plan.newest_ffmpeg(html, '9.0'), '9.0.3')
        self.assertGreater(fslib.vtuple('9.1'), fslib.vtuple('9.0.3'))
        # Опубликованное — ровно состав tools-1 (прогон 48373978165, его сводка 09.12)
        rel = 'https://github.com/FairSave/fairsave-tools/releases/download/tools-1/'
        oct_ = 'https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-31-12-59/'

        def e(name, version, plat, url):
            return {'name': name, 'version': version, 'platform': plat, 'min_app': '0.1.0',
                    'archive': {'urls': [url], 'size': 1, 'sha256': 'a' * 64}}
        comps = [e('ffmpeg', '9.0.3-fs1', p, f'{rel}ffmpeg-9.0.3-fs1-{p}.zip') for p in ('macos-aarch64', 'macos-x86_64')]
        comps += [e('ffmpeg', '9.0.2-btbn20261031', p, f'{oct_}ffmpeg-n9.0.2-39-g7adfbe40dc-{a}-lgpl-shared-9.0.zip')
                  for p, a in (('windows-x86_64', 'win64'), ('windows-aarch64', 'winarm64'))]
        comps += [e('deno', '2.9.8', p, 'https://github.com/denoland/deno/releases/download/v2.9.8/d.zip') for p in fslib.PLATFORMS]
        now = NOW + 51 * 86400  # 2026-12-11 00:00 UTC: deno 2.9.9 уже отлежался
        cur = manifest_with(*comps, serial=1, expires=now + 118 * 86400)
        up = {'ffmpeg': '9.1', 'deno': '2.9.9', 'deno_age_days': 2.9,
              'btbn_tags': btbn.parse_ls_remote(fx('btbn-ls-remote-2026-12-09.txt'))}
        d = plan.decide(cur, PINS, '2026-12-11', now, up)
        self.assertEqual((d['serial'], d['label'], d['ffmpeg'], d['deno']), (2, 'fs2', '9.1', '2.9.9'), d['reasons'])
        self.assertIn("FFmpeg 9.1 is newer than ['9.0.3']", d['reasons'])
        self.assertEqual(d['ffmpeg_sha256'], '1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433',
                         'сумма архива 9.1 — второй замок к подписи GPG (подпись проверена сборкой 09.12)')
        self.assertEqual({t['platform']: (t['candidates'], t['required']) for t in d['windows_matrix']},
                         {'windows-x86_64': ('autobuild-2026-11-30-12-45', 'false'),
                          'windows-aarch64': ('autobuild-2026-11-30-12-45', 'false')},
                         'ноябрь новее прибитого октября; ежедневные декабрьские теги — не month-end')
        self.assertTrue(d['publish'])

    def test_ассет_btbn_9_1_без_номера_исправления(self):
        nov = fx('checksums-autobuild-2026-11-30-12-45.sha256')
        x64 = btbn.find_asset(nov, '9.1', 'win64', 'lgpl-shared')
        self.assertEqual((x64['asset'], x64['ffver'], x64['hash']),
                         ('ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip', '9.1', 'b19b76de55'))
        self.assertEqual(btbn.version_for(x64['ffver'], 'autobuild-2026-11-30-12-45'), '9.1-btbn20261130')
        self.assertEqual(btbn.expected_reports(x64, 'autobuild-2026-11-30-12-45'), 'n9.1-7-gb19b76de55-20261130')
        self.assertEqual(btbn.find_asset(nov, '9.1', 'winarm64', 'lgpl-shared')['asset'],
                         'ffmpeg-n9.1-7-gb19b76de55-winarm64-lgpl-shared-9.1.zip')
        # Ровно этот отказ был в прогоне 09.12 на линии 9.0
        with self.assertRaisesRegex(LookupError, r'win64-lgpl-shared-9\.0 asset, found \[\]'):
            btbn.find_asset(nov, '9.0', 'win64', 'lgpl-shared')

    def test_сводка_плана_без_опубликованного_не_считает_срок_от_1970(self):
        up = upstream()
        first = plan.summary(plan.decide(dict(plan.EMPTY), PINS, TODAY, NOW, up), up, TODAY)
        self.assertIn('serial 1 (nothing published yet)', first)
        self.assertNotIn('expires in -', first, 'вживую 09.12: «expires in -20796.8 days»')
        steady = plan.summary(plan.decide(self.steady(), PINS, TODAY, NOW, up), up, TODAY)
        self.assertIn('(published 5, expires in 100.0 days)', steady)
        self.assertIn('- nothing to do', steady)

    def test_новый_ffmpeg_и_принудительный_тег_windows(self):
        d = plan.decide(self.steady(), PINS, TODAY, NOW, dict(upstream(), ffmpeg='9.0.3'))
        self.assertEqual((d['ffmpeg'], d['ffmpeg_sha256'], len(d['macos_matrix'])), ('9.0.3', '', 2))
        d = plan.decide(self.steady(), PINS, TODAY, NOW, upstream(), force={'windows': 'autobuild-2026-07-31-14-10'})
        self.assertEqual([t['candidates'] for t in d['windows_matrix']], ['autobuild-2026-07-31-14-10'] * 2,
                         'принудительный откат на июль (серверный откат: желаемое состояние)')


    def test_кандидат_windows_отвергнут_подписывать_нечего(self):
        # Ревью r2 (симуляция finder'а на этих же данных): новая month-end BtbN не прошла
        # канарейку — pin_windows вышел с кодом 0 без записи, а make_manifest собрал тот же
        # состав с serial+1 и новыми датами: запрос одобрения каждый день, пока тег не
        # внесут в known_bad, и занятая группа concurrency — до 30 дней.
        cur = self.steady()
        cur['components'][2]['archive']['urls'] = [
            'https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-08-31-13-27/a.zip']
        d = plan.decide(cur, PINS, TODAY, NOW, upstream())
        self.assertTrue(d['publish'] and d['windows_matrix'], d['reasons'])  # кандидат есть — прогон идёт
        self.assertFalse(d['heartbeat'])
        prefix = f'https://github.com/fairsave/fairsave-tools/releases/download/tools-{d["serial"]}/'
        m, assets, st = make_manifest.build(cur, [], d['serial'], prefix, PINS, NOW)  # записей не пришло
        self.assertEqual((st['new'], assets), (0, []))
        self.assertFalse(make_manifest.content_changed(cur, m), 'тот же состав — подписывать нечего')
        self.assertTrue(plan.decide(self.steady(expires=NOW + 10 * 86400), PINS, TODAY, NOW, upstream())['heartbeat'])

class Манифест(unittest.TestCase):
    PREFIX = 'https://github.com/fairsave/fairsave-tools/releases/download/tools-6/'

    def entries_dir(self, *pairs):
        d = tempfile.mkdtemp(prefix='fs-mm-')
        self.addCleanup(shutil.rmtree, d)
        for name, e in pairs:
            with open(os.path.join(d, name), 'w') as f:
                json.dump(e, f)
        return d

    def test_настоящая_запись_fs1_становится_записью_релиза(self):
        e = fxj('entries/ffmpeg-macos-aarch64.entry.json')
        m, assets, st = make_manifest.build(manifest_with(serial=5), make_manifest.load_entries(
            self.entries_dir(('a.entry.json', e))), 6, self.PREFIX, PINS, NOW)
        c = m['components'][0]
        self.assertEqual(c['archive'], {'urls': [self.PREFIX + 'ffmpeg-9.0.2-fs1-macos-aarch64.zip'],
                                        'size': 27229784, 'sha256': e['archive']['sha256']})
        self.assertEqual(c['source'], self.PREFIX + 'ffmpeg-9.0.2.tar.xz')
        self.assertNotIn('canary', c)
        self.assertEqual(list(c)[:6], ['name', 'version', 'reports', 'platform', 'min_app', 'min_os'])
        self.assertEqual([a['file'] for a in assets], ['ffmpeg-9.0.2-fs1-macos-aarch64.zip', 'ffmpeg-9.0.2.tar.xz'])
        self.assertEqual((m['serial'], m['expires'] - m['issued']), (6, PINS['valid_days'] * 86400))

    def test_выход_changed_только_при_новом_составе_или_переподписи(self):
        cur = manifest_with(published(fxj('entries/ffmpeg-macos-aarch64.entry.json'), 'https://x/tools-1/'), serial=5)
        d = tempfile.mkdtemp(prefix='fs-mm-out-')
        self.addCleanup(shutil.rmtree, d)
        current = os.path.join(d, 'current.json')
        fslib.dump_json(cur, current)
        empty = self.entries_dir()
        fresh = self.entries_dir(('n.entry.json', dict(fxj('entries/ffmpeg-macos-aarch64.entry.json'), version='9.0.2-fs6',
                                                        reports='9.0.2-fs6')))

        def run(entries, *extra):
            out = os.path.join(d, 'gh-output')
            if os.path.exists(out):
                os.remove(out)
            from unittest import mock
            with mock.patch.dict(os.environ, {'GITHUB_OUTPUT': out, 'GITHUB_ACTIONS': ''}):
                make_manifest.main(['--current', current, '--entries', entries, '--serial', '6', '--url-prefix', self.PREFIX,
                                    '--out', os.path.join(d, 'tools-manifest.json'), '--now', str(NOW), *extra])
            return open(out).read()

        self.assertEqual(run(empty), 'changed=false\n')
        self.assertEqual(run(empty, '--heartbeat'), 'changed=true\n')
        self.assertEqual(run(fresh), 'changed=true\n')

    def test_цель_без_ffmpeg_или_deno_не_уходит_на_одобрение(self):
        # Вживую 09.12: план не прибил deno (2.9.9 вышел тем же утром) — первый выпуск ушёл бы
        # на одобрение без deno, а первый запуск приложения ждёт его на каждой платформе.
        full = steady_manifest()
        self.assertEqual(make_manifest.missing_targets(full, PINS), [])
        no_deno = dict(full, components=[c for c in full['components'] if c['name'] != 'deno'])
        self.assertEqual(make_manifest.missing_targets(no_deno, PINS),
                         [('deno', p) for p in ('macos-aarch64', 'macos-x86_64', 'windows-x86_64', 'windows-aarch64')])
        no_arm = dict(full, components=[c for c in full['components']
                                        if (c['name'], c['platform']) != ('ffmpeg', 'windows-aarch64')])
        self.assertEqual(make_manifest.missing_targets(no_arm, PINS), [('ffmpeg', 'windows-aarch64')])
        # CI отказывает с флагом; местный издатель (собирает только этот Mac) зовёт без него.
        d = tempfile.mkdtemp(prefix='fs-mm-gaps-')
        self.addCleanup(shutil.rmtree, d)
        current = os.path.join(d, 'current.json')
        fslib.dump_json(dict(no_deno, serial=5), current)
        args = ['--current', current, '--entries', self.entries_dir(), '--serial', '6', '--url-prefix', self.PREFIX,
                '--out', os.path.join(d, 'tools-manifest.json'), '--now', str(NOW)]
        from unittest import mock
        with mock.patch.dict(os.environ, {'GITHUB_OUTPUT': os.path.join(d, 'gh-output'), 'GITHUB_ACTIONS': ''}):
            with self.assertRaises(SystemExit) as e:
                make_manifest.main(args + ['--require-all-targets'])
            self.assertIn('without deno for macos-aarch64, deno for macos-x86_64', str(e.exception))
            self.assertEqual(make_manifest.main(args), 0)

    def test_serial_не_сходится_с_планом(self):
        with self.assertRaises(SystemExit):
            make_manifest.build(manifest_with(serial=7), [], 6, self.PREFIX, PINS, NOW)

    def test_без_канарейки_не_подписывается(self):
        w = fxj('btbn-win64-20261019-parse-only.entry.json')
        es = make_manifest.load_entries(self.entries_dir(('w.entry.json', w)))
        with self.assertRaises(SystemExit):
            make_manifest.build(manifest_with(serial=5), es, 6, self.PREFIX, PINS, NOW)
        m, assets, _ = make_manifest.build(manifest_with(serial=5), es, 6, self.PREFIX, PINS, NOW, allow_uncanaried=True)
        self.assertEqual(m['components'][0]['archive']['urls'], w['archive']['urls'], 'только upstream BtbN')
        self.assertEqual(assets, [], 'BtbN не перевыкладываем')
        self.assertNotIn('upstream', m['components'][0])

    def test_перенос_старых_записей(self):
        old_fs = published(fxj('entries/ffmpeg-macos-aarch64.entry.json'), 'https://x/tools-1/')
        old_fs['version'] = old_fs['reports'] = '9.0.1-fs3'
        old_low_app = dict(copy.deepcopy(old_fs), version='8.1.3-fs2', min_app='0.0.5')
        deno = fxj('btbn-win64-20261019-parse-only.entry.json')  # любая чужая запись: переносится как есть
        deno = published(deno, '')
        cur = manifest_with(old_fs, old_low_app, deno, serial=5)
        new = fxj('entries/ffmpeg-macos-aarch64.entry.json')
        m, _, st = make_manifest.build(cur, make_manifest.load_entries(self.entries_dir(('n.entry.json', new))),
                                       6, self.PREFIX, PINS, NOW)
        self.assertEqual([c['version'] for c in m['components']], ['9.0.2-fs1', '8.1.3-fs2', deno['version']])
        self.assertEqual(st, {'new': 1, 'carried': 2})

    def test_deno_без_зеркала_только_upstream(self):
        e = fxj('entries/ffmpeg-macos-aarch64.entry.json')
        d = {'name': 'deno', 'version': '2.9.7', 'reports': '2.9.7', 'platform': 'macos-aarch64', 'min_app': '0.1.0',
             'min_os': '12.0', 'archive': {'urls': ['https://github.com/denoland/deno/releases/download/v2.9.7/deno-aarch64-apple-darwin.zip'],
                                            'size': 38469316, 'sha256': '5cd46d6268f6f78f5d88bdc7159d20bd44cdaa4b3303474839f87ec6fe7ae25c',
                                            'file': 'deno-aarch64-apple-darwin.zip'},
             'unpacked_size': 80982000, 'files': {'deno': 'deno'}, 'license': 'MIT', 'macos_team_id': '2H4KBF436B',
             'canary': {'ok': True}}
        es = make_manifest.load_entries(self.entries_dir(('d.entry.json', d), ('e.entry.json', e)))
        m, assets, _ = make_manifest.build(manifest_with(serial=5), es, 6, self.PREFIX, PINS, NOW)
        self.assertEqual([c['name'] for c in m['components']], ['ffmpeg', 'deno'], 'ffmpeg первым')
        self.assertEqual(m['components'][1]['archive']['urls'], d['archive']['urls'])
        mirrored = dict(PINS, deno=dict(PINS['deno'], mirror=True))
        m, assets, _ = make_manifest.build(manifest_with(serial=5), es, 6, self.PREFIX, mirrored, NOW)
        self.assertEqual(m['components'][1]['archive']['urls'][1], self.PREFIX + 'deno-aarch64-apple-darwin.zip')
        self.assertIn('deno-aarch64-apple-darwin.zip', [a['file'] for a in assets])


class ЗаписьИАрхив(unittest.TestCase):
    def zipf(self, members):
        d = tempfile.mkdtemp(prefix='fs-zip-')
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, 'a.zip')
        with zipfile.ZipFile(p, 'w', zipfile.ZIP_DEFLATED) as z:
            for name, data, mode in members:
                zi = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
                zi.create_system = 3
                zi.external_attr = mode << 16
                z.writestr(zi, data)
        return p

    @unittest.skipUnless(sys.platform == 'darwin', 'min_os читается vtool (Xcode/CLT)')
    def test_min_os_из_байтов_и_суммы_файлов(self):
        true = open('/usr/bin/true', 'rb').read()  # настоящий Mach-O этой машины
        p = self.zipf([('bin/ffmpeg', true, 0o100755), ('bin/ffprobe', true, 0o100755), ('LICENSES/x', b'x', 0o100644)])
        e = manifest_entry.make_entry(p, 'ffmpeg', '9.0.2-fs1', '9.0.2-fs1', 'macos-aarch64', '0.1.0', 'LGPL-2.1-or-later',
                                      source_file='ffmpeg-9.0.2.tar.xz')
        osv = subprocess.run(['sw_vers', '-productVersion'], capture_output=True, text=True).stdout.strip()
        self.assertTrue(fslib.version_le(e['min_os'], osv), (e['min_os'], osv))
        self.assertEqual(set(e['file_sha256']), {'bin/ffmpeg', 'bin/ffprobe'})
        self.assertEqual(e['archive']['file'], 'a.zip')
        with self.assertRaises(SystemExit):
            manifest_entry.make_entry(p, 'ffmpeg', '9.0.2-fs1', '9.0.2-fs1', 'macos-aarch64', '0.1.0', 'LGPL-2.1-or-later',
                                      min_os='10.0')  # бинарник требует больше, чем заявлено

    def test_windows_суммы_покрывают_все_dll(self):
        top = 'ffmpeg-n9.0.2-28-g669f5ab083-win64-lgpl-shared-9.0'
        p = self.zipf([(f'{top}/bin/ffmpeg.exe', b'MZ1', 0o100755), (f'{top}/bin/ffprobe.exe', b'MZ2', 0o100755),
                       (f'{top}/bin/avcodec-63.dll', b'MZ3', 0o100755), (f'{top}/doc/x.html', b'<', 0o100644)])
        e = manifest_entry.make_entry(p, 'ffmpeg', '9.0.2-btbn20261019', 'n9.0.2-28-g669f5ab083-20261019', 'windows-x86_64',
                                      '0.1.0', 'LGPL-3.0-or-later', upstream_urls=['https://u/a.zip'], rehost=False)
        self.assertEqual(sorted(k.split('/')[-1] for k in e['file_sha256']), ['avcodec-63.dll', 'ffmpeg.exe', 'ffprobe.exe'])
        self.assertNotIn('min_os', e)
        self.assertNotIn('file', e['archive'])

    def test_опасный_архив_и_опасные_поля_отвергаются(self):
        link = self.zipf([('bin/ffmpeg', b'/bin/sh', 0o120777), ('bin/ffprobe', b'x', 0o100755)])
        with self.assertRaises(SystemExit):
            fslib.zip_facts(link)
        dots = self.zipf([('../evil', b'x', 0o100644)])
        with self.assertRaises(SystemExit):
            fslib.zip_facts(dots)
        ok = self.zipf([('deno', b'x', 0o100755)])
        for bad in [dict(version='../2.9.7'), dict(version='.hidden'), dict(reports='2.9.7 x'), dict(platform='linux-x86_64')]:
            kw = dict(version='2.9.7', reports='2.9.7', platform='windows-x86_64')
            kw.update(bad)
            with self.assertRaises(SystemExit, msg=str(bad)):
                manifest_entry.make_entry(ok, 'deno', kw['version'], kw['reports'], kw['platform'], '0.1.0', 'MIT',
                                          upstream_urls=['https://u'], rehost=False)

    def test_распаковка_как_у_приложения_обрывает_бомбу(self):
        p = self.zipf([('a', b'0' * 100000, 0o100644)])
        d = tempfile.mkdtemp(prefix='fs-unp-')
        self.addCleanup(shutil.rmtree, d)
        with self.assertRaises(SystemExit):
            verify_archive.unpack(p, d, 50000)
        shutil.rmtree(d)
        os.makedirs(d)
        self.assertEqual(verify_archive.unpack(p, d, 100000), 100000)


class Прочее(unittest.TestCase):
    def test_суммы_deno_в_обоих_форматах_upstream(self):
        self.assertEqual(pin_deno.parse_upstream_sha256(fx('deno-aarch64-apple-darwin.zip.sha256sum'), 'deno-aarch64-apple-darwin.zip'),
                         '5cd46d6268f6f78f5d88bdc7159d20bd44cdaa4b3303474839f87ec6fe7ae25c')
        win = pin_deno.parse_upstream_sha256(fx('deno-x86_64-pc-windows-msvc.zip.sha256sum'), 'deno-x86_64-pc-windows-msvc.zip')
        self.assertTrue(win.startswith('a0c3101b4158d1dfb7d6a78a7bf0f3de80c96bb423c152'), win)

    def test_кандидат_windows_с_любым_отказом_отвергается_а_не_роняет_прогон(self):
        # Ревью r2: цикл ловил только RuntimeError/LookupError/OSError/ValueError — зависший
        # ffmpeg.exe (TimeoutExpired) или небезопасный архив (SystemExit) роняли job.
        from unittest import mock
        out = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, out)
        good = {'version': '9.0.2-btbn1', 'reports': 'n9.0.2', 'archive': {'size': 1, 'sha256': 'a' * 64}, 'canary': {'ok': True}}
        tried = []

        def candidate(a, pins, tag, *_):
            tried.append(tag)
            if tag == 'autobuild-2026-10-31-12-59':
                raise subprocess.TimeoutExpired(['ffmpeg.exe', '-hide_banner', '-version'], 60)
            if tag == 'autobuild-2026-09-30-13-08':
                raise SystemExit('unsafe member name in the archive')
            return good

        args = ['--platform', 'windows-x86_64', '--out', out, '--no-canary', '--candidates']
        with mock.patch.dict(os.environ, {'GITHUB_ACTIONS': ''}), mock.patch.object(pin_windows, 'try_candidate', side_effect=candidate):
            rc = pin_windows.main(args + ['autobuild-2026-10-31-12-59 autobuild-2026-09-30-13-08 autobuild-2026-08-31-13-27'])
            self.assertEqual(rc, 0)
            self.assertEqual(tried, ['autobuild-2026-10-31-12-59', 'autobuild-2026-09-30-13-08', 'autobuild-2026-08-31-13-27'])
            self.assertTrue(os.path.isfile(os.path.join(out, 'ffmpeg-windows-x86_64.entry.json')))
            # Никто не прошёл, платформа необязательная — опубликованная запись остаётся, код 0
            os.remove(os.path.join(out, 'ffmpeg-windows-x86_64.entry.json'))
            self.assertEqual(pin_windows.main(args + ['autobuild-2026-10-31-12-59']), 0)
            # С --required — отказ
            with self.assertRaises(SystemExit):
                pin_windows.main(args + ['autobuild-2026-10-31-12-59', '--required'])

    def test_самопроверка_не_пишет_в_файлы_прогона(self):
        # Тот самый тест, что 09.12 оставил строку в сводке прогона, — в отдельном процессе с
        # настоящими переменными GitHub Actions: файлы должны остаться пустыми.
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        env = dict(os.environ, **{k: os.path.join(d, k) for k in GITHUB_FILES})
        for k in GITHUB_FILES:
            open(env[k], 'w').close()
        name = 'test_ci.Прочее.test_кандидат_windows_с_любым_отказом_отвергается_а_не_роняет_прогон'
        r = subprocess.run([sys.executable, '-m', 'unittest', name], cwd=os.path.join(CI, 'tests'), env=env,
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn('Ran 1 test', r.stderr)
        for k in GITHUB_FILES:
            self.assertEqual(os.path.getsize(env[k]), 0, k)

    def test_подпись_deno_до_первого_запуска(self):
        # Ревью r2: smoke запускал скачанный deno ДО проверки подписи — подменённый
        # бинарник успевал исполниться на раннере. Неподписанный не запускается вовсе.
        from unittest import mock
        ran = []
        with mock.patch.object(pin_deno, 'check_signature', side_effect=SystemExit('unsigned')), \
                mock.patch.object(pin_deno, 'smoke', side_effect=lambda *a: ran.append(a)):
            work = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, work)
            with self.assertRaises(SystemExit):
                pin_deno.verify_then_smoke('/w/deno', '2.9.7', 'macos-aarch64', {}, work)
        self.assertEqual(ran, [])

    def test_powershell_по_абсолютному_пути_и_подписант_целиком(self):
        # Голое «powershell» CreateProcess ищет и в текущем каталоге (корень checkout)
        # раньше System32; «O=Deno Land Inc.» подстрокой пропускало чужой subject.
        # Строки subject — форма X.500 из Get-AuthenticodeSignature, не снятые с раннера.
        from unittest import mock
        pins = json.load(open(os.path.join(CI, 'pins.json')))
        calls = []

        def run(args, **kw):
            calls.append((args, kw))
            return subprocess.CompletedProcess(args, 0, stdout=answer, stderr='')

        answer = 'Valid|CN=Deno Land Inc., O=Deno Land Inc., C=US\r\n'
        with mock.patch.dict(os.environ, {'SystemRoot': 'C:\\Windows'}), \
                mock.patch.object(pin_deno.subprocess, 'run', side_effect=run):
            signed = pin_deno.check_signature('C:\\w\\deno.exe', 'windows-x86_64', pins, cwd='C:\\empty')
            self.assertIn('Deno Land Inc.', signed)
            args, kw = calls[0]
            self.assertEqual(args[0], os.path.join('C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe'))
            self.assertEqual(kw.get('cwd'), 'C:\\empty')
            for bad in ['Valid|CN=Evil, O=Deno Land Inc. Evil', 'Valid|CN=Evil, XO=Deno Land Inc.', 'NotSigned|CN=Deno Land Inc., O=Deno Land Inc.']:
                answer = bad
                with self.assertRaises(SystemExit, msg=bad):
                    pin_deno.check_signature('C:\\w\\deno.exe', 'windows-x86_64', pins, cwd='C:\\empty')

    def test_версии_сравниваются_как_в_приложении(self):
        # те же случаи, что manifest.rs::версии_сравниваются_числами
        self.assertTrue(fslib.version_le('0.2.0', '0.10.0'))
        self.assertTrue(fslib.version_le('0.2', '0.2.0'))
        self.assertFalse(fslib.version_le('1.0.0', '0.9.9'))
        self.assertTrue(fslib.version_le('11.0', '11.7.10'))
        self.assertFalse(fslib.version_le('12.0', '11.7.10'))

    def test_запись_сборки_в_архиве_одинакова_у_ci_и_у_пересборки(self):
        # Ревью r2: BUILDINFO.json внутри подписанного zip нёс коммит («uncommitted» при
        # пересборке из опубликованного архива скриптов), macOS раннера и путь Xcode — sha256
        # архива не сходился при побайтно тех же бинарниках. Настоящая запись локального
        # издателя (.build fs1) против той же сборки на раннере CI.
        sys.path.insert(0, os.path.join(os.path.dirname(CI), 'scripts'))
        import package
        local = fxj('buildinfo-9.0.2-fs1-macos-aarch64.json')
        ci = copy.deepcopy(local)
        ci['toolchain'].update(developer_dir='/Applications/Xcode_16.4.app/Contents/Developer', host='macOS 15.7 arm64')
        ci['build_scripts']['commit'] = '0123456789abcdef0123456789abcdef01234567'
        in_local, full_local = package.split_buildinfo(local)
        in_ci, full_ci = package.split_buildinfo(ci)
        self.assertEqual(json.dumps(in_local, sort_keys=True), json.dumps(in_ci, sort_keys=True))
        self.assertNotIn('host', in_ci['toolchain'])
        self.assertNotIn('commit', in_ci['build_scripts'])
        # Полная запись — в релизе, с тем, чего нет в архиве; то, что читают lgpl_bundle и
        # fs-verify (источник, библиотеки, configure), — в обеих
        self.assertEqual(full_ci['build_scripts']['commit'], '0123456789abcdef0123456789abcdef01234567')
        for k in ('source', 'third_party', 'configure', 'version', 'platform', 'files'):
            self.assertEqual(in_ci[k], ci[k])
        self.assertEqual(in_ci['build_scripts']['tree_sha256'], local['build_scripts']['tree_sha256'])

    def test_в_релизе_нет_пустых_файлов(self):
        # publish tools-1 (10.12): GitHub не принял пустой changes.diff — «HTTP 400: Bad
        # Content-Length», уже после одобрения. Строка вместо пустоты, пустое ловит make-manifest
        self.assertTrue(lgpl_bundle.CHANGES_DIFF.startswith(b'No changes') and lgpl_bundle.CHANGES_DIFF.endswith(b'\n'))
        d = tempfile.mkdtemp()
        try:
            for name, data in (('a.zip', b'x'), ('changes.diff', lgpl_bundle.CHANGES_DIFF), ('NOTES.md', b'')):
                with open(os.path.join(d, name), 'wb') as f:
                    f.write(data)
            os.mkdir(os.path.join(d, 'sub'))
            self.assertEqual(lgpl_bundle.empty_files(d), ['NOTES.md'])
            # Ноль изменений и для git: строка текста — патч без изменений, как пустой файл
            if shutil.which('git'):
                subprocess.run(['git', 'init', '-q', d], check=True)
                r = subprocess.run(['git', '-C', d, 'apply', '--allow-empty', '--check', 'changes.diff'],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
        finally:
            shutil.rmtree(d)

    def test_архив_скриптов_побайтно_одинаков(self):
        d1, d2 = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d1)
        self.addCleanup(shutil.rmtree, d2)
        n1, c1 = lgpl_bundle.scripts_tarball(os.path.dirname(CI), d1)
        n2, _ = lgpl_bundle.scripts_tarball(os.path.dirname(CI), d2)
        self.assertEqual(n1, n2)
        self.assertEqual(fslib.sha256_file(os.path.join(d1, n1)), fslib.sha256_file(os.path.join(d2, n2)))
        with tarfile.open(os.path.join(d1, n1)) as t:
            names = t.getnames()
        self.assertTrue(any(n.endswith('scripts/30-build-ffmpeg.sh') for n in names))
        self.assertTrue(any(n.endswith('.github/workflows/tools-release.yml') for n in names) or
                        not os.path.exists(os.path.join(os.path.dirname(CI), '.github/workflows/tools-release.yml')))
        self.assertFalse(any('/tests/' in n or n.endswith('.pyc') for n in names))
        self.assertGreater(c1, 10)


try:
    import yaml  # noqa: F401
    HAVE_YAML = True
except ImportError:
    HAVE_YAML = False


@unittest.skipUnless(HAVE_YAML, 'PyYAML не установлен (pip install pyyaml)')
class Workflow(unittest.TestCase):
    """check_workflow.py ловит типичные поломки — проверяем на настоящем файле, испорченном по одной."""
    PATH = os.path.join(os.path.dirname(CI), '.github', 'workflows', 'tools-release.yml')

    def check(self, text):
        import check_workflow
        d = tempfile.mkdtemp(prefix='fs-wf-')
        self.addCleanup(shutil.rmtree, d)
        p = os.path.join(d, 'wf.yml')
        with open(p, 'w', encoding='utf-8') as f:
            f.write(text)
        return check_workflow.problems(check_workflow.load(p), text)

    def test_настоящий_workflow_чист(self):
        self.assertEqual(self.check(fx_abs(self.PATH)), [])

    def test_каждая_поломка_ловится(self):
        good = fx_abs(self.PATH)
        breaks = {
            'ключ вне sign': ('    environment: release\n', '', 'environment'),
            'действие по тегу': ('actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1',
                                 'actions/checkout@v7', 'not pinned'),
            'инъекция input': ('--force-ffmpeg "$FORCE_FFMPEG"', '--force-ffmpeg "${{ inputs.force_ffmpeg }}"', 'template injection'),
            'запись вне publish': ('  plan:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 10\n    permissions:\n      contents: read',
                                   '  plan:\n    runs-on: ubuntu-24.04\n    timeout-minutes: 10\n    permissions:\n      contents: write',
                                   'contents: write'),
            'забытый deployment target': ('      MACOSX_DEPLOYMENT_TARGET: "11.0"\n', '', 'MACOSX_DEPLOYMENT_TARGET'),
            'Xcode по умолчанию образа': ('      DEVELOPER_DIR: ${{ matrix.developer_dir }}\n', '', 'DEVELOPER_DIR'),
            'sign без явного условия': ("    if: ${{ !cancelled() && needs.make-manifest.result == 'success'"
                                        " && needs.make-manifest.outputs.changed == 'true' }}\n", '', 'sign: if must'),
            # Ревью r2: без changed отвергнутый кандидат BtbN снова просил бы одобрения каждый день
            # (состав тот же, release-unsigned не выложен — sign упал бы уже после запроса)
            'sign без проверки состава': (" && needs.make-manifest.outputs.changed == 'true' }}", ' }}',
                                          "needs.make-manifest.outputs.changed == 'true'"),
            # Ревью r1: `| tee` без pipefail делал проверку перед одобрением вечнозелёной
            'tee без pipefail': ('--assets-dir release > verify.txt 2>&1 || rc=$?', '--assets-dir release | tee verify.txt', 'without pipefail'),
        }
        for what, (a, b, needle) in breaks.items():
            self.assertIn(a, good, what)
            got = self.check(good.replace(a, b, 1))
            self.assertTrue(any(needle in x for x in got), f'{what}: {got}')


def fx_abs(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


if __name__ == '__main__':
    unittest.main()
