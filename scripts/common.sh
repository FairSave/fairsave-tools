#!/bin/bash
# Переменные этого файла читают скрипты, которые его подключают (source).
# shellcheck disable=SC2034
# Общие настройки LGPL-сборки ffmpeg и ffprobe для macOS; сами скрипты подключают его через source.
#
# В бинарниках нет ни одного пути сборщика: они сделали бы сборку невоспроизводимой и выдали бы его
# машину. Зависимости ставятся с нейтральным prefix через DESTDIR, pkg-config видит их через
# PKG_CONFIG_SYSROOT_DIR, __FILE__ обрезает -ffile-prefix-map.
#
# Каждый шаг перезапускает себя в чистом окружении (clean_env): без Homebrew в PATH и чужих CFLAGS —
# иначе в бинарник молча попадёт библиотека, которой там не место.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FS_BUILD_ROOT="${FS_BUILD_ROOT:-$REPO/.build}"
SRC="$FS_BUILD_ROOT/src"      # скачанные и проверенные архивы исходников
BUILD="$FS_BUILD_ROOT/build"  # каталоги сборки (out-of-tree)
OUT="$FS_BUILD_ROOT/out"      # установленные результаты (по архитектуре и метке)
TOOLS="$FS_BUILD_ROOT/tools"  # инструменты сборки: nasm, pkgconf, venv (никогда не системно)
LOGS="$FS_BUILD_ROOT/logs"
DIST="$FS_BUILD_ROOT/dist"    # то, что уходит в релиз
mkdir -p "$SRC" "$BUILD" "$OUT" "$TOOLS/bin" "$LOGS" "$DIST"

# Политика — в ci/pins.json. План CI называет версию FFmpeg сам; без него — самая новая версия
# линии с известной суммой. Подпись GPG проверяется всегда, сумма — второй замок.
policy() { "${PYTHON:-python3}" "$REPO/ci/policy.py" "$@"; }
FFMPEG_VERSION="${FFMPEG_VERSION:-$(policy ffmpeg-version)}"
FFMPEG_SHA256="${FFMPEG_SHA256:-$(policy ffmpeg-sha256 "$FFMPEG_VERSION")}"
# Самая старая macOS, на которой бинарники обязаны запуститься: без явного значения это версия
# системы сборщика
FS_MACOS_MIN="$(policy macos-min)"
# «FFmpeg release signing key» с ffmpeg.org/download.html. Ключ лежит в репозитории: скачанный с
# того же сервера, что и архив, он замкнул бы доверие само на себя.
FFMPEG_KEY_FPR=FCF986EA15E6E293A5644F10B4322F04D67658D8
FFMPEG_KEY_FILE="$REPO/scripts/keys/ffmpeg-release-signing-key.asc"

# Библиотеки кодеков (все BSD-подобные, LGPL-сборку не меняют), прибиты по SHA-256.
VPX_V=1.17.0;    VPX_SHA=1020f184046187baa2985dbde38e0691f49c44088bca7a1842b0236c6081dc0a
DAV1D_V=1.5.4;   DAV1D_SHA=686616b7c69eb88d44459391ab25cac13b6647a3b288835c5784e71c1514a5c5
SVT_V=4.2.0;     SVT_SHA=c7b13c4a84bd3751aa35fcc72be13e6875467e7c2216879251a486e5b1e4e740
OPUS_V=1.6.1;    OPUS_SHA=6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1
# Инструменты сборки из исходников (в $TOOLS, не системно).
NASM_V=3.02;     NASM_SHA=87336eba53b4acfe917424ab5d500d2b0054d9f5148d35c2273ccf2cfb712f0d
PKGCONF_V=3.0.10; PKGCONF_SHA=9371b2f6372da574d4c6dc96fe9b1463037bcf6afcb6671c1555afde7b17e2de

# Куда «ставятся» зависимости внутри стейджинга. Путь нейтральный и одинаковый
# на любой машине — он попадает в .pc-файлы и строку configure у libvpx.
DEPS_PREFIX=/opt/fairsave-deps
# Нейтральный prefix самого FFmpeg (попадает в -buildconf), ставим через DESTDIR.
FFMPEG_PREFIX=/opt/fairsave-ffmpeg

