#!/usr/bin/env python3
"""Упаковать собранные ffmpeg и ffprobe в архив, который скачает приложение.

  package.py <arm64|x86_64>     окружение — из common.sh

Архив: bin/ (подпись ad hoc: без неё arm64 не запускает), LICENSES/ и BUILDINFO.json — чем, из чего
и с какими настройками собрано. Одни и те же входы дают одни и те же байты, поэтому в BUILDINFO нет
ничего о машине сборщика. Zip, а не tar.xz: приложение распаковывает в процессе и только его.
"""
import json
import os
import subprocess
import sys
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'ci'))
import fslib  # noqa: E402
import policy  # noqa: E402
from entry import make_entry  # noqa: E402

# имя, версия в common.sh, лицензия, архив исходников
LIBRARIES = [
    ('libvpx', 'VPX_V', 'BSD-3-Clause', 'libvpx-{}.tar.gz'),
    ('dav1d', 'DAV1D_V', 'BSD-2-Clause', 'dav1d-{}.tar.xz'),
    ('SVT-AV1', 'SVT_V', 'BSD-3-Clause-Clear', 'SVT-AV1-v{}.tar.gz'),
    ('opus', 'OPUS_V', 'BSD-3-Clause', 'opus-{}.tar.gz'),
]


def tool(*cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


def signed(path, into):
    """Копия программы с подписью ad hoc: её CodeDirectory без времени, байты повторимы."""
    out = os.path.join(into, os.path.basename(path))
    with open(out, 'wb') as f:
        f.write(fslib.read_bytes(path))
    os.chmod(out, 0o755)
    tool('codesign', '--force', '--sign', '-', out)
    tool('codesign', '--verify', '--strict', out)
    return fslib.read_bytes(out)


def notice(info):
    source = info['source']
    return '\n'.join([
        f'FairSave ffmpeg build {info["version"]} ({info["platform"]})', '',
        f'{fslib.ABOUT}.',
        'FFmpeg is licensed under the GNU Lesser General Public License version 2.1 or later;',
        'this build contains no GPL or nonfree code (--disable-gpl --disable-version3 --disable-nonfree).', '',
        'The corresponding source is published in the same GitHub release as this archive:',
        f'  {source["file"]} (unmodified) and {source["signature"]}, signed by the FFmpeg release key',
        f'  {source["signed_by"]}',
        *[f'  {t["source_file"]} ({t["name"]} {t["version"]}, {t["license"]})' for t in info['third_party']],
        f'  {info["build_scripts"]["file"]} (the scripts that built it)', '',
        f'configure: {info["configure"]}', ''])


def main():
    arch = sys.argv[1]
    env = os.environ
    root, ffmpeg, label = env['FS_BUILD_ROOT'], env['FFMPEG_VERSION'], env['FS_BUILD_LABEL']
    platform = {'arm64': 'macos-aarch64', 'x86_64': 'macos-x86_64'}[arch]
    version, pins = f'{ffmpeg}-{label}', policy.load()
    built = os.path.join(root, 'out', f'ffmpeg-{arch}-{label}')
    src, dist = os.path.join(root, 'src'), os.path.join(root, 'dist')
    work = os.path.join(root, 'build', f'pkg-{arch}-{label}')
    os.makedirs(dist, exist_ok=True)
    os.makedirs(work, exist_ok=True)

    programs = {f'bin/{p}': signed(os.path.join(built, 'bin', p), work) for p in ('ffmpeg', 'ffprobe')}
    tarball = f'ffmpeg-{ffmpeg}.tar.xz'
    info = {
        'format': 'fairsave-buildinfo/1', 'component': 'ffmpeg', 'version': version, 'ffmpeg_version': ffmpeg,
        'platform': platform, 'license': 'LGPL-2.1-or-later',
        'configure': fslib.read_text(os.path.join(built, 'configure.txt')).strip(),
        'files': {name: {'sha256': fslib.sha256_bytes(data), 'size': len(data)} for name, data in programs.items()},
        'source': {'file': tarball, 'sha256': fslib.sha256_file(os.path.join(src, tarball)),
                   'upstream': f'https://ffmpeg.org/releases/{tarball}',
                   'signature': f'{tarball}.asc', 'signed_by': env['FFMPEG_KEY_FPR']},
        'third_party': [{'name': name, 'version': env[v], 'license': spdx, 'source_file': pattern.format(env[v]),
                         'sha256': fslib.sha256_file(os.path.join(src, pattern.format(env[v])))}
                        for name, v, spdx, pattern in LIBRARIES],
        'toolchain': {'clang': tool('clang', '--version').splitlines()[0],
                      'sdk': tool('xcrun', '--sdk', 'macosx', '--show-sdk-version'),
                      'macos_deployment_target': pins['ffmpeg']['macos_min']},
        'build_scripts': {'file': fslib.recipe_name(REPO) + '.tar.gz'},
    }

    ffmpeg_src = os.path.join(root, 'build', f'src-ffmpeg-{ffmpeg}')
    texts = {'COPYING.LGPLv2.1': os.path.join(ffmpeg_src, 'COPYING.LGPLv2.1'),
             'FFmpeg-LICENSE.md': os.path.join(ffmpeg_src, 'LICENSE.md')}
    deps = os.path.join(root, 'out', f'deps-{arch}', 'licenses')
    texts.update({f: os.path.join(deps, f) for f in os.listdir(deps)})
    members = {**programs, 'BUILDINFO.json': (json.dumps(info, indent=2) + '\n').encode(),
               'LICENSES/NOTICE.txt': notice(info).encode(),
               **{f'LICENSES/{name}': fslib.read_bytes(path) for name, path in texts.items()}}

    archive = os.path.join(dist, f'ffmpeg-{version}-{platform}.zip')
    with zipfile.ZipFile(archive, 'w') as z:
        for name in sorted(members):
            member = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            member.create_system = 3  # unix: права читает приложение
            member.external_attr = (0o100000 | (0o755 if name in programs else 0o644)) << 16
            member.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(member, members[name], compresslevel=9)

    # reports == version: --extra-version вшивает метку в первую строку `ffmpeg -version`
    entry = make_entry(archive, name='ffmpeg', version=version, reports=version, platform=platform,
                       min_app=pins['min_app'], license='LGPL-2.1-or-later', rehost=True, source_file=tarball)
    fslib.dump_json(entry, archive + '.entry.json')
    print(f'{archive}: {entry["archive"]["size"]:,} bytes, macOS {entry["min_os"]}+, sha256 {entry["archive"]["sha256"]}')


if __name__ == '__main__':
    main()
