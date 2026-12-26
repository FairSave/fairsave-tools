"""Архив инструмента так, как его ставит приложение: те же правила распаковки и те же суммы."""
import os
import zipfile

import fslib


def unpack(zip_path, into, limit):
    """Распаковать в процессе: ссылки, опасные пути и больше limit байт — отказ."""
    fslib.zip_facts(zip_path)
    total = 0
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            out = os.path.join(into, *info.filename.rstrip('/').split('/'))
            if info.is_dir():
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, 'wb') as dst:
                while chunk := src.read(1 << 20):
                    total += len(chunk)
                    if total > limit:
                        raise SystemExit(f'{zip_path}: unpacks to more than {limit} bytes')
                    dst.write(chunk)
            mode = info.external_attr >> 16
            if os.name != 'nt' and mode:
                os.chmod(out, mode & 0o755)


def install(zip_path, entry, into):
    """Установка по записи манифеста: {имя: путь}. Любое расхождение — отказ."""
    a = entry['archive']
    if (os.path.getsize(zip_path), fslib.sha256_file(zip_path)) != (a['size'], a['sha256']):
        raise SystemExit(f'{zip_path} is not the archive of the entry')
    unpack(zip_path, into, entry['unpacked_size'] + entry['unpacked_size'] // 10)

    def path(rel):
        return os.path.join(into, *rel.split('/'))
    for rel, want in entry['file_sha256'].items():
        if fslib.sha256_file(path(rel)) != want:
            raise SystemExit(f'{zip_path}: {rel} differs from the entry')
    return {name: path(rel) for name, rel in entry['files'].items()}
