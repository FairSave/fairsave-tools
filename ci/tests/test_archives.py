"""Архивы: запись манифеста из байтов, установка, прибивание чужих сборок, пакет LGPL релиза."""
import json
import os
import shutil
import struct
import subprocess
import tarfile
import unittest
import zipfile
from unittest import mock

from support import NOW, OURS, PINS, REPO, Case, built, fx, published
import archive
import btbn
import canary
import entry as entries
import fslib
import lgpl_bundle
import make_manifest
import pin_deno
import pin_windows

BTBN_TAG = 'autobuild-2026-11-30-12-45'


def macho(minos=None):
    """Начало программы для macOS: заголовок, чужая команда и, если просят, LC_BUILD_VERSION."""
    commands = struct.pack('<IIQ', 0x1b, 24, 0) + b'\0' * 8
    if minos:
        major, minor, patch = minos
        commands += struct.pack('<IIIIII', 0x32, 24, 1, major << 16 | minor << 8 | patch, 0x1b0000, 0)
    return fslib.MACHO_64 + struct.pack('<IIIIIII', 0x100000c, 0, 2, 2 if minos else 1, len(commands), 0, 0) + commands


class ZipCase(Case):
    def zip(self, members, name='a.zip'):
        path = os.path.join(self.tmp(), name)
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
            for member, data, mode in members:
                info = zipfile.ZipInfo(member, date_time=(2020, 1, 1, 0, 0, 0))
                info.create_system, info.external_attr = 3, mode << 16
                z.writestr(info, data)
        return path

    def windows_zip(self, name='a.zip'):
        top = 'ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1'
        return self.zip([(f'{top}/bin/ffmpeg.exe', b'MZ1', 0o755), (f'{top}/bin/ffprobe.exe', b'MZ2', 0o755),
                         (f'{top}/bin/avcodec-63.dll', b'MZ3', 0o755), (f'{top}/doc/x.html', b'<', 0o644)], name)


class Запись(ZipCase):
    def make(self, path, name='ffmpeg', platform='windows-x86_64', version='9.1', reports='9.1', **more):
        return entries.make_entry(path, name=name, version=version, reports=reports, platform=platform,
                                  min_app='0.1.0', license='LGPL-3.0-or-later', **more)

    def test_windows_суммы_покрывают_dll_рядом_с_программой(self):
        e = self.make(self.windows_zip(), urls=['https://u/a.zip'])
        self.assertEqual(sorted(os.path.basename(n) for n in e['file_sha256']),
                         ['avcodec-63.dll', 'ffmpeg.exe', 'ffprobe.exe'])
        self.assertEqual(e['archive']['urls'], ['https://u/a.zip'])
        self.assertFalse({'min_os', 'source_file', 'macos_team_id'} & set(e) or 'file' in e['archive'])

    def test_min_os_из_байтов(self):
        path = self.zip([('bin/ffmpeg', macho((11, 0, 0)), 0o755), ('bin/ffprobe', macho((12, 3, 1)), 0o755),
                         ('LICENSES/x', b'x', 0o644)])
        e = self.make(path, platform='macos-aarch64', rehost=True, source_file='ffmpeg-9.1.tar.xz')
        self.assertEqual((e['min_os'], e['archive']['file'], set(e['file_sha256'])),
                         ('12.3.1', 'a.zip', {'bin/ffmpeg', 'bin/ffprobe'}))
        for program, needle in ((b'#!', 'no Mach-O inside'), (macho(), 'does not say which macOS it needs'),
                                (b'\xca\xfe\xba\xbe', 'does not say which macOS it needs')):
            self.refuses(needle, self.make, self.zip([('deno', program, 0o755)]), name='deno', platform='macos-aarch64')
        self.assertEqual(fslib.macho_minos(macho((12, 0, 0))), '12.0')

    def test_опасное_и_непонятное_не_становится_записью(self):
        deno = self.zip([('deno.exe', b'x', 0o755)])
        for needle, path, more in (
            ('symlink', self.zip([('deno.exe', b'/bin/sh', 0o120777)]), {}),
            ('unsafe path', self.zip([('../evil', b'x', 0o644)]), {}),
            ('unsafe path', self.zip([('C:evil', b'x', 0o644)]), {}),
            ('no deno.exe inside', self.zip([('other.exe', b'x', 0o755)]), {}),
            ('not a safe directory name', deno, dict(version='../2.9.8')),
            ('not a safe directory name', deno, dict(version='.hidden')),
            ('must be one word', deno, dict(reports='2.9.8 x')),
            ('unknown component', deno, dict(platform='linux-x86_64')),
            ('exactly one bin/ffmpeg.exe', deno, dict(name='ffmpeg')),
        ):
            with self.subTest(needle):
                self.refuses(needle, self.make, path, **dict(dict(name='deno'), **more))

    def test_версии_сравниваются_как_в_приложении(self):
        for a, b, le in (('0.2.0', '0.10.0', True), ('0.2', '0.2.0', True), ('1.0.0', '0.9.9', False),
                         ('11.0', '11.7.10', True), ('12.0', '11.7.10', False)):
            self.assertEqual(fslib.version_le(a, b), le, (a, b))


