#!/usr/bin/env python3
"""Прибить официальный deno одной платформы к манифесту — на раннере ЭТОЙ платформы.

Использование:
  pin_deno.py --version 2.9.7 --platform macos-aarch64 --out DIR [--cache DIR] [--min-app 0.1.0]
Пишет в DIR: <asset>.zip и deno-<platform>.entry.json (заготовка записи манифеста).
Первый URL записи — upstream (github.com/denoland/deno, релизы неизменяемые), сумма — наша.
pins.json deno.mirror = true добавляет вторым адресом нашу копию в релизе tools-<serial>
(MIT это разрешает, текст лицензии — в SOURCES.md релиза и в окне «О программе»).

Что проверяется (research js-runtime, всё вживую):
  * sha256 архива считаем САМИ; upstream .sha256sum — только сверка транспорта.
    На macOS это формат sha256sum, на Windows — вывод PowerShell Format-List
    («\\r\\nAlgorithm : SHA256\\r\\nHash : E020F3E2…», заглавные): приложение upstream-
    файлы сумм не читает никогда, читает их только этот скрипт;
  * `deno --version` печатает «deno <версия>»;
  * ТОЧНЫЙ набор флагов, которым yt-dlp 2026.08.19 зовёт deno (run --ext=js
    --no-code-cache --no-prompt --no-remote --no-lock --node-modules-dir=none
    --no-config --no-npm --cached-only -): yt-dlp прибивает флаги, и мажорная версия
    deno, выкинувшая хоть один, сломала бы каждое решение n-челленджа;
  * подпись: macOS — Developer ID «Deno Land Inc.» команды 2H4KBF436B (codesign -R);
    Windows — Authenticode с RDN O=Deno Land Inc. (Get-AuthenticodeSignature). Подпись —
    ДО первого запуска (ревью r2): иначе подменённый бинарник успевал исполниться на
    раннере и, например, положить powershell.exe в текущий каталог, который голое имя
    «powershell» у CreateProcess находит раньше System32;
  * macOS: minos из бинарника (vtool) -> min_os записи (deno 2.9.7 = 12.0).
"""
import argparse
import json
import os
import platform as host_platform
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import entry as manifest_entry  # noqa: E402
import fslib  # noqa: E402

ASSETS = {
    'macos-aarch64': 'deno-aarch64-apple-darwin.zip',
    'macos-x86_64': 'deno-x86_64-apple-darwin.zip',
    'windows-x86_64': 'deno-x86_64-pc-windows-msvc.zip',
    'windows-aarch64': 'deno-aarch64-pc-windows-msvc.zip',
}
YTDLP_DENO_FLAGS = ['run', '--ext=js', '--no-code-cache', '--no-prompt', '--no-remote', '--no-lock',
                    '--node-modules-dir=none', '--no-config', '--no-npm', '--cached-only', '-']


def parse_upstream_sha256(text, asset):
    """Сумма из upstream-файла: формат sha256sum ИЛИ PowerShell Format-List (Windows-релизы deno)."""
    m = re.search(r'^\s*Hash\s*:\s*([0-9A-Fa-f]{64})\s*$', text, re.M)
    if m:
        return m.group(1).lower()
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and re.fullmatch(r'[0-9A-Fa-f]{64}', parts[0]) and parts[-1].lstrip('*') == asset:
            return parts[0].lower()
        if len(parts) == 1 and re.fullmatch(r'[0-9A-Fa-f]{64}', parts[0]):
            return parts[0].lower()
    raise ValueError(f'no sha256 for {asset} in upstream checksum file: {text[:200]!r}')


def host_platform_name():
    os_name = {'Darwin': 'macos', 'Windows': 'windows', 'Linux': 'linux'}.get(host_platform.system(), '?')
    arch = host_platform.machine().lower()
    arch = {'arm64': 'aarch64', 'amd64': 'x86_64', 'x64': 'x86_64'}.get(arch, arch)
    return f'{os_name}-{arch}'


def smoke(deno, version, work):
    env = dict(os.environ, DENO_DIR=os.path.join(work, 'deno-dir'), DENO_NO_UPDATE_CHECK='1', NO_COLOR='1')
    # Свой каталог, а не корень checkout: даже проверенному бинарнику там делать нечего
    out = subprocess.run([deno, '--version'], capture_output=True, text=True, timeout=120, env=env, cwd=work)
    first = out.stdout.splitlines()[0] if out.stdout else ''
    if out.returncode != 0 or not first.startswith(f'deno {version}'):
        raise SystemExit(f'deno --version: rc {out.returncode} {first!r} {out.stderr.strip()[-200:]}')
    js = 'console.log(JSON.stringify({ok: 1 + 1}))\n'
    run = subprocess.run([deno] + YTDLP_DENO_FLAGS, input=js, capture_output=True, text=True, timeout=120, env=env, cwd=work)
    if run.returncode != 0 or run.stdout.strip() != '{"ok":2}':
        raise SystemExit(f'deno with the yt-dlp flag set: rc {run.returncode} out {run.stdout!r} err {run.stderr.strip()[-300:]}')
    return first


