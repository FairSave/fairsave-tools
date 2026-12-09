#!/usr/bin/env python3
"""Распаковать архив так же, как приложение, и сверить его с записью манифеста.

Правила — зеркало установщика приложения (D7): распаковка внутри процесса (никогда
/usr/bin/tar: он вешает com.apple.quarantine на каждый файл), только безопасные
относительные пути, никаких симлинков, общий объём не больше подписанного
unpacked_size + 10 % (zip-бомба останавливается рано), права unix & 0o755; затем
размер и sha256 архива, sha256 каждого файла из file_sha256, наличие файлов из карты files.

Использование: verify_archive.py <archive.zip> <entry.json> <dest-dir>
Печатает JSON {dir, files: {logical: abs path}}; код 1 при любом расхождении.
"""
import json
import os
import shutil
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fslib  # noqa: E402


def unpack(zip_path, into, max_total):
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename
            rel = name.rstrip('/')
            if not fslib.safe_relative(rel):
                raise SystemExit(f'unsafe path in archive: {name!r}')
            mode = (info.external_attr >> 16) & 0xFFFF
            if mode & 0o170000 == 0o120000:
                raise SystemExit(f'symlink in archive: {name}')
            out = os.path.join(into, *rel.split('/'))
            if info.is_dir():
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, 'wb') as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_total:
                        raise SystemExit(f'unpacked size exceeds the signed {max_total} bytes')
                    dst.write(chunk)
            if os.name != 'nt' and mode:
                os.chmod(out, mode & 0o755)
    return total


def main():
    zip_path, entry_path, dest = sys.argv[1:4]
    e = fslib.load_json(entry_path)
    size = os.path.getsize(zip_path)
    if size != e['archive']['size']:
        raise SystemExit(f'size mismatch: entry {e["archive"]["size"]}, file {size}')
    got = fslib.sha256_file(zip_path)
    if got != e['archive']['sha256']:
        raise SystemExit(f'sha256 mismatch: entry {e["archive"]["sha256"]}, file {got}')
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    cap = e['unpacked_size'] + e['unpacked_size'] // 10 + 4096
    total = unpack(zip_path, dest, cap)
    for rel, want in sorted(e.get('file_sha256', {}).items()):
        p = os.path.join(dest, *rel.split('/'))
        if not os.path.isfile(p):
            raise SystemExit(f'file_sha256 lists {rel}, missing in archive')
        have = fslib.sha256_file(p)
        if have != want:
            raise SystemExit(f'{rel}: sha256 {have}, entry says {want}')
    files = {}
    for k, rel in e['files'].items():
        if not fslib.safe_relative(rel):
            raise SystemExit(f'file map escapes the install dir: {k} -> {rel}')
        p = os.path.join(dest, *rel.split('/'))
        if not os.path.isfile(p):
            raise SystemExit(f'{rel} missing in archive')
        files[k] = p
    print(json.dumps({'dir': dest, 'unpacked': total, 'files': files}))


if __name__ == '__main__':
    main()