class Установка(ZipCase):
    def test_ставит_и_сверяет(self):
        path = self.windows_zip()
        e = entries.make_entry(path, name='ffmpeg', version='9.1', reports='9.1', platform='windows-x86_64',
                               min_app='0.1.0', license='LGPL-3.0-or-later')
        exe = archive.install(path, e, self.tmp())
        self.assertEqual(fslib.read_bytes(exe['ffprobe']), b'MZ2')
        self.refuses('is not the archive', archive.install, self.windows_zip(), dict(e, archive=dict(e['archive'], size=1)), self.tmp())
        dll = next(n for n in e['file_sha256'] if n.endswith('.dll'))
        self.refuses('avcodec-63.dll differs', archive.install, path,
                     dict(e, file_sha256=dict(e['file_sha256'], **{dll: 'a' * 64})), self.tmp())

    def test_бомба_обрывается(self):
        path = self.zip([('a', b'0' * 100_000, 0o644)])
        self.refuses('unpacks to more than', archive.unpack, path, self.tmp(), 50_000)
        archive.unpack(path, self.tmp(), 100_000)


class Windows(ZipCase):
    def pin(self, out, tags):
        with mock.patch.object(pin_windows.policy, 'load', return_value=PINS):
            return pin_windows.main(['--platform', 'windows-x86_64', '--candidates', tags, '--out', out])

    def test_отказ_кандидата_не_роняет_прогон(self):
        def candidate(tag, *_):
            if tag == 'a':
                raise subprocess.TimeoutExpired(['ffmpeg.exe'], 60)
            if tag == 'b':
                raise SystemExit('symlink in the archive')
            return {'version': tag}
        with mock.patch.object(pin_windows, 'pin', side_effect=candidate) as pin:
            out = self.tmp()
            self.pin(out, 'a b c d')
            self.assertEqual([call.args[0] for call in pin.call_args_list], ['a', 'b', 'c'])
            self.assertEqual(fslib.load_json(os.path.join(out, 'ffmpeg-windows-x86_64.entry.json')), {'version': 'c'})
            out = self.tmp()
            self.refuses('no candidate passed', self.pin, out, 'a b')
            self.assertEqual(os.listdir(out), [])

    def test_кандидат_качается_сверяется_и_ничего_не_оставляет(self):
        asset = 'ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip'
        source = self.windows_zip(asset)
        line = f'{fslib.sha256_file(source)}  {asset}\n'
        for sums, smoke, why in (
            (line, None, None),
            (line, SystemExit('canary: it does not start'), 'it does not start'),
            (f'{"a" * 64}  {asset}\n', None, 'BtbN says'),
            ('', None, 'expected exactly one'),
        ):
            out = self.tmp()
            with mock.patch.object(fslib, 'http_get', return_value=sums.encode()), \
                    mock.patch.object(fslib, 'download', side_effect=lambda url, dest: shutil.copyfile(source, dest)), \
                    mock.patch.object(canary, 'smoke', side_effect=smoke), \
                    mock.patch.object(fslib, 'gh_warning') as warning:
                if why:
                    self.refuses('no candidate passed', self.pin, out, BTBN_TAG)
                else:
                    self.pin(out, BTBN_TAG)
            if why:
                self.assertIn(why, warning.call_args.args[0])
                self.assertEqual(os.listdir(out), [])
                continue
            e = fslib.load_json(os.path.join(out, 'ffmpeg-windows-x86_64.entry.json'))
            self.assertEqual((e['version'], e['reports']), ('9.1-btbn20261130', 'n9.1-7-gb19b76de55-20261130'))
            self.assertEqual(btbn.tag_from_url(e['archive']['urls'][0]), BTBN_TAG)