# Время сборки — у всех одно: SVT-AV1 вшивает __DATE__ и __TIME__, ar пишет время в .a, а те же входы
# должны давать те же байты
export SOURCE_DATE_EPOCH=1577836800 ZERO_AR_DATE=1

JOBS="$(sysctl -n hw.ncpu)"

# Метка сборки, fs<serial>: её печатает `ffmpeg -version`, и видно, какая сборка работает
FS_BUILD_LABEL="${FS_BUILD_LABEL:-fs0}"
case "$FS_BUILD_LABEL" in
  fs[0-9]*) ;;
  *) echo "FS_BUILD_LABEL must look like fs<number>, got '$FS_BUILD_LABEL'" >&2; exit 64 ;;
esac

# package.py — отдельный процесс
export FS_BUILD_ROOT FS_BUILD_LABEL FFMPEG_VERSION FFMPEG_KEY_FPR VPX_V DAV1D_V SVT_V OPUS_V

# arm64 → aarch64: так платформу называет приложение (std::env::consts::ARCH).
manifest_arch() {
  case "$1" in
    arm64) echo aarch64 ;;
    x86_64) echo x86_64 ;;
    *) echo "unknown arch $1" >&2; return 1 ;;
  esac
}

# Перезапуск вызывающего скрипта в чистом окружении (один раз): остаются только эти переменные.
clean_env() {
  if [ -z "${FS_CLEAN_ENV:-}" ]; then
    local keep=() v
    for v in FS_BUILD_ROOT FS_BUILD_LABEL FFMPEG_VERSION FFMPEG_SHA256 GPG PYTHON DEVELOPER_DIR; do
      if [ -n "${!v:-}" ]; then keep+=("$v=${!v}"); fi
    done
    exec env -i FS_CLEAN_ENV=1 HOME="$HOME" TERM=dumb LANG=C LC_ALL=C \
      PATH="$TOOLS/bin:$TOOLS/venv/bin:/usr/bin:/bin:/usr/sbin:/sbin" \
      ${keep[@]+"${keep[@]}"} /bin/bash "$@"
  fi
}

# gpg вызывающего (до clean_env: в чистом PATH нет Homebrew). На раннерах macOS он есть.
find_gpg() {
  local g
  for g in "$(command -v gpg 2>/dev/null || true)" /opt/homebrew/bin/gpg /usr/local/bin/gpg; do
    if [ -n "$g" ] && [ -x "$g" ]; then echo "$g"; return 0; fi
  done
  return 1
}

sha256_of() { shasum -a 256 "$1" | cut -d' ' -f1; }

sha256_check() { # файл ожидаемая_сумма
  local got
  got="$(sha256_of "$1")"
  if [ "$got" != "$2" ]; then
    echo "SHA-256 mismatch for $1: got $got, want $2" >&2
    return 1
  fi
}

# fetch URL ФАЙЛ SHA256 — качаем один раз, проверяем всегда.
fetch() {
  local url="$1" file="$2" sum="$3"
  if [ ! -f "$SRC/$file" ]; then
    curl -fsSL --retry 3 -o "$SRC/$file.part" "$url"
    mv "$SRC/$file.part" "$SRC/$file"
  fi
  sha256_check "$SRC/$file" "$sum"
}

# Ни путей сборщика, ни дня сборки (с SOURCE_DATE_EPOCH в __DATE__ — 2020 год)
no_builder_traces() { # бинарник...
  local f hits
  for f in "$@"; do
    hits="$(strings -a "$f" | grep -F -e "$FS_BUILD_ROOT" -e "$HOME/" -e /Users/runner/ -e /private/var/folders/ \
      -e "$(date '+%b %e %Y')" || true)"
    if [ -n "$hits" ]; then
      echo "FAIL: $f contains traces of the builder:" >&2
      head -5 <<<"$hits" >&2
      return 1
    fi
  done
}
