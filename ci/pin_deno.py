#!/usr/bin/env python3
"""Прибить официальный deno: наша сумма, подпись издателя, запуск с флагами yt-dlp.

  pin_deno.py --version 2.9.8 --platform macos-aarch64 --out DIR [--mirror]

Работает на раннере этой же платформы. Пишет DIR/deno-<platform>.entry.json; с --mirror (локальный
издатель) — ещё и сам архив: он станет вторым адресом записи.
"""
import argparse
import os
import platform as host
import re
import subprocess
import sys
import tempfile

import archive
import canary
import fslib
import policy
from entry import make_entry

ASSETS = {
    'macos-aarch64': 'deno-aarch64-apple-darwin.zip',
    'macos-x86_64': 'deno-x86_64-apple-darwin.zip',
    'windows-x86_64': 'deno-x86_64-pc-windows-msvc.zip',
    'windows-aarch64': 'deno-aarch64-pc-windows-msvc.zip',
}
# Ровно с ними yt-dlp зовёт deno: исчезнет хоть один — встанет каждое решение задач YouTube
YTDLP_FLAGS = ['run', '--ext=js', '--no-code-cache', '--no-prompt', '--no-remote', '--no-lock',
               '--node-modules-dir=none', '--no-config', '--no-npm', '--cached-only', '-']


def host_platform():
    system = {'Darwin': 'macos', 'Windows': 'windows'}.get(host.system(), host.system().lower())
    arch = host.machine().lower()
    return f'{system}-{ {"arm64": "aarch64", "amd64": "x86_64"}.get(arch, arch) }'


def upstream_sha256(text, asset):
    """Сумма издателя: «<сумма>  <файл>» у macOS, вывод PowerShell «Hash : <СУММА>» у Windows."""
    m = (re.search(rf'^([0-9a-fA-F]{{64}})\s+\*?{re.escape(asset)}\s*$', text, re.M)
         or re.search(r'^\s*Hash\s*:\s*([0-9a-fA-F]{64})\s*$', text, re.M))
    if not m:
        raise SystemExit(f'no sha256 of {asset} in {text[:200]!r}')
    return m.group(1).lower()


def powershell():
    """Полный путь: голое имя CreateProcess ищет сначала в текущем каталоге."""
    return os.path.join(os.environ.get('SystemRoot', 'C:\\Windows'),
                        'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe')


def check_signature(deno, platform, pins, cwd):
    """Подпись издателя — та же, что проверит приложение."""
    if platform.startswith('macos'):
        team = pins['deno']['macos_team_id']
        rule = f'=anchor apple generic and certificate leaf[subject.OU] = "{team}"'
        r = subprocess.run(['/usr/bin/codesign', '--verify', '--strict', '-R', rule, deno], capture_output=True, text=True)
        if r.returncode != 0:
            raise SystemExit(f'deno is not signed by Developer ID team {team}: {r.stderr.strip()}')
        return
    script = (f"$s = Get-AuthenticodeSignature -LiteralPath '{deno}'; "
              "Write-Output ($s.Status.ToString() + '|' + $s.SignerCertificate.Subject)")
    r = subprocess.run([powershell(), '-NoProfile', '-NonInteractive', '-Command', script],
                       capture_output=True, text=True, cwd=cwd)
    status, _, subject = r.stdout.strip().partition('|')
    signer = f'O={pins["deno"]["windows_signer"]}'
    if status != 'Valid' or signer not in [part.strip() for part in subject.split(',')]:
        raise SystemExit(f'deno is not signed by {signer}: {status!r}, {subject!r}')


def smoke(deno, version, cwd):
    env = dict(os.environ, DENO_DIR=os.path.join(cwd, 'deno-dir'), DENO_NO_UPDATE_CHECK='1', NO_COLOR='1')

    def run(args, stdin=''):
        return subprocess.run([deno, *args], input=stdin, capture_output=True, text=True, timeout=120, env=env, cwd=cwd)
    r = run(['--version'])
    if r.returncode != 0 or not canary.reports_version(canary.first_line(r.stdout), 'deno ', version):
        raise SystemExit(f'deno --version: {r.returncode} {r.stdout[:80]!r} {r.stderr.strip()[-200:]}')
    r = run(YTDLP_FLAGS, 'console.log(JSON.stringify({ok: 1 + 1}))\n')
    if r.returncode != 0 or r.stdout.strip() != '{"ok":2}':
        raise SystemExit(f'deno with the flags of yt-dlp: {r.returncode} {r.stdout!r} {r.stderr.strip()[-300:]}')


def fetch(version, platform, pins, into, mirror=False):
    """Архив с сайта издателя и его запись; работает ли он, ещё не известно."""
    p = pins['deno']
    if fslib.vtuple(version)[0] != p['major'] or not fslib.version_le(p['min'], version):
        raise SystemExit(f'deno {version} is outside the policy: major {p["major"]}, at least {p["min"]}')
    asset = ASSETS[platform]
    url = f'https://github.com/denoland/deno/releases/download/v{version}/{asset}'
    zip_path = fslib.download(url, os.path.join(into, asset))
    want = upstream_sha256(fslib.http_get(url + '.sha256sum').decode('utf-8', 'replace'), asset)
    entry = make_entry(
        zip_path, name='deno', version=version, reports=version, platform=platform, min_app=pins['min_app'],
        license='MIT', urls=[url], rehost=mirror, source=f'https://github.com/denoland/deno/tree/v{version}',
        macos_team_id=p['macos_team_id'] if platform.startswith('macos') else None)
    if entry['archive']['sha256'] != want:
        raise SystemExit(f'{asset}: sha256 {entry["archive"]["sha256"]}, the publisher says {want}')
    return zip_path, entry


def pin(version, platform, pins, out, mirror=False):
    with tempfile.TemporaryDirectory(prefix='fs-deno-', ignore_cleanup_errors=True) as tmp:
        zip_path, entry = fetch(version, platform, pins, out if mirror else tmp, mirror)
        deno = archive.install(zip_path, entry, os.path.join(tmp, 'tool'))['deno']
        empty = os.path.join(tmp, 'empty')
        os.mkdir(empty)
        # Подпись — до первого запуска: подменённый бинарник не успеет ничего сделать
        check_signature(deno, platform, pins, empty)
        smoke(deno, version, empty)
    entry['canary'] = True
    return entry


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--version', required=True)
    ap.add_argument('--platform', required=True, choices=ASSETS)
    ap.add_argument('--out', required=True)
    ap.add_argument('--mirror', action='store_true')
    a = ap.parse_args()
    if host_platform() != a.platform:
        raise SystemExit(f'run this on {a.platform}: the binary is started and its signature checked by the OS')
    os.makedirs(a.out, exist_ok=True)
    entry = pin(a.version, a.platform, policy.load(), a.out, a.mirror)
    fslib.dump_json(entry, os.path.join(a.out, f'deno-{a.platform}.entry.json'))
    fslib.gh_summary(f'- **{a.platform}**: deno `{a.version}`, sha256 `{entry["archive"]["sha256"]}`')


if __name__ == '__main__':
    sys.exit(main())