class Deno(ZipCase):
    def test_суммы_издателя_в_обоих_форматах(self):
        for asset, start in (('deno-aarch64-apple-darwin.zip', '5cd46d6268f6f78f'),
                             ('deno-x86_64-pc-windows-msvc.zip', 'a0c3101b4158d1df')):
            got = pin_deno.upstream_sha256(fx(f'{asset}.sha256sum'), asset)
            self.assertTrue(len(got) == 64 and got.startswith(start), got)
        self.refuses('no sha256 of', pin_deno.upstream_sha256, '<html>', 'deno.zip')

    def test_неподписанный_не_запускается(self):
        source = self.zip([('deno.exe', b'MZ', 0o755)])
        sums = f'{fslib.sha256_file(source)}  {pin_deno.ASSETS["windows-x86_64"]}\n'.encode()
        with mock.patch.object(fslib, 'http_get', return_value=sums), \
                mock.patch.object(fslib, 'download', side_effect=lambda url, dest: shutil.copyfile(source, dest)), \
                mock.patch.object(pin_deno, 'check_signature', side_effect=SystemExit('not signed')) as signature, \
                mock.patch.object(pin_deno, 'smoke') as smoke:
            self.refuses('not signed', pin_deno.pin, '2.9.8', 'windows-x86_64', PINS, self.tmp())
            smoke.assert_not_called()
            signature.side_effect = None
            e = pin_deno.pin('2.9.8', 'windows-x86_64', PINS, self.tmp())
            self.assertEqual((e['canary'], e['license'], smoke.call_count), (True, 'MIT', 1))
            self.refuses('outside the policy', pin_deno.pin, '3.0.0', 'windows-x86_64', PINS, self.tmp())
        with mock.patch.object(fslib, 'http_get', return_value=b'a' * 64 + b'  ' + pin_deno.ASSETS['windows-x86_64'].encode()), \
                mock.patch.object(fslib, 'download', side_effect=lambda url, dest: shutil.copyfile(source, dest)):
            self.refuses('the publisher says', pin_deno.pin, '2.9.8', 'windows-x86_64', PINS, self.tmp())

    def test_подписант_на_windows_сверяется_целиком(self):
        def check(answer):
            done = subprocess.CompletedProcess([], 0, stdout=answer, stderr='')
            with mock.patch.dict(os.environ, SystemRoot='C:\\Windows'), \
                    mock.patch.object(pin_deno.subprocess, 'run', return_value=done) as run:
                pin_deno.check_signature('C:\\w\\deno.exe', 'windows-x86_64', PINS, 'C:\\empty')
            return run.call_args
        call = check('Valid|CN=Deno Land Inc., O=Deno Land Inc., C=US\r\n')
        # Голое имя нашлось бы и в текущем каталоге — корне checkout
        self.assertTrue(call.args[0][0].startswith('C:\\Windows') and call.args[0][0].endswith('powershell.exe'))
        self.assertEqual(call.kwargs['cwd'], 'C:\\empty')
        for answer in ('Valid|CN=Evil, O=Deno Land Inc. Evil', 'Valid|CN=Evil, XO=Deno Land Inc.',
                       'NotSigned|CN=Deno Land Inc., O=Deno Land Inc.', ''):
            self.refuses('is not signed by', check, answer)


