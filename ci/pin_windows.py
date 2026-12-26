#!/usr/bin/env python3
"""Прибить сборку FFmpeg от BtbN: первый из кандидатов, который проходит канарейку.

  pin_windows.py --platform windows-x86_64 --candidates "<тег> <тег>…" --out DIR

Работает на раннере этой же платформы: сборки ломаются и такими, что не запускаются вовсе.
Пишет DIR/ffmpeg-<platform>.entry.json и отчёты канареек. Не подошёл никто — отказ.
"""
import argparse
import os
import sys
import tempfile

import btbn
import canary
import fslib
import policy
from entry import make_entry


def fetch(tag, platform, pins, into):
    """Архив из релиза BtbN и его запись; работает ли он, ещё не известно."""
    w = pins['windows']
    sums = fslib.http_get(btbn.asset_url(w['repo'], tag, 'checksums.sha256')).decode('utf-8', 'replace')
    asset = btbn.find_asset(sums, w['line'], w['btbn_arch'][platform], w['variant'])
    url = btbn.asset_url(w['repo'], tag, asset['asset'])
    zip_path = fslib.download(url, os.path.join(into, asset['asset']))
    entry = make_entry(
        zip_path, name='ffmpeg', version=btbn.version_for(asset, tag), reports=btbn.reports_for(asset, tag),
        platform=platform, min_app=pins['min_app'], license='LGPL-3.0-or-later', urls=[url],
        source=btbn.source_for(asset))
    if entry['archive']['sha256'] != asset['sha256']:
        raise SystemExit(f'{asset["asset"]}: sha256 {entry["archive"]["sha256"]}, BtbN says {asset["sha256"]}')
    return zip_path, entry


def pin(tag, platform, pins, out):
    # Не в out: он целиком уходит артефактом, и файлам из чужого архива там не место
    with tempfile.TemporaryDirectory(prefix='fs-btbn-', ignore_cleanup_errors=True) as tmp:
        zip_path, entry = fetch(tag, platform, pins, tmp)
        canary.smoke(zip_path, entry, pins, out)
    return entry


def main(argv=None):
    pins = policy.load()
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--platform', required=True, choices=pins['windows']['btbn_arch'])
    ap.add_argument('--candidates', required=True)
    ap.add_argument('--out', required=True)
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    for tag in a.candidates.split():
        try:
            entry = pin(tag, a.platform, pins, a.out)
        # Любой отказ — отказ кандидата, а не прогона: зависание, опасный архив, пропавший файл
        except (Exception, SystemExit) as why:
            fslib.gh_warning(f'{a.platform}: BtbN {tag} rejected: {why}')
            continue
        fslib.dump_json(entry, os.path.join(a.out, f'ffmpeg-{a.platform}.entry.json'))
        fslib.gh_summary(f'- **{a.platform}**: BtbN `{tag}` → `{entry["version"]}`')
        return 0
    raise SystemExit(f'{a.platform}: no candidate passed the canary')


if __name__ == '__main__':
    sys.exit(main())
