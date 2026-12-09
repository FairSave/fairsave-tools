#!/usr/bin/env python3
"""Локальный издатель для отладки и E2E: настоящие артефакты, подпись DEV-ключом.

Что делает (по шагам; повторный запуск переиспользует готовое):
  1. настоящая сборка ffmpeg arm64 тем же рецептом, что CI (scripts/build-macos.sh), версии
     из политики ci/pins.json (самая новая её линии с известной суммой; --ffmpeg — другая):
     метки fs1 и fs2 — один исходник, одна конфигурация, разные --extra-version,
     поэтому fs2 честно «новее» для приложения и даёт настоящее обновление;
     канарейка (scripts/40-smoke.sh) прогоняется на каждой;
  2. настоящий deno (официальный релиз, по умолчанию 2.9.7) для macos-aarch64:
     ci/pin_deno.py — наша сумма, smoke с флагами yt-dlp, Developer ID 2H4KBF436B;
  3. три подписанных манифеста, каждый в своём «релизе» www/tools-<serial>/, как на GitHub:
       serial 1  ffmpeg <версия>-fs1 + deno          первая установка
       serial 2  ffmpeg <версия>-fs2 (+ deno из 1)    обновление в фоне
       serial 3  снова <версия>-fs1 (URL релиза 1)    серверный откат: желаемое состояние, serial растёт
     deno идёт с upstream (github.com/denoland, его разрешает и dev-конфигурация приложения),
     вторым адресом — копия здесь же (проверка перехода на запасной URL);
  4. каждый манифест проверяется fs-verify тем же кодом, что приложение, ключом и
     списком URL из local/dev-trust.json (= tools_config::dev приложения);
  5. «опубликован» serial 1 (local/use.sh 1). Сервер НЕ запускается: local/start.sh.

Использование:
  local/publish.py [--ffmpeg 9.1] [--deno 2.9.7] [--rebuild] [--root DIR] [--build-root DIR]
Окружение: FS_DEV_KEY / FS_DEV_PASSWORD_FILE — DEV-ключ (по умолчанию ключ исследования
research-ffmpeg/delivery/proto/keys/dev.minisign.key рядом с этим репозиторием; его
открытая часть вкомпилирована в debug-сборки приложения). CARGO_TARGET_DIR — куда
собирать tools/ (по умолчанию tools/target).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, 'ci'))
import fslib  # noqa: E402

ORIGIN = 'http://127.0.0.1:8765/'
DEV_PUB = 'RWQwHo4Zr4yDDsNmyDV5eZaBEiLyUcugcD3E7OjdD4ou30tvvab+CvnR'


def sh(cmd, env=None, cwd=None):
    print('$ ' + ' '.join(cmd), flush=True)
    subprocess.run(cmd, check=True, env=env, cwd=cwd)


def out(cmd, env=None):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env)
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        raise SystemExit(f'failed: {" ".join(cmd)}')
    return r.stdout


def tools_bin(name):
    target = os.environ.get('CARGO_TARGET_DIR') or os.path.join(REPO, 'tools', 'target')
    return os.path.join(target, 'release', name)


def policy_ffmpeg(pins):
    """Самая новая версия линии политики с известной суммой — её же по умолчанию берёт
    scripts/common.sh (до 09.12 здесь было прибито «9.0.2» и расходилось бы с CI)."""
    f = pins['ffmpeg']
    vs = [v for v in f.get('known_sha256', {}) if v == f['line'] or v.startswith(f['line'] + '.')]
    if not vs:
        raise SystemExit(f'ci/pins.json: no known_sha256 for the ffmpeg line {f["line"]}; pass --ffmpeg')
    return max(vs, key=fslib.vtuple)


def build_ffmpeg(label, version, sha256, build_root, rebuild):
    dist = os.path.join(build_root, 'dist')
    entry = os.path.join(dist, f'ffmpeg-{version}-{label}-macos-aarch64.zip.entry.json')
    if not rebuild and os.path.isfile(entry) and (fslib.load_json(entry).get('canary') or {}).get('ok'):
        print(f'== {label}: already built and canaried ({entry})')
        return entry
    env = dict(os.environ, FS_BUILD_ROOT=build_root, FS_BUILD_LABEL=label, PYTHON=sys.executable,
               FFMPEG_VERSION=version, FFMPEG_SHA256=sha256)
    t0 = time.time()
    sh([os.path.join(REPO, 'scripts', 'build-macos.sh'), 'arm64'], env=env)
    print(f'== {label}: built in {time.time() - t0:.0f} s')
    e = fslib.load_json(entry)
    if not (e.get('canary') or {}).get('ok'):
        raise SystemExit(f'{label}: canary did not pass')
    return entry


def pin_deno(version, root, pins_path):
    out_dir = os.path.join(root, 'work', 'deno')
    entry = os.path.join(out_dir, 'deno-macos-aarch64.entry.json')
    if os.path.isfile(entry) and fslib.load_json(entry)['version'] == version:
        print(f'== deno {version}: already pinned ({entry})')
        return out_dir
    cache = os.path.join(root, 'cache')
    seed = os.path.join(os.path.dirname(REPO), 'research-ffmpeg', 'delivery', 'live', 'deno-aarch64-apple-darwin.zip')
    cached = os.path.join(cache, f'v{version}', 'deno-aarch64-apple-darwin.zip')
    if version == '2.9.7' and os.path.isfile(seed) and not os.path.isfile(cached):
        os.makedirs(os.path.dirname(cached), exist_ok=True)
        shutil.copyfile(seed, cached)  # та же копия, что качало исследование; сверяется с upstream .sha256sum
    shutil.rmtree(out_dir, ignore_errors=True)
    sh([sys.executable, os.path.join(REPO, 'ci', 'pin_deno.py'), '--version', version, '--platform', 'macos-aarch64',
        '--out', out_dir, '--cache', cache, '--pins', pins_path])
    return out_dir


def sign_and_verify(release_dir, serial, published, key, password):
    mf = os.path.join(release_dir, 'tools-manifest.json')
    env = dict(os.environ, FS_MINISIGN_PASSWORD=password)
    sh([tools_bin('fs-sign'), key, mf], env=env)
    cmd = [tools_bin('fs-verify'), '--trust', os.path.join(HERE, 'dev-trust.json'), '--manifest', mf,
           '--max-macos-min-os', '12.0', '--release-prefix', f'{ORIGIN}tools-{serial}/', '--assets-dir', release_dir]
    cmd += ['--published-manifest', published] if published else ['--published-serial', '0']
    text = out(cmd)
    print(text, end='')
    with open(os.path.join(release_dir, 'fs-verify.txt'), 'w', encoding='utf-8') as f:
        f.write(text)
    return text


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--ffmpeg', help='FFmpeg release to build (default: the newest of the ci/pins.json line)')
    ap.add_argument('--deno', default='2.9.7')
    ap.add_argument('--rebuild', action='store_true', help='rebuild fs1/fs2 even if present')
    ap.add_argument('--root', default=os.environ.get('FS_LOCAL_ROOT') or os.path.join(REPO, '.local'))
    ap.add_argument('--build-root', default=os.environ.get('FS_BUILD_ROOT') or os.path.join(REPO, '.build'))
    a = ap.parse_args(argv)
    work_dir = os.path.dirname(REPO)
    key = os.environ.get('FS_DEV_KEY') or os.path.join(work_dir, 'research-ffmpeg', 'delivery', 'proto', 'keys', 'dev.minisign.key')
    pwf = os.environ.get('FS_DEV_PASSWORD_FILE') or os.path.join(os.path.dirname(key), 'DEV-PASSWORD.txt')
    if not os.path.isfile(key) or not os.path.isfile(pwf):
        raise SystemExit(f'DEV key not found ({key}, {pwf}): set FS_DEV_KEY and FS_DEV_PASSWORD_FILE')
    password = fslib.read_text(pwf).strip()
    pub = fslib.read_text(key[:-len('.key')] + '.pub').splitlines()[1].strip() if key.endswith('.key') else DEV_PUB
    if pub != DEV_PUB:
        raise SystemExit(f'{key} is not the DEV key the app pins in debug builds ({DEV_PUB})')

    os.makedirs(a.root, exist_ok=True)
    www = os.path.join(a.root, 'www')
    work = os.path.join(a.root, 'work')
    os.makedirs(work, exist_ok=True)
    sh(['cargo', 'build', '--release', '--locked', '--manifest-path', os.path.join(REPO, 'tools', 'Cargo.toml')])

    # Политика выпуска CI, кроме одного: deno зеркалируется здесь же (второй URL).
    pins = fslib.load_json(os.path.join(REPO, 'ci', 'pins.json'))
    pins['deno']['mirror'] = True
    pins_path = os.path.join(work, 'pins-local.json')
    fslib.dump_json(pins, pins_path)

    ffver = a.ffmpeg or policy_ffmpeg(pins)
    ffsha = pins['ffmpeg'].get('known_sha256', {}).get(ffver, '')
    e1 = build_ffmpeg('fs1', ffver, ffsha, a.build_root, a.rebuild)
    e2 = build_ffmpeg('fs2', ffver, ffsha, a.build_root, a.rebuild)
    deno_dir = pin_deno(a.deno, a.root, pins_path)
    dists = [os.path.join(a.build_root, 'dist'), os.path.join(a.build_root, 'src'), deno_dir]

    shutil.rmtree(www, ignore_errors=True)
    os.makedirs(www)
    published = None
    report = []
    for serial, entries in ((1, [e1, os.path.join(deno_dir, 'deno-macos-aarch64.entry.json')]), (2, [e2])):
        edir = os.path.join(work, f'entries-{serial}')
        shutil.rmtree(edir, ignore_errors=True)
        os.makedirs(edir)
        for e in entries:
            shutil.copyfile(e, os.path.join(edir, os.path.basename(e).replace('.zip.entry.json', '.entry.json')))
        rel = os.path.join(www, f'tools-{serial}')
        staging = os.path.join(work, f'staging-{serial}')
        os.makedirs(staging, exist_ok=True)
        cur = published or os.path.join(work, 'empty.json')
        if not published:
            fslib.dump_json({'serial': 0, 'components': []}, cur)
        sh([sys.executable, os.path.join(REPO, 'ci', 'make_manifest.py'), '--current', cur, '--entries', edir,
            '--serial', str(serial), '--url-prefix', f'{ORIGIN}tools-{serial}/', '--pins', pins_path,
            '--out', os.path.join(staging, 'tools-manifest.json')])
        sh([sys.executable, os.path.join(REPO, 'ci', 'lgpl_bundle.py'), '--manifest', os.path.join(staging, 'tools-manifest.json'),
            *sum((['--dist', d] for d in dists), []), '--out', rel])
        report.append((serial, sign_and_verify(rel, serial, published, key, password)))
        published = os.path.join(rel, 'tools-manifest.json')

    # serial 3: серверный откат — состав релиза 1 (его неизменяемые URL), новый serial и срок.
    m1 = fslib.load_json(os.path.join(www, 'tools-1', 'tools-manifest.json'))
    now = int(time.time())
    m3 = dict(m1, serial=3, issued=now, expires=now + pins['valid_days'] * 86400)
    rel3 = os.path.join(www, 'tools-3')
    os.makedirs(rel3)
    with open(os.path.join(rel3, 'tools-manifest.json'), 'w', encoding='utf-8', newline='\n') as f:
        f.write(json.dumps(m3, indent=1) + '\n')
    with open(os.path.join(rel3, 'NOTES.md'), 'w', encoding='utf-8') as f:
        f.write('Server-side rollback: the components of tools-1 (their URLs stay in tools-1), serial 3.\n')
    report.append((3, sign_and_verify(rel3, 3, published, key, password)))

    sh([os.path.join(HERE, 'use.sh'), '1'], env=dict(os.environ, FS_LOCAL_ROOT=a.root))
    print('\n== local publisher ready (server NOT started):')
    print(f'   local/start.sh        -> http://127.0.0.1:8765/ (root {www})')
    print('   local/use.sh 1|2|3    -> which serial is "published"')
    print('   app (debug): FAIRSAVE_TOOLS_MANIFEST=http://127.0.0.1:8765/tools-manifest.json')
    for serial, text in report:
        print(f'   serial {serial}: {text.splitlines()[0]}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
