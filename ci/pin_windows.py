#!/usr/bin/env python3
"""Прибить BtbN month-end (lgpl-shared, ветка pins.windows.line) для одной платформы
Windows — на раннере ЭТОЙ платформы (windows-2025 для x64, windows-11-arm для ARM64).

Использование:
  pin_windows.py --platform windows-x86_64 --candidates "autobuild-2026-09-30-13-08 autobuild-2026-08-31-13-27" \\
                 --out DIR [--pins ci/pins.json] [--cache DIR] [--min-app V] [--required]
Только для локальной проверки разбора на машине без Windows (никогда в CI):
  ... --zip TAG=PATH --checksums TAG=PATH --no-canary

Для каждого кандидата по порядку (новые первыми):
  1. checksums.sha256 релиза -> имя ассета ветки и его sha256 (сверка транспорта);
  2. загрузка zip (вживую: x64 77 232 683 Б, ARM64 53 752 899 Б), sha256 сверяется;
  3. распаковка теми же правилами, что у приложения (ci/verify_archive.py: без
     симлинков, только безопасные пути, потолок размера);
  4. канарейка ci/canary.py с профилем платформы: версия, ворота лицензии (-L и
     строка configure), обязательные кодеки, короткие кодирования, smart-cut VP9 (x64);
     h264_mf — только отчёт (на Wine его проверить было нельзя);
  5. запись манифеста (ci/entry.py): URL — upstream BtbN (не перевыкладываем: это
     LGPLv3-сборка со всеми её библиотеками, распространитель — BtbN), sha256 архива,
     ffmpeg.exe, ffprobe.exe и КАЖДОЙ DLL рядом с ними.
Первый прошедший — результат. Не прошёл никто: предупреждение и код 0 (в манифесте
останется прежняя запись этой платформы), а с --required (прежней нет) — код 1.
Зачем перебор: сентябрьская month-end 2026 для ARM64 падает при старте (exit 5,
upstream #675) и хранится до ~2028; слепое «бери последнюю» сломало бы всех на
Windows ARM64.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import btbn  # noqa: E402
import entry as manifest_entry  # noqa: E402
import fslib  # noqa: E402
import verify_archive  # noqa: E402


def kv_list(items):
    out = {}
    for it in items or []:
        k, _, v = it.partition('=')
        if not v:
            raise SystemExit(f'expected TAG=PATH, got {it!r}')
        out[k] = v
    return out


def version_token(ffmpeg_exe):
    """Первое слово после «ffmpeg version » — ровно то, что сравнивает smoke-тест приложения."""
    p = subprocess.run([ffmpeg_exe, '-hide_banner', '-version'], capture_output=True, text=True, timeout=60,
                       stdin=subprocess.DEVNULL, errors='replace')
    first = p.stdout.splitlines()[0] if p.stdout else ''
    if p.returncode != 0 or not first.startswith('ffmpeg version '):
        raise RuntimeError(f'ffmpeg -version: rc {p.returncode} {first!r} {p.stderr.strip()[-200:]}')
    return first[len('ffmpeg version '):].split()[0]


def try_candidate(a, pins, tag, local_zips, local_sums):
    w = pins['windows']
    arch = w['btbn_arch'][a.platform]
    if tag in local_sums:
        sums = fslib.read_text(local_sums[tag])
    else:
        sums = fslib.http_get(btbn.asset_url(w['repo'], tag, 'checksums.sha256')).decode('utf-8', 'replace')
    info = btbn.find_asset(sums, w['line'], arch, w['variant'])
    url = btbn.asset_url(w['repo'], tag, info['asset'])
    os.makedirs(a.out, exist_ok=True)
    dest = os.path.join(a.out, info['asset'])
    cached = os.path.join(a.cache, tag, info['asset']) if a.cache else None
    if tag in local_zips:
        shutil.copyfile(local_zips[tag], dest)
    elif cached and os.path.isfile(cached):
        shutil.copyfile(cached, dest)
    else:
        fslib.download(url, dest)
        if cached:
            os.makedirs(os.path.dirname(cached), exist_ok=True)
            shutil.copyfile(dest, cached)
    got = fslib.sha256_file(dest)
    if got != info['sha256']:
        raise RuntimeError(f'{info["asset"]}: sha256 {got} != checksums.sha256 {info["sha256"]}')

    version = btbn.version_for(info['ffver'], tag)
    expected = btbn.expected_reports(info, tag)
    facts = fslib.zip_facts(dest)
    files = manifest_entry.default_files('ffmpeg', a.platform, facts['names'])
    work = os.path.join(a.out, f'unpacked-{tag}')
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    verify_archive.unpack(dest, work, facts['unpacked_size'] + facts['unpacked_size'] // 10 + 4096)
    exe = {k: os.path.join(work, *p.split('/')) for k, p in files.items()}
    report_name = f'canary-{version}-{a.platform}.json'
    canary = {'ok': False, 'skipped': True, 'report': None}
    reports = expected
    if a.no_canary:
        print(f'::warning::{tag}: canary SKIPPED (--no-canary, local parse check only)', file=sys.stderr)
    else:
        reports = version_token(exe['ffmpeg'])
        if reports != expected:
            # Ассет говорит одно, бинарник — другое: такая запись не пройдёт smoke-тест приложения.
            raise RuntimeError(f'{info["asset"]}: binary reports {reports!r}, the asset name implies {expected!r}')
        profile = a.platform
        rc = subprocess.run([sys.executable, os.path.join(HERE, 'canary.py'), '--ffmpeg', exe['ffmpeg'],
                             '--ffprobe', exe['ffprobe'], '--reports', reports, '--profile', profile,
                             '--pins', a.pins, '--work', os.path.join(work, '.canary'),
                             '--json', os.path.join(a.out, report_name)],
                            stdout=subprocess.DEVNULL, timeout=1800).returncode
        rep = fslib.load_json(os.path.join(a.out, report_name))
        if rc != 0 or not rep.get('ok'):
            raise RuntimeError(f'canary failed: {rep.get("hard_failures")}')
        canary = {'ok': True, 'report': report_name, 'soft_failures': rep.get('soft_failures', [])}
    e = manifest_entry.make_entry(
        dest, 'ffmpeg', version, reports, a.platform, a.min_app or pins['min_app'], 'LGPL-3.0-or-later',
        files=files, upstream_urls=[url], rehost=False, source=btbn.source_for(info))
    # Распакованные байты = те, что в записи: проверяем тем же кодом, что приложение (D7).
    for rel, want in e['file_sha256'].items():
        have = fslib.sha256_file(os.path.join(work, *rel.split('/')))
        if have != want:
            raise RuntimeError(f'{rel}: unpacked sha256 {have} != {want}')
    e['canary'] = canary
    e['upstream'] = {'repo': w['repo'], 'tag': tag, 'asset': info['asset'], 'describe': info['describe']}
    shutil.rmtree(work, ignore_errors=True)
    os.remove(dest)  # не перевыкладываем: в артефакт уходят только запись и отчёт канарейки
    return e


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--platform', required=True, choices=('windows-x86_64', 'windows-aarch64'))
    ap.add_argument('--candidates', required=True, help='space-separated autobuild tags, newest first')
    ap.add_argument('--out', required=True)
    ap.add_argument('--pins', default=os.path.join(HERE, 'pins.json'))
    ap.add_argument('--cache')
    ap.add_argument('--min-app')
    ap.add_argument('--required', action='store_true', help='fail if no candidate passes (no previous entry)')
    ap.add_argument('--zip', action='append', help='TAG=PATH: local copy of the asset (tests)')
    ap.add_argument('--checksums', action='append', help='TAG=PATH: local checksums.sha256 (tests)')
    ap.add_argument('--no-canary', action='store_true', help='parse-only check on a non-Windows machine')
    a = ap.parse_args(argv)
    if a.no_canary and os.environ.get('GITHUB_ACTIONS'):
        raise SystemExit('--no-canary is for local parse checks only: CI must run the binaries before signing')
    if not a.no_canary and os.name != 'nt':
        raise SystemExit(f'run this on a {a.platform} runner: the canary executes ffmpeg.exe')
    pins = fslib.load_json(a.pins)
    local_zips, local_sums = kv_list(a.zip), kv_list(a.checksums)
    failures = []
    for tag in a.candidates.split():
        try:
            e = try_candidate(a, pins, tag, local_zips, local_sums)
        # Любой отказ кандидата — отказ кандидата, а не всего прогона (ревью r2): зависший
        # ffmpeg.exe даёт subprocess.TimeoutExpired, проверки архива (fslib.zip_facts,
        # verify_archive.unpack) — SystemExit. Раньше они роняли job: следующий кандидат
        # не пробовался, необязательная платформа давала код 1, и make-manifest (а с ним
        # deno, macOS и продление срока) пропускался для всех. KeyboardInterrupt — не ловим.
        except (Exception, SystemExit) as err:
            failures.append(f'{tag}: {type(err).__name__}: {err}')
            fslib.gh_warning(f'{a.platform}: BtbN {tag} rejected: {err}')
            continue
        path = os.path.join(a.out, f'ffmpeg-{a.platform}.entry.json')
        fslib.dump_json(e, path)
        fslib.gh_summary(f'- **{a.platform}**: BtbN `{tag}` → `{e["version"]}` (reports `{e["reports"]}`), '
                         f'{e["archive"]["size"]:,} B, canary {"ok" if e["canary"]["ok"] else "SKIPPED"}')
        print(json.dumps({'entry': path, 'tag': tag, 'version': e['version'], 'reports': e['reports'],
                          'size': e['archive']['size'], 'sha256': e['archive']['sha256'], 'rejected': failures}))
        return 0
    msg = f'{a.platform}: no BtbN candidate passed ({"; ".join(failures) or "no candidates"})'
    if a.required:
        raise SystemExit(msg)
    fslib.gh_warning(msg + ' - the published entry stays')
    return 0


if __name__ == '__main__':
    sys.exit(main())
