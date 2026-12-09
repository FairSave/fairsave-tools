#!/usr/bin/env python3
"""Запись манифеста для одного архива. Факты — из БАЙТОВ, не из конфигурации.

Единственное место, где считается запись: её зовут scripts/package.py (наша сборка
macOS), ci/pin_deno.py (deno с upstream) и ci/pin_windows.py (BtbN month-end).

Из архива берутся:
  * size, sha256, unpacked_size — ровно то, что приложение сверит при загрузке
    и чем ограничит распаковку (+10 %: zip-бомба обрывается рано);
  * карта файлов — проверяется, что каждый путь есть в архиве и безопасен
    (те же правила, что manifest::safe_relative приложения);
  * file_sha256 — сумма каждого исполняемого файла; для Windows — ещё и всех DLL
    рядом с ffmpeg.exe (их грузит ffmpeg.exe: подмена DLL = подмена ffmpeg);
  * min_os (macOS) — САМЫЙ ВЫСОКИЙ minos среди Mach-O в архиве (vtool). Сборка
    без MACOSX_DEPLOYMENT_TARGET несёт minos хоста — вживую 27.0 — и fs-verify её
    не пропустит.

Использование (CLI — для ручной сверки; скрипты импортируют make_entry):
  entry.py <archive.zip> --name ffmpeg --version 9.0.2-fs1 --reports 9.0.2-fs1 \\
           --platform macos-aarch64 [--min-app 0.1.0] [--license LGPL-2.1-or-later] \\
           [--url UPSTREAM ...] [--no-rehost] [--source URL | --source-file F] [--team-id 2H4KBF436B]
"""
import argparse
import os
import re
import shutil
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fslib  # noqa: E402

MACHO_MAGIC = (b'\xcf\xfa\xed\xfe', b'\xca\xfe\xba\xbe', b'\xfe\xed\xfa\xcf', b'\xbe\xba\xfe\xca')


def safe_version(v):
    """Как manifest::safe_version приложения: версия — имя каталога <name>/<version>/."""
    return bool(v) and len(v) <= 64 and not v.startswith('.') and re.fullmatch(r'[A-Za-z0-9._+-]+', v) is not None


def default_files(name, platform, names):
    """Карта файлов по умолчанию. BtbN кладёт всё в <верхняя папка>/bin/, наш архив — в bin/."""
    exe = '.exe' if platform.startswith('windows') else ''
    if name == 'deno':
        return {'deno': f'deno{exe}'}
    found = {}
    for prog in ('ffmpeg', 'ffprobe'):
        hits = [n for n in names if n == f'bin/{prog}{exe}' or n.endswith(f'/bin/{prog}{exe}')]
        if len(hits) != 1:
            raise SystemExit(f'archive must contain exactly one bin/{prog}{exe}, found {hits}')
        found[prog] = hits[0]
    if os.path.dirname(found['ffmpeg']) != os.path.dirname(found['ffprobe']):
        raise SystemExit(f'ffmpeg and ffprobe must sit in one dir (yt-dlp takes ffprobe from ffmpeg\'s dir): {found}')
    return found


def macos_min_os(zip_path, names):
    """Самый высокий minos среди Mach-O архива: каждый файл должен стартовать на min_os."""
    mins = []
    work = tempfile.mkdtemp(prefix='fs-entry-', dir=os.path.dirname(os.path.abspath(zip_path)))
    try:
        with zipfile.ZipFile(zip_path) as z:
            for n in names:
                with z.open(n) as f:
                    if f.read(4) not in MACHO_MAGIC:
                        continue
                p = os.path.join(work, 'm')
                with z.open(n) as src, open(p, 'wb') as dst:
                    shutil.copyfileobj(src, dst)
                v = fslib.macho_minos(p)
                if not v:
                    raise SystemExit(f'{n}: Mach-O without LC_BUILD_VERSION minos')
                mins.append(v)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return max(mins, key=fslib.vtuple) if mins else None


