#!/usr/bin/env python3
"""Локальный издатель: настоящие сборки под отладочным ключом — проверить приложение без GitHub.

  local/publish.py [--ffmpeg 9.1] [--deno 2.9.8] [--rebuild]

Рецепт и проверки те же, что у CI, платформа — macOS arm64. Выпусков три:
  1  ffmpeg fs1 и deno     первая установка
  2  ffmpeg fs2            обновление: тот же исходник, другая метка
  3  снова ffmpeg fs1      откат издателем: прежний состав, номер выше
Готовые сборки переиспользуются, пока не изменился рецепт. Каталоги — .build (сборка) и .local
(«релизы»); FS_BUILD_ROOT и FS_LOCAL_ROOT меняют их. Ключ — FS_DEV_KEY, пароль — в файле
FS_DEV_PASSWORD_FILE: он одноразовый, верят ему только отладочные сборки приложения.
Сервер запускает local/start.sh.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, 'ci'))
import fslib  # noqa: E402
import lgpl_bundle  # noqa: E402
import make_manifest  # noqa: E402
import pin_deno  # noqa: E402
import policy  # noqa: E402

ORIGIN = 'http://127.0.0.1:8765/'
PLATFORM = 'macos-aarch64'
BUILD = os.environ.get('FS_BUILD_ROOT') or os.path.join(REPO, '.build')
ROOT = os.environ.get('FS_LOCAL_ROOT') or os.path.join(REPO, '.local')
KEYS = os.path.join(os.path.dirname(REPO), 'research-ffmpeg', 'delivery', 'proto', 'keys')
KEY = os.environ.get('FS_DEV_KEY') or os.path.join(KEYS, 'dev.minisign.key')
PASSWORD_FILE = os.environ.get('FS_DEV_PASSWORD_FILE') or os.path.join(KEYS, 'DEV-PASSWORD.txt')


def run(*cmd, **env):
    print('$', *cmd, flush=True)
    subprocess.run(cmd, check=True, env=dict(os.environ, **env))


def tool(name):
    target = os.environ.get('CARGO_TARGET_DIR') or os.path.join(REPO, 'tools', 'target')
    return os.path.join(target, 'release', name)


def ffmpeg(version, label, rebuild):
    """Запись сборки; собирает, если такой нет или она собрана другими скриптами."""
    archive = os.path.join(BUILD, 'dist', f'ffmpeg-{version}-{label}-{PLATFORM}.zip')
    ready = not rebuild and os.path.isfile(archive) and os.path.isfile(archive + '.entry.json') and \
        lgpl_bundle.buildinfo(archive)['build_scripts'].get('file') == fslib.recipe_name(REPO) + '.tar.gz'
    if not ready:
        run(os.path.join(REPO, 'scripts', 'build-macos.sh'), 'arm64', FS_BUILD_ROOT=BUILD, FS_BUILD_LABEL=label,
            FFMPEG_VERSION=version, FFMPEG_SHA256='', PYTHON=sys.executable)
    return fslib.load_json(archive + '.entry.json')


def deno(version, out):
    path = os.path.join(out, 'entry.json')
    if not os.path.isfile(path) or fslib.load_json(path)['version'] != version:
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out)
        # Второй адрес — здесь же: проверить переход на запасной
        fslib.dump_json(pin_deno.pin(version, PLATFORM, policy.load(), out, mirror=True), path)
    return fslib.load_json(path)


def release(serial, published, manifest, dist=()):
    """Каталог выпуска, подпись и те же проверки, что в CI."""
    prefix, out = f'{ORIGIN}tools-{serial}/', os.path.join(ROOT, 'www', f'tools-{serial}')
    draft = os.path.join(ROOT, 'work', f'manifest-{serial}.json')
    fslib.write_text(draft, make_manifest.render(manifest))
    lgpl_bundle.bundle(draft, prefix, dist, out)
    path = os.path.join(out, 'tools-manifest.json')
    run(tool('fs-sign'), KEY, path, FS_MINISIGN_PASSWORD=fslib.read_text(PASSWORD_FILE).strip())
    run(tool('fs-verify'), '--trust', os.path.join(HERE, 'dev-trust.json'), '--manifest', path,
        '--oldest-macos', policy.load()['oldest_macos'], '--release-prefix', prefix, '--assets-dir', out,
        *(['--published', published] if published else []))
    return path


def main():
    pins = policy.load()
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--ffmpeg', default=policy.newest_known_ffmpeg(pins))
    ap.add_argument('--deno', default='2.9.8')
    ap.add_argument('--rebuild', action='store_true')
    a = ap.parse_args()
    for path in (KEY, PASSWORD_FILE):
        if not os.path.isfile(path):
            raise SystemExit(f'{path} is missing: set FS_DEV_KEY and FS_DEV_PASSWORD_FILE')

    run('cargo', 'build', '--release', '--locked', '--manifest-path', os.path.join(REPO, 'tools', 'Cargo.toml'))
    fs1, fs2 = (ffmpeg(a.ffmpeg, label, a.rebuild) for label in ('fs1', 'fs2'))
    mirror = os.path.join(ROOT, 'deno')
    pinned = deno(a.deno, mirror)
    shutil.rmtree(os.path.join(ROOT, 'www'), ignore_errors=True)
    os.makedirs(os.path.join(ROOT, 'work'), exist_ok=True)

    dist, now = [os.path.join(BUILD, 'dist'), os.path.join(BUILD, 'src'), mirror], int(time.time())
    cur, published = {'serial': 0, 'components': []}, None
    first = make_manifest.build(cur, [fs1, pinned], 1, f'{ORIGIN}tools-1/', pins, now)
    published = release(1, published, first, dist)
    second = make_manifest.build(first, [fs2], 2, f'{ORIGIN}tools-2/', pins, now)
    published = release(2, published, second, dist)
    release(3, published, dict(first, serial=3))
    run(os.path.join(HERE, 'use.sh'), '1', FS_LOCAL_ROOT=ROOT)
    print('\nready: local/start.sh serves it, local/use.sh 1|2|3 picks the published release')


if __name__ == '__main__':
    main()
