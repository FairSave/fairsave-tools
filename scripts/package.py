#!/usr/bin/env python3
"""Упаковать собранные ffmpeg+ffprobe в архив, который скачивает приложение.

Использование: package.py <arch arm64|x86_64>   (окружение: FS_BUILD_ROOT, FFMPEG_VERSION,
               FS_BUILD_LABEL, FS_MIN_APP; всё как у остальных scripts/*.sh)

Почему zip, а не tar.xz из исследования: приложение распаковывает архив внутри
процесса крейтом zip (только deflate) — /usr/bin/tar вешает com.apple.quarantine
на каждый файл (D7). Цена замерена: smartcut arm64 в tar.xz 10.5 МБ, в zip ≈27.5 МБ —
zip жмёт каждый файл отдельно, а ffmpeg и ffprobe на ~95 % одинаковые (xz с окном
64 МБ хранил второй почти бесплатно).

Раскладка архива (без симлинков, детерминированно):
  bin/ffmpeg, bin/ffprobe          ad-hoc подпись (arm64 без подписи не стартует вовсе)
  LICENSES/                        LGPL 2.1 FFmpeg, его LICENSE.md, лицензии libvpx/dav1d/SVT-AV1/opus, NOTICE.txt
  BUILDINFO.json                   версия, строка configure, sha256 каждого файла, исходники и их суммы
                                   — только то, что пересборка из опубликованных скриптов повторит
Рядом в $FS_BUILD_ROOT/dist: сам zip, <zip>.entry.json (заготовка записи манифеста),
BUILDINFO-<platform>.json (полная запись: ещё коммит, macOS раннера, путь Xcode) и
configure-<platform>.txt — они тоже уходят в релиз.
"""
import json
import os
import platform as host_platform
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, 'ci'))
import entry as manifest_entry  # noqa: E402
import fslib  # noqa: E402

ABOUT = 'This software uses libraries from the FFmpeg project under the LGPLv2.1'
# Фиксированное время в zip: одинаковые входы -> побайтно одинаковый архив.
ZIP_TIME = (2020, 1, 1, 0, 0, 0)

THIRD_PARTY = [
    # имя, переменная версии в common.sh, лицензия (SPDX), шаблон файла исходников
    ('libvpx', 'VPX_V', 'BSD-3-Clause', 'libvpx-{v}.tar.gz'),
    ('dav1d', 'DAV1D_V', 'BSD-2-Clause', 'dav1d-{v}.tar.xz'),
    ('SVT-AV1', 'SVT_V', 'BSD-3-Clause-Clear', 'SVT-AV1-v{v}.tar.gz'),
    ('opus', 'OPUS_V', 'BSD-3-Clause', 'opus-{v}.tar.gz'),
]


def common_vars():
    """Версии библиотек — из common.sh, единственного места, где они прибиты."""
    out = {}
    with open(os.path.join(HERE, 'common.sh'), encoding='utf-8') as f:
        for line in f:
            for stmt in line.split(';'):
                stmt = stmt.strip()
                if '=' in stmt and stmt.split('=', 1)[0] in ('VPX_V', 'DAV1D_V', 'SVT_V', 'OPUS_V'):
                    k, v = stmt.split('=', 1)
                    out[k] = v.strip()
    return out


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()


def git_commit():
    out = subprocess.run(['git', '-C', REPO, 'rev-parse', 'HEAD'], capture_output=True, text=True, check=False)
    return out.stdout.strip() if out.returncode == 0 else 'uncommitted'


def scripts_digest():
    """sha256 над (путь, sha256) всех файлов рецепта: scripts/ и ci/ (без тестов и кэшей).
    Привязывает BUILDINFO к точным скриптам и в незакоммиченной рабочей копии."""
    items = []
    for top in ('scripts', 'ci'):
        for root, dirs, files in os.walk(os.path.join(REPO, top)):
            dirs[:] = sorted(d for d in dirs if d not in ('__pycache__', 'tests'))
            for f in sorted(files):
                if f.endswith('.pyc'):
                    continue
                full = os.path.join(root, f)
                items.append(f'{os.path.relpath(full, REPO)}\0{fslib.sha256_file(full)}\n')
    return fslib.sha256_bytes(''.join(sorted(items)).encode())


