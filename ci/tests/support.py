"""Общее для тестов: ci/ в пути импорта, снятые ответы upstream, запись сборщика, временный каталог.

fixtures/ — настоящий вывод и настоящие ответы:
  published-tools-1.json       опубликованный манифест tools-1
  pins-2026-12-26.json         политика того дня: живую меняет владелец, и откат не должен ломать тесты
  macos-fs1-*                  наша сборка 9.0.2-fs1, arm64
  btbn-win64-*                 BtbN n9.0.2-28-g669f5ab083, win64 LGPL (CRLF)
  homebrew-8.0.1-gpl-*         Homebrew ffmpeg 8.0.1, GPL
  tyrrrz-9.0.2-nonfree-*       начало `-L` сборки nonfree
  btbn-ls-remote-*, deno-ls-remote-*, ffmpeg-releases-hrefs-*, checksums-*, *.sha256sum
                               git ls-remote, листинг ffmpeg.org/releases, суммы релизов
"""
import os
import shutil
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
CI = os.path.dirname(TESTS)
REPO = os.path.dirname(CI)
sys.path[:0] = [CI, os.path.join(REPO, 'local')]
# Тесты идут и внутри настоящего прогона: в его сводке и выходах их строкам не место
for _name in ('GITHUB_STEP_SUMMARY', 'GITHUB_OUTPUT'):
    os.environ.pop(_name, None)

import fslib  # noqa: E402
import policy  # noqa: E402

PINS = policy.load(os.path.join(TESTS, 'fixtures', 'pins-2026-12-26.json'))
NOW = 1796947200  # 2026-12-11 00:00 UTC
TODAY = '2026-12-11'
OURS = 'https://github.com/FairSave/fairsave-tools/releases/download/'
BTBN = f'https://github.com/{PINS["windows"]["repo"]}/releases/download/'


def fx(name):
    with open(os.path.join(TESTS, 'fixtures', name), encoding='utf-8', newline='') as f:
        return f.read()


def published():
    """tools-1, как его держат пользователи."""
    return fslib.load_json(os.path.join(TESTS, 'fixtures', 'published-tools-1.json'))


def built(name, version, platform, **more):
    """Запись, какой её отдаёт job матрицы: взята у tools-1, версия новая."""
    e = next(dict(c) for c in published()['components'] if (c['name'], c['platform']) == (name, platform))
    e.update(version=version, reports=version, canary=True)
    if name == 'ffmpeg' and platform.startswith('macos'):
        e.pop('source')
        e['source_file'] = 'ffmpeg-9.1.tar.xz'
        e['archive'] = dict(e['archive'], urls=[], file=f'ffmpeg-{version}-{platform}.zip')
    return dict(e, **more)


class Case(unittest.TestCase):
    def tmp(self):
        d = tempfile.mkdtemp(prefix='fs-test-')
        self.addCleanup(shutil.rmtree, d)
        return d

    def refuses(self, needle, call, *args, **kw):
        with self.assertRaises(SystemExit) as e:
            call(*args, **kw)
        self.assertIn(needle, str(e.exception))
