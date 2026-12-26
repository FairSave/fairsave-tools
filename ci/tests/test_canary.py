"""Канарейка: разбор вывода ffmpeg, те же ворота, что у приложения, и склейка без перекодирования."""
import os
import unittest

from support import PINS, Case, fx
import canary


def lists(build):
    return {kind: parse(fx(f'{build}-{kind}.txt')) for kind, parse in canary.LISTS.items()}


class Вывод(Case):
    def test_списки_настоящих_сборок_покрывают_профиль(self):
        for build, profile, sizes in (('macos-fs1', 'macos', (185, 516, 184, 37)),
                                      ('btbn-win64', 'windows-x86_64', (228, 538, None, None))):
            got = lists(build)
            for (kind, names), size in zip(got.items(), sizes):
                self.assertEqual([n for n in PINS['canary_profiles'][profile][kind] if n not in names], [], kind)
                if size:
                    self.assertEqual(len(names), size, f'{build} {kind}')
        self.assertIn('audiotoolbox', lists('macos-fs1')['muxers'], 'строка устройства «  Ed audiotoolbox»')
        self.assertNotIn('Ed', lists('macos-fs1')['muxers'])

    def test_ворота_лицензии(self):
        ours, gpl = 'macos-fs1', 'homebrew-8.0.1-gpl'
        cases = [
            ('ffmpeg', f'{ours}-version', f'{ours}-L', None),
            ('ffmpeg', 'btbn-win64-version', 'btbn-win64-L', None),
            ('ffprobe', f'{ours}-ffprobe-version', f'{ours}-ffprobe-L', None),
            ('ffmpeg', f'{gpl}-version', f'{gpl}-L', 'ffmpeg has --enable-gpl'),
            ('ffprobe', f'{gpl}-ffprobe-version', f'{gpl}-ffprobe-L', 'ffprobe has --enable-gpl'),
            ('ffmpeg', f'{ours}-version', f'{gpl}-L', 'ffmpeg -L is not LGPL'),
            ('ffmpeg', f'{ours}-version', 'tyrrrz-9.0.2-nonfree-L-firstline', 'ffmpeg -L says nonfree'),
        ]
        for program, version, text, want in cases:
            got = canary.license_gate(program, fx(f'{version}.txt'), fx(f'{text}.txt'))
            self.assertEqual(got, want and f'license gate: {want}', (version, text))

    def test_ворота_версии(self):
        ours, btbn = fx('macos-fs1-version.txt'), fx('btbn-win64-version.txt')
        for program, out, reports, fine in (
            ('ffmpeg', ours, '9.0.2-fs1', True), ('ffmpeg', ours, '9.0.2', True), ('ffmpeg', ours, '9.0.2-fs', False),
            ('ffmpeg', ours, '9.0.2-fs10', False), ('ffprobe', ours, '9.0.2-fs1', False), ('ffmpeg', '', '9.0.2', False),
            ('ffmpeg', btbn, 'n9.0.2-28-g669f5ab083-20261019', True), ('ffmpeg', btbn, '9.0.2', False),
        ):
            self.assertEqual(canary.version_gate(program, out, reports) is None, fine, (program, reports))


class Подделка:
    """ffmpeg и ffprobe без ffmpeg: отвечают снятым выводом и создают файлы, которые их просят."""

    def __init__(self, build='macos-fs1', seconds='1.0', without=None, any_format=None):
        self.build, self.seconds, self.without, self.any_format, self.log = build, seconds, without, any_format, []

    def run(self, argv):
        probe = '-ffprobe' if argv[0] == 'ffprobe' else ''
        if argv[-1] in ('-version', '-L'):
            return True, 0, fx(f'{self.build}{probe}{"-L" if argv[-1] == "-L" else "-version"}.txt'), ''
        if argv[-1][1:] in canary.LISTS:
            text = fx(f'{self.build}{argv[-1]}.txt')
            return True, 0, text.replace(self.without, 'other') if self.without else text, ''
        if 'mov' in argv and argv[0] != self.any_format:
            return False, 234, '', "Format not on whitelist 'mov'"
        if 'concat' in argv:
            # Как настоящий: пути в списке — от каталога списка
            parts = argv[argv.index('-i') + 1]
            with open(parts, encoding='utf-8') as f:
                names = [line.split("'")[1] for line in f]
            if not all(os.path.isfile(os.path.join(os.path.dirname(parts), n)) for n in names):
                return False, 254, '', 'Error opening input: No such file or directory'
        if probe:
            if 'format=duration' in argv:
                return True, 0, ('2.6' if 'cut-' in argv[-1] else self.seconds) + '\n', ''
            encoder = os.path.basename(argv[-1]).rsplit('.', 1)[0]
            return True, 0, canary.ENCODE.get(encoder, [''] * 4)[3] + '\n', ''
        if argv[-1] != '-':
            open(argv[-1], 'wb').close()
        return True, 0, '', ''


class Проверка(Case):
    def check(self, fake, reports='9.0.2-fs1', work=None):
        return canary.check('ffmpeg', 'ffprobe', reports, PINS['canary_profiles']['macos'], work or self.tmp(), fake)

    def test_годная_сборка_и_относительный_каталог(self):
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.tmp())
        os.makedirs('out/work')
        report = self.check(Подделка(), work=os.path.join('out', 'work'))
        self.assertEqual((report['ok'], report['hard'], report['soft']), (True, [], []))

    def test_каждый_отказ_назван(self):
        for fake, reports, needle in (
            (Подделка(without='libvpx-vp9'), '9.0.2-fs1', 'missing encoders: libvpx-vp9'),
            (Подделка(seconds='0.4'), '9.0.2-fs1', 'did not survive'),
            (Подделка(any_format='ffmpeg'), '9.0.2-fs1', 'ffmpeg ignores -format_whitelist'),
            (Подделка(any_format='ffprobe'), '9.0.2-fs1', 'ffprobe ignores -format_whitelist'),
            (Подделка('homebrew-8.0.1-gpl'), '8.0.1', 'has --enable-gpl'),
            (Подделка(), '9.1-fs1', "does not report '9.1-fs1'"),
        ):
            report = self.check(fake, reports)
            self.assertFalse(report['ok'])
            self.assertIn(needle, ' | '.join(report['hard']))


if __name__ == '__main__':
    unittest.main()
