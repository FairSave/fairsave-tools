#!/usr/bin/env python3
"""Значения политики ci/pins.json для shell-скриптов сборки.

  policy.py ffmpeg-version          самая новая версия линии с известной суммой
  policy.py ffmpeg-sha256 <версия>  её сумма или пусто
  policy.py macos-min               минимальная macOS бинарников
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import btbn  # noqa: E402
import fslib  # noqa: E402

PINS = os.path.join(HERE, 'pins.json')


def load(path=PINS):
    return fslib.load_json(path)


def in_line(version, line):
    return version == line or version.startswith(line + '.')


def is_known_bad(c, pins):
    """Запись манифеста — версия из known_bad."""
    if c['name'] == 'deno':
        return c['version'] in pins['deno']['known_bad']
    if c['platform'] in pins['windows']['btbn_arch']:
        return btbn.tag_from_url(c['archive']['urls'][0]) in pins['windows']['known_bad'].get(c['platform'], [])
    return c['version'].split('-')[0] in pins['ffmpeg']['known_bad']


def without_known_bad(components, pins, new=()):
    """Опубликованные записи без плохих. Плохая остаётся, только если другой у платформы нет — ни опубликованной,
    ни новой: первый запуск приложения ждёт оба инструмента."""
    good = {(c['name'], c['platform']) for c in [*new, *components] if not is_known_bad(c, pins)}
    return [c for c in components if not is_known_bad(c, pins) or (c['name'], c['platform']) not in good]


def newest_known_ffmpeg(pins):
    f = pins['ffmpeg']
    known = [v for v in f['known_sha256'] if in_line(v, f['line'])]
    if not known:
        raise SystemExit(f'ci/pins.json: no known_sha256 for FFmpeg {f["line"]}; set FFMPEG_VERSION')
    return max(known, key=fslib.vtuple)


def main():
    pins = load()
    what, *args = sys.argv[1:] or ['']
    if what == 'ffmpeg-version':
        print(newest_known_ffmpeg(pins))
    elif what == 'ffmpeg-sha256' and len(args) == 1:
        print(pins['ffmpeg']['known_sha256'].get(args[0], ''))
    elif what == 'macos-min':
        print(pins['ffmpeg']['macos_min'])
    else:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main()