# Поля, которые пересборка повторить не может: коммит (в опубликованном архиве скриптов
# нет .git — там «uncommitted»), точная версия macOS раннера (GitHub обновляет образы) и
# путь Xcode на машине. В подписанном zip они делали sha256 архива невоспроизводимым при
# побайтно тех же bin/ffmpeg и bin/ffprobe — а SOURCES.md обещает пересборку бит в бит
# (ревью r2). Теперь они только в BUILDINFO-<v>-<p>.json релиза.
RELEASE_ONLY = {'toolchain': ('developer_dir', 'host'), 'build_scripts': ('commit',)}


def split_buildinfo(full):
    """(запись в zip — только воспроизводимое; запись релиза — целиком)."""
    in_zip = json.loads(json.dumps(full))
    for section, keys in RELEASE_ONLY.items():
        for k in keys:
            in_zip.get(section, {}).pop(k, None)
    return in_zip, full


def main():
    arch = sys.argv[1]
    root = os.environ.get('FS_BUILD_ROOT') or os.path.join(REPO, '.build')
    ffver = os.environ['FFMPEG_VERSION']  # из common.sh (план CI или политика ci/pins.json)
    label = os.environ.get('FS_BUILD_LABEL', 'fs0')
    min_app = os.environ.get('FS_MIN_APP', '0.1.0')
    plat = 'macos-' + {'arm64': 'aarch64', 'x86_64': 'x86_64'}[arch]
    version = f'{ffver}-{label}'
    prefix = os.path.join(root, 'out', f'ffmpeg-{arch}-{label}')
    stage = os.path.join(root, 'out', f'deps-{arch}')
    src = os.path.join(root, 'src')
    dist = os.path.join(root, 'dist')
    os.makedirs(dist, exist_ok=True)
    name = f'ffmpeg-{version}-{plat}'
    work = os.path.join(root, 'build', 'pkg', name)
    os.makedirs(os.path.join(work, 'bin'), exist_ok=True)

    # ad-hoc подпись на копии: CodeDirectory без метки времени — детерминирована.
    for b in ('ffmpeg', 'ffprobe'):
        dst = os.path.join(work, 'bin', b)
        with open(os.path.join(prefix, 'bin', b), 'rb') as fi, open(dst, 'wb') as fo:
            fo.write(fi.read())
        os.chmod(dst, 0o755)
        subprocess.run(['codesign', '--force', '--sign', '-', dst], check=True, capture_output=True)
        subprocess.run(['codesign', '--verify', '--strict', dst], check=True)

    configure = fslib.read_text(os.path.join(prefix, 'configure.txt')).strip()
    ffsrc = os.path.join(root, 'build', f'src-ffmpeg-{ffver}')
    tarball = f'ffmpeg-{ffver}.tar.xz'
    tp = []
    cv = common_vars()
    for (lib, var, spdx, pattern) in THIRD_PARTY:
        f = pattern.format(v=cv[var])
        tp.append({'name': lib, 'version': cv[var], 'license': spdx, 'source_file': f,
                   'sha256': fslib.sha256_file(os.path.join(src, f))})

    files = {}
    entries = {}  # путь в архиве -> (байты, режим)
    for b in ('ffmpeg', 'ffprobe'):
        data = fslib.read_bytes(os.path.join(work, 'bin', b))
        entries[f'bin/{b}'] = (data, 0o755)
        files[f'bin/{b}'] = {'sha256': fslib.sha256_bytes(data), 'size': len(data)}
    lic_src = [(os.path.join(ffsrc, 'COPYING.LGPLv2.1'), 'COPYING.LGPLv2.1'),
               (os.path.join(ffsrc, 'LICENSE.md'), 'FFmpeg-LICENSE.md')]
    lic_dir = os.path.join(stage, 'licenses')
    for f in sorted(os.listdir(lic_dir)):
        lic_src.append((os.path.join(lic_dir, f), f))
    for path, arc in lic_src:
        entries[f'LICENSES/{arc}'] = (fslib.read_bytes(path), 0o644)

    minos = fslib.macho_minos(os.path.join(work, 'bin', 'ffmpeg'))
    notice = '\n'.join([
        f'FairSave ffmpeg build {version} ({plat})',
        '',
        ABOUT + '.',
        'FFmpeg is licensed under the GNU Lesser General Public License version 2.1 or later;',
        'this build contains no GPL or nonfree code (configure: --disable-gpl --disable-version3 --disable-nonfree).',
        '',
        'Corresponding source is published in the same GitHub release as this archive:',
        f'  {tarball} (+ {tarball}.asc, signed by the FFmpeg release key FCF986EA15E6E293A5644F10B4322F04D67658D8)',
        *[f'  {t["source_file"]}  ({t["name"]} {t["version"]}, {t["license"]})' for t in tp],
        '  the build scripts (fairsave-tools-build-scripts-*.tar.gz), the configure line and changes.diff',
        'The FFmpeg sources are unmodified (changes.diff: no changes).',
        '',
        f'configure: {configure}',
        '',
    ])
    entries['LICENSES/NOTICE.txt'] = (notice.encode(), 0o644)

    toolchain = {
        'clang': run(['clang', '--version']).splitlines()[0] if run(['clang', '--version']) else '',
        'sdk': run(['xcrun', '--sdk', 'macosx', '--show-sdk-version']),
        'developer_dir': run(['xcode-select', '-p']),
        'macos_deployment_target': os.environ.get('FS_MACOS_MIN', '11.0'),
        'host': f'macOS {host_platform.mac_ver()[0]} {host_platform.machine()}',
    }
    buildinfo = {
        'format': 'fairsave-buildinfo/1',
        'component': 'ffmpeg',
        'version': version,
        'ffmpeg_version': ffver,
        'platform': plat,
        'license': 'LGPL-2.1-or-later',
        'about_text': ABOUT,
        'configure': configure,
        'min_os': minos,
        'files': files,
        'source': {'file': tarball, 'sha256': fslib.sha256_file(os.path.join(src, tarball)),
                   'upstream': f'https://ffmpeg.org/releases/{tarball}',
                   'signature': f'{tarball}.asc',
                   'signed_by': 'FCF986EA15E6E293A5644F10B4322F04D67658D8'},
        'changes': 'none: unmodified upstream release (changes.diff: no changes)',
        'third_party': tp,
        'toolchain': toolchain,
        'build_scripts': {'commit': git_commit(), 'tree_sha256': scripts_digest(),
                          'release_asset': 'fairsave-tools-build-scripts-*.tar.gz (same GitHub release)'},
    }
    in_zip, full = split_buildinfo(buildinfo)
    bi_bytes = (json.dumps(in_zip, indent=2, ensure_ascii=False) + '\n').encode()
    entries['BUILDINFO.json'] = (bi_bytes, 0o644)

    out_zip = os.path.join(dist, f'{name}.zip')
    with zipfile.ZipFile(out_zip + '.part', 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for arc in sorted(entries):
            data, mode = entries[arc]
            zi = zipfile.ZipInfo(arc, date_time=ZIP_TIME)
            zi.create_system = 3  # unix: крейт zip в приложении читает unix_mode()
            zi.external_attr = (0o100000 | mode) << 16
            zi.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(zi, data, compresslevel=9)
    os.replace(out_zip + '.part', out_zip)

    # Запись манифеста — из байтов готового архива (ci/entry.py), как для deno и BtbN.
    # reports == version: --extra-version=fs<N> делает первую строку
    # «ffmpeg version 9.0.2-fs<N> Copyright…», и smoke-тест приложения сверяет именно её.
    entry = manifest_entry.make_entry(
        out_zip, 'ffmpeg', version, version, plat, min_app, 'LGPL-2.1-or-later',
        files={'ffmpeg': 'bin/ffmpeg', 'ffprobe': 'bin/ffprobe'}, rehost=True, source_file=tarball, min_os=minos)
    if entry['file_sha256'] != {k: v['sha256'] for k, v in files.items()}:
        raise SystemExit('zip members differ from what BUILDINFO.json records')
    fslib.dump_json(entry, out_zip + '.entry.json')
    with open(os.path.join(dist, f'BUILDINFO-{version}-{plat}.json'), 'wb') as f:
        f.write((json.dumps(full, indent=2, ensure_ascii=False) + '\n').encode())
    with open(os.path.join(dist, f'configure-{version}-{plat}.txt'), 'w', encoding='utf-8') as f:
        f.write(configure + '\n')
    print(json.dumps({'archive': os.path.basename(out_zip), 'size': entry['archive']['size'],
                      'sha256': entry['archive']['sha256'], 'unpacked_size': entry['unpacked_size'], 'min_os': minos,
                      'files': {k: v['sha256'][:16] for k, v in files.items()}}))


if __name__ == '__main__':
    main()