def powershell_exe():
    """Абсолютный путь: голое «powershell» CreateProcess ищет и в текущем каталоге — раньше System32."""
    root = os.environ.get('SystemRoot') or os.environ.get('windir') or 'C:\\Windows'
    return os.path.join(root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')


def subject_has_org(subject, org):
    """O=<org> — отдельным RDN, а не подстрокой: «O=Deno Land Inc. Evil» и «XO=…» — не он."""
    return any(part.strip() == f'O={org}' for part in subject.split(','))


def check_signature(deno, plat, pins, cwd=None):
    if plat.startswith('macos'):
        team = pins['deno']['macos_team_id']
        req = f'=anchor apple generic and certificate leaf[subject.OU] = "{team}"'
        r = subprocess.run(['/usr/bin/codesign', '--verify', '--strict', '-R', req, deno], capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f'codesign: deno is not signed by Developer ID team {team}: {r.stderr.strip()}')
        return f'Developer ID team {team}'
    signer = pins['deno']['windows_signer']
    ps = (f"$s = Get-AuthenticodeSignature -LiteralPath '{deno}'; "
          "Write-Output ($s.Status.ToString() + '|' + $s.SignerCertificate.Subject)")
    r = subprocess.run([powershell_exe(), '-NoProfile', '-NonInteractive', '-Command', ps],
                       capture_output=True, text=True, cwd=cwd)
    status, _, subject = r.stdout.strip().partition('|')
    if status != 'Valid' or not subject_has_org(subject, signer):
        raise SystemExit(f'Authenticode: status {status!r}, subject {subject!r} (want Valid and O={signer})')
    return f'Authenticode {subject}'


def verify_then_smoke(binpath, ver, plat, pins, work):
    """Подпись издателя — до первого запуска; запуск — только подписанного (как managed.rs)."""
    sigdir = tempfile.mkdtemp(prefix='sig-', dir=work)  # пустой cwd для powershell
    signed = check_signature(binpath, plat, pins, cwd=sigdir)
    reported = smoke(binpath, ver, work)
    return signed, reported


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--version', required=True)
    ap.add_argument('--platform', required=True, choices=sorted(ASSETS))
    ap.add_argument('--out', required=True)
    ap.add_argument('--cache')
    ap.add_argument('--min-app')
    ap.add_argument('--pins', default=os.path.join(HERE, 'pins.json'))
    a = ap.parse_args()
    pins = fslib.load_json(a.pins)
    ver = a.version.lstrip('v')
    major = pins['deno']['major']
    if fslib.vtuple(ver)[0] != major or not fslib.version_le(pins['deno']['min'], ver):
        raise SystemExit(f'deno {ver}: outside the pinned policy (major {major}, min {pins["deno"]["min"]})')
    if host_platform_name() != a.platform:
        raise SystemExit(f'run this on a {a.platform} runner (host is {host_platform_name()}): '
                         'the smoke test and the signature check need the real OS')
    asset = ASSETS[a.platform]
    base = f'https://github.com/denoland/deno/releases/download/v{ver}/'
    os.makedirs(a.out, exist_ok=True)
    dest = os.path.join(a.out, asset)
    cached = os.path.join(a.cache, f'v{ver}', asset) if a.cache else None
    if cached and os.path.isfile(cached):
        shutil.copyfile(cached, dest)
    else:
        fslib.download(base + asset, dest)
        if cached:
            os.makedirs(os.path.dirname(cached), exist_ok=True)
            shutil.copyfile(dest, cached)
    upstream = parse_upstream_sha256(fslib.http_get(base + asset + '.sha256sum').decode('utf-8', 'replace'), asset)
    facts = fslib.zip_facts(dest)
    if facts['sha256'] != upstream:
        raise SystemExit(f'{asset}: sha256 {facts["sha256"]} != upstream {upstream}')
    exe = 'deno.exe' if a.platform.startswith('windows') else 'deno'
    if exe not in facts['names']:
        raise SystemExit(f'{asset}: no {exe} inside ({facts["names"]})')
    work = tempfile.mkdtemp(prefix='fs-deno-', dir=a.out)
    try:
        with zipfile.ZipFile(dest) as z:
            z.extract(exe, work)
        binpath = os.path.join(work, exe)
        os.chmod(binpath, 0o755)
        signed, reported = verify_then_smoke(binpath, ver, a.platform, pins, work)
        minos = fslib.macho_minos(binpath) if a.platform.startswith('macos') else None
        file_sha = fslib.sha256_file(binpath)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    entry = manifest_entry.make_entry(
        dest, 'deno', ver, ver, a.platform, a.min_app or pins['min_app'], 'MIT', files={'deno': exe},
        upstream_urls=[base + asset], rehost=bool(pins['deno'].get('mirror')),
        source=f'https://github.com/denoland/deno/tree/v{ver}',
        macos_team_id=pins['deno']['macos_team_id'] if a.platform.startswith('macos') else None, min_os=minos)
    if entry['file_sha256'] != {exe: file_sha}:
        raise SystemExit(f'{asset}: {exe} changed between the smoke test and the entry')
    entry['canary'] = {'ok': True, 'checks': ['deno --version', 'yt-dlp flag set', signed]}
    if not entry['archive'].get('file'):
        os.remove(dest)  # без зеркала архив в релиз не идёт: в артефакте только запись
    out_entry = os.path.join(a.out, f'deno-{a.platform}.entry.json')
    fslib.dump_json(entry, out_entry)
    print(json.dumps({'entry': out_entry, 'reported': reported, 'signature': signed, 'min_os': minos,
                      'size': facts['size'], 'sha256': facts['sha256']}))


if __name__ == '__main__':
    main()