class Пересчёт(ZipCase):
    """Запись, которую прислал job, сверяется с архивом с того же адреса."""

    def recount(self, *reported, source, asset):
        line = f'{fslib.sha256_file(source)}  {asset}\n'
        with mock.patch.object(fslib, 'http_get', return_value=line.encode()), \
                mock.patch.object(fslib, 'download', side_effect=lambda url, dest: shutil.copyfile(source, dest) and dest):
            if not reported:  # честный job: та же запись и отметка канарейки
                with mock.patch.object(canary, 'smoke', side_effect=lambda _, e, *__: e.update(canary=True)), \
                        mock.patch.object(pin_deno, 'check_signature'), mock.patch.object(pin_deno, 'smoke'):
                    return pin_deno.pin('2.9.8', 'windows-x86_64', PINS, self.tmp()) if asset.startswith('deno') else \
                        pin_windows.pin(BTBN_TAG, 'windows-x86_64', PINS, self.tmp())
            return make_manifest.recount(reported, PINS)

    def test_подправленная_запись_не_проходит(self):
        asset = 'ffmpeg-n9.1-7-gb19b76de55-win64-lgpl-shared-9.1.zip'
        for given in (dict(source=self.zip([('deno.exe', b'MZ', 0o755)]), asset=pin_deno.ASSETS['windows-x86_64']),
                      dict(source=self.windows_zip(asset), asset=asset)):
            honest = self.recount(**given)
            self.recount(honest, **given)
            for field, value in (('source', 'https://github.com/x\nsame     deno 2.9.8'), ('min_app', '9.0.0'),
                                 ('unpacked_size', 1), ('file_sha256', {}), ('archive', dict(honest['archive'], size=1)),
                                 ('macos_team_id', 'EVIL')):
                with self.subTest(f'{honest["name"]}: {field}'):
                    self.refuses('the archive says', self.recount, dict(honest, **{field: value}), **given)

    def test_нашу_сборку_перекачать_неоткуда(self):
        with mock.patch.object(fslib, 'download', side_effect=AssertionError('не из сети')):
            make_manifest.recount([built('ffmpeg', '9.1-fs2', 'macos-aarch64')], PINS)