def make_entry(zip_path, name, version, reports, platform, min_app, license_id, files=None, upstream_urls=(),
               rehost=True, source=None, source_file=None, macos_team_id=None, min_os=None):
    if platform not in fslib.PLATFORMS:
        raise SystemExit(f'unknown platform {platform!r} (the app names them {fslib.PLATFORMS})')
    if name not in ('ffmpeg', 'deno'):
        raise SystemExit(f'unknown component {name!r}')
    if not safe_version(version):
        raise SystemExit(f'version {version!r} is not a safe directory name')
    if not reports or any(c.isspace() for c in reports):
        raise SystemExit(f'reports {reports!r} must be one word (the app compares the first token of -version)')
    if bool(source) and bool(source_file):
        raise SystemExit('source and source_file exclude each other')
    facts = fslib.zip_facts(zip_path)
    names = facts['names']
    files = dict(files or default_files(name, platform, names))
    for k, p in files.items():
        if not fslib.safe_relative(p) or p not in names:
            raise SystemExit(f'{zip_path}: file map {k} -> {p} is unsafe or not in the archive')
    targets = set(files.values())
    if name == 'ffmpeg' and platform.startswith('windows'):
        bindir = os.path.dirname(files['ffmpeg'])
        targets |= {n for n in names if os.path.dirname(n) == bindir and n.lower().endswith('.dll')}
    entry = {
        'name': name,
        'version': version,
        'reports': reports,
        'platform': platform,
        'min_app': min_app,
    }
    if platform.startswith('macos'):
        found = macos_min_os(zip_path, names)
        if min_os and found and fslib.vtuple(found) > fslib.vtuple(min_os):
            raise SystemExit(f'{zip_path}: a Mach-O needs macOS {found}, more than the declared {min_os}')
        entry['min_os'] = min_os or found
        if not entry['min_os']:
            raise SystemExit(f'{zip_path}: no Mach-O found, cannot tell min_os')
    elif min_os:
        entry['min_os'] = min_os
    archive = {'urls': list(upstream_urls), 'size': facts['size'], 'sha256': facts['sha256']}
    if rehost:
        archive['file'] = os.path.basename(zip_path)
    if not archive['urls'] and not rehost:
        raise SystemExit(f'{zip_path}: neither an upstream URL nor our own release copy')
    entry['archive'] = archive
    entry['unpacked_size'] = facts['unpacked_size']
    entry['files'] = files
    entry['file_sha256'] = fslib.zip_member_sha256(zip_path, sorted(targets))
    entry['license'] = license_id
    if source:
        entry['source'] = source
    if source_file:
        entry['source_file'] = source_file
    if macos_team_id:
        entry['macos_team_id'] = macos_team_id
    return entry


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('archive')
    ap.add_argument('--name', required=True, choices=('ffmpeg', 'deno'))
    ap.add_argument('--version', required=True)
    ap.add_argument('--reports', required=True)
    ap.add_argument('--platform', required=True, choices=fslib.PLATFORMS)
    ap.add_argument('--min-app', default='0.1.0')
    ap.add_argument('--min-os')
    ap.add_argument('--license')
    ap.add_argument('--url', action='append', default=[])
    ap.add_argument('--no-rehost', action='store_true')
    ap.add_argument('--source')
    ap.add_argument('--source-file')
    ap.add_argument('--team-id')
    a = ap.parse_args(argv)
    lic = a.license or ('MIT' if a.name == 'deno' else 'LGPL-2.1-or-later')
    e = make_entry(a.archive, a.name, a.version, a.reports, a.platform, a.min_app, lic, upstream_urls=a.url,
                   rehost=not a.no_rehost, source=a.source, source_file=a.source_file, macos_team_id=a.team_id,
                   min_os=a.min_os)
    fslib.dump_json(e)


if __name__ == '__main__':
    main()
