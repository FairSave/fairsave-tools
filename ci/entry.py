"""Запись манифеста для одного архива: размер, суммы и min_os — из его байтов, а не из слов."""
import os
import re
import zipfile

import fslib


def programs(name, platform, names):
    """Карта файлов: BtbN кладёт программы в <папка>/bin/, наш архив — в bin/, deno — в корень."""
    exe = '.exe' if platform.startswith('windows') else ''
    if name == 'deno':
        return {'deno': f'deno{exe}'}
    found = {}
    for prog in ('ffmpeg', 'ffprobe'):
        hits = [n for n in names if f'/{n}'.endswith(f'/bin/{prog}{exe}')]
        if len(hits) != 1:
            raise SystemExit(f'the archive must hold exactly one bin/{prog}{exe}, found {hits}')
        found[prog] = hits[0]
    if os.path.dirname(found['ffmpeg']) != os.path.dirname(found['ffprobe']):
        raise SystemExit(f'yt-dlp looks for ffprobe next to ffmpeg: {found}')
    return found


def min_os(zip_path, names):
    """Самый высокий minos среди программ архива: каждая обязана запуститься."""
    mins = []
    with zipfile.ZipFile(zip_path) as z:
        for n in names:
            data = z.read(n)
            if data[:4] not in fslib.MACHO_MAGIC:
                continue
            found = fslib.macho_minos(data)
            if not found:
                raise SystemExit(f'{zip_path}: {n} does not say which macOS it needs')
            mins.append(found)
    if not mins:
        raise SystemExit(f'{zip_path}: no Mach-O inside')
    return max(mins, key=fslib.vtuple)


def make_entry(zip_path, *, name, version, reports, platform, min_app, license, urls=(), rehost=False,
               source=None, source_file=None, macos_team_id=None):
    """rehost и source_file — файлы этого же релиза: их адрес подставит make_manifest."""
    if platform not in fslib.PLATFORMS or name not in ('ffmpeg', 'deno'):
        raise SystemExit(f'unknown component {name} for {platform}')
    if not re.fullmatch(r'[A-Za-z0-9_+-][A-Za-z0-9._+-]{0,63}', version):
        raise SystemExit(f'version {version!r} is not a safe directory name')
    if not reports or re.search(r'\s', reports):
        raise SystemExit(f'reports {reports!r} must be one word')
    facts = fslib.zip_facts(zip_path)
    names = facts['names']
    files = programs(name, platform, names)
    missing = set(files.values()) - set(names)
    if missing:
        raise SystemExit(f'{zip_path}: no {", ".join(sorted(missing))} inside')
    # DLL рядом с ffmpeg.exe он загрузит сам: подменить её — то же, что подменить его
    beside = os.path.dirname(files.get('ffmpeg', ''))
    hashed = set(files.values()) | {n for n in names if n.lower().endswith('.dll') and os.path.dirname(n) == beside}
    entry = {
        'name': name, 'version': version, 'reports': reports, 'platform': platform, 'min_app': min_app,
        'min_os': min_os(zip_path, names) if platform.startswith('macos') else None,
        'archive': {'urls': list(urls), 'size': facts['size'], 'sha256': facts['sha256'],
                    'file': os.path.basename(zip_path) if rehost else None},
        'unpacked_size': facts['unpacked_size'], 'files': files,
        'file_sha256': fslib.zip_member_sha256(zip_path, sorted(hashed)),
        'license': license, 'source': source, 'source_file': source_file, 'macos_team_id': macos_team_id,
    }
    entry['archive'] = {k: v for k, v in entry['archive'].items() if v is not None}
    return {k: v for k, v in entry.items() if v is not None}