class Релиз(ZipCase):
    PREFIX = f'{OURS}tools-2/'

    def build(self, **info):
        """Прогон, который собрал ffmpeg для arm64: (манифест, каталог с присланным, архив)."""
        dist = self.tmp()
        sources = {'ffmpeg-9.1.tar.xz': b'ffmpeg', 'ffmpeg-9.1.tar.xz.asc': b'sig', 'opus-1.6.1.tar.gz': b'opus'}
        for name, data in sources.items():
            with open(os.path.join(dist, name), 'wb') as f:
                f.write(data)
        record = {
            'version': '9.1-fs2', 'ffmpeg_version': '9.1', 'platform': 'macos-aarch64', 'configure': '--disable-gpl',
            'source': {'file': 'ffmpeg-9.1.tar.xz', 'sha256': fslib.sha256_bytes(b'ffmpeg'),
                       'signature': 'ffmpeg-9.1.tar.xz.asc', 'signed_by': 'FCF9'},
            'third_party': [{'name': 'opus', 'version': '1.6.1', 'license': 'BSD-3-Clause',
                             'source_file': 'opus-1.6.1.tar.gz', 'sha256': fslib.sha256_bytes(b'opus')}],
            'build_scripts': {'file': fslib.recipe_name(REPO) + '.tar.gz'}, **info}
        name = 'ffmpeg-9.1-fs2-macos-aarch64.zip'
        shutil.copyfile(self.zip([('BUILDINFO.json', json.dumps(record).encode(), 0o644)]), os.path.join(dist, name))
        fslib.write_text(os.path.join(dist, 'canary-9.1-fs2-macos-aarch64.json'), '{}\n')
        e = built('ffmpeg', '9.1-fs2', 'macos-aarch64')
        e['archive'] = {'urls': [], 'file': name, 'size': os.path.getsize(os.path.join(dist, name)),
                        'sha256': fslib.sha256_file(os.path.join(dist, name))}
        manifest = os.path.join(self.tmp(), 'tools-manifest.json')
        fslib.dump_json(make_manifest.build(published(), [e], 2, self.PREFIX, PINS, NOW), manifest)
        return manifest, dist

    def bundle(self, manifest, *dist):
        out = os.path.join(self.tmp(), 'release')
        lgpl_bundle.bundle(manifest, self.PREFIX, list(dist), out)
        return out

    def test_в_релизе_всё_чего_требует_lgpl(self):
        manifest, dist = self.build()
        out = self.bundle(manifest, dist)
        self.assertEqual(sorted(os.listdir(out)), sorted([
            'tools-manifest.json', 'ffmpeg-9.1-fs2-macos-aarch64.zip', 'canary-9.1-fs2-macos-aarch64.json',
            'configure-9.1-fs2-macos-aarch64.txt', 'BUILDINFO-9.1-fs2-macos-aarch64.json', 'ffmpeg-9.1.tar.xz',
            'ffmpeg-9.1.tar.xz.asc', 'opus-1.6.1.tar.gz', 'changes.diff', fslib.recipe_name(REPO) + '.tar.gz',
            'SOURCES.md', 'NOTES.md']))
        sources = fslib.read_text(os.path.join(out, 'SOURCES.md'))
        self.assertIn('FFMPEG_VERSION=9.1 FS_BUILD_LABEL=fs2 scripts/build-macos.sh arm64', sources)
        self.assertIn(fslib.ABOUT, sources)
        self.assertIn('autobuild-2026-11-30-12-45', sources)

    def test_без_своих_сборок_только_манифест(self):
        manifest = os.path.join(self.tmp(), 'tools-manifest.json')
        fslib.dump_json(make_manifest.build(published(), [], 2, self.PREFIX, PINS, NOW), manifest)
        self.assertEqual(sorted(os.listdir(self.bundle(manifest))), ['NOTES.md', 'SOURCES.md', 'tools-manifest.json'])

    def test_отказы(self):
        manifest, dist = self.build(build_scripts={'file': 'other.tar.gz'})
        self.refuses('was built by other.tar.gz', self.bundle, manifest, dist)
        manifest, dist = self.build()
        other = self.tmp()
        fslib.write_text(os.path.join(other, 'opus-1.6.1.tar.gz'), 'another opus')
        self.refuses('opus-1.6.1.tar.gz: want one file', self.bundle, manifest, dist, other)
        os.remove(os.path.join(dist, 'ffmpeg-9.1.tar.xz.asc'))
        self.refuses('ffmpeg-9.1.tar.xz.asc: want one file', self.bundle, manifest, dist)
        manifest, dist = self.build()
        fslib.write_text(os.path.join(dist, 'ffmpeg-9.1.tar.xz.asc'), '')
        self.refuses('is empty: GitHub does not accept', self.bundle, manifest, dist)

    def test_строка_о_правках_для_git_пустой_патч(self):
        d = self.tmp()
        fslib.write_text(os.path.join(d, 'changes.diff'), lgpl_bundle.NO_CHANGES)
        subprocess.run(['git', 'init', '-q', d], check=True)
        subprocess.run(['git', '-C', d, 'apply', '--allow-empty', '--check', 'changes.diff'], check=True)

    def test_архив_скриптов_назван_содержимым_и_повторим(self):
        name, data = lgpl_bundle.scripts_tarball(REPO)
        self.assertEqual((name, data), lgpl_bundle.scripts_tarball(REPO))
        path = os.path.join(self.tmp(), name)
        with open(path, 'wb') as f:
            f.write(data)
        with tarfile.open(path) as t:
            files = {m.name.split('/', 1)[1]: m for m in t.getmembers()}
        self.assertTrue(files['scripts/build-macos.sh'].mode & 0o100)
        self.assertLessEqual({'LICENSE', 'ci/pins.json', 'scripts/package.py', '.github/workflows/tools-release.yml'}, set(files))
        self.assertFalse([n for n in files if '/tests/' in n or n.endswith(('.pyc', '.DS_Store'))])

        repo = self.tmp()
        shutil.copyfile(os.path.join(REPO, 'LICENSE'), os.path.join(repo, 'LICENSE'))
        shutil.copytree(os.path.join(REPO, 'scripts'), os.path.join(repo, 'scripts'))
        before = fslib.recipe_name(repo)
        script = os.path.join(repo, 'scripts', 'build-macos.sh')
        os.chmod(script, os.stat(script).st_mode & ~0o111)
        self.assertNotEqual(fslib.recipe_name(repo), before)


if __name__ == '__main__':
    unittest.main()
