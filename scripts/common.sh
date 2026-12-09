#!/bin/bash
# Переменные этого файла читают скрипты, которые его подключают (source).
# shellcheck disable=SC2034
# Общие настройки LGPL-сборки ffmpeg/ffprobe для macOS. Подключается остальными
# скриптами этой папки (source), сам по себе ничего не делает.
#
# Происхождение: research-ffmpeg/macos-lgpl/scripts (проверено вживую на M3,
# FFmpeg 9.0.2: arm64 ≈ 3 мин, x86_64 кросс ≈ 4.5 мин; 9.1 с готовыми зависимостями — 105 с). Что изменено для CI:
#   * корень сборки задаётся FS_BUILD_ROOT, а не папкой репозитория;
#   * MACOSX_DEPLOYMENT_TARGET=11.0 для ОБЕИХ архитектур (спека §3). В исследовании
#     x86_64 собирался под 10.15 из-за ловушки SDK 27 (ниже 10.14.4 линкер пишет
#     @rpath/libswiftCoreMedia.dylib) — 11.0 выше этой границы, а приложение всё
#     равно требует 12.0 из-за deno;
#   * в бинарнике нет путей сборщика. В исследовательской сборке их было 61
#     (59 путей исходников SVT-AV1 через __FILE__, строки configure у libvpx и
#     FFmpeg) — они делали сборку невоспроизводимой на другой машине и выдавали
#     имя пользователя. Теперь: зависимости ставятся с нейтральным prefix
#     /opt/fairsave-deps через DESTDIR, pkg-config видит их через
#     PKG_CONFIG_SYSROOT_DIR, __FILE__ обрезается -ffile-prefix-map, а строка
#     configure у FFmpeg не содержит ни одного абсолютного пути;
#   * версия сборки (fs<serial>) вшивается через --extra-version: yt-dlp -v
#     печатает «ffmpeg 9.0.2-fs12», и по заголовку видно, какая сборка активна.
#
# Каждый шаг перезапускается в вычищенном окружении (clean_env): без Homebrew в
# PATH и без чужих CFLAGS/PKG_CONFIG_PATH, иначе в бинарник молча попадает
# dylib из Homebrew или GPL-библиотека.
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

# Версия FFmpeg приходит из плана CI (ci/plan.py → FFMPEG_VERSION). Подлинность
# проверяется ВСЕГДА подписью GPG с прибитым отпечатком; FFMPEG_SHA256 — второй,
# необязательный замок. Без плана (локальная сборка, local/publish.py) и версия, и замок —
# из политики ci/pins.json: самая новая версия её линии с известной суммой. Раньше здесь
# было своё «9.0.2», и после смены линии локальная сборка разошлась бы с CI.
pins_ffmpeg() {
  "${PYTHON:-python3}" - "$REPO/ci/pins.json" "$@" <<'PY'
import json, re, sys
f = json.load(open(sys.argv[1], encoding='utf-8'))['ffmpeg']
known = f.get('known_sha256', {})
if sys.argv[2] == 'version':
    line = f['line']
    vs = [v for v in known if v == line or v.startswith(line + '.')]
    print(max(vs, key=lambda v: [int(x) for x in re.findall(r'\d+', v)]) if vs else '')
else:
    print(known.get(sys.argv[3], ''))
PY
}
FFMPEG_VERSION="${FFMPEG_VERSION:-$(pins_ffmpeg version)}"
[ -n "$FFMPEG_VERSION" ] || { echo "ci/pins.json: no known_sha256 for the ffmpeg line; set FFMPEG_VERSION" >&2; exit 64; }
FFMPEG_SHA256="${FFMPEG_SHA256:-$(pins_ffmpeg sha256 "$FFMPEG_VERSION")}"
# package.py и 40-smoke.sh — отдельные процессы: без export они видели бы своё умолчание.
export FFMPEG_VERSION FFMPEG_SHA256
# «FFmpeg release signing key», отпечаток опубликован на ffmpeg.org/download.html.
# Сам ключ лежит в репозитории (scripts/keys), а не качается рядом с подписью:
# ключ, скачанный с того же сервера, что и архив, замкнул бы доверие само на себя.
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

JOBS="$(sysctl -n hw.ncpu)"

# Самая старая macOS, на которой бинарники обязаны стартовать. Без явного
# MACOSX_DEPLOYMENT_TARGET бинарник получает minos ХОСТА (вживую: 27.0) и не
# запускается у пользователей — fs-verify ловит это политикой --max-macos-min-os.
# CI задаёт MACOSX_DEPLOYMENT_TARGET в окружении job (спека §3) — он и становится полом.
FS_MACOS_MIN="${FS_MACOS_MIN:-${MACOSX_DEPLOYMENT_TARGET:-11.0}}"

# Метка сборки: fs<serial>. CI берёт serial будущего манифеста из плана.
FS_BUILD_LABEL="${FS_BUILD_LABEL:-fs0}"
case "$FS_BUILD_LABEL" in
  fs[0-9]*) ;;
  *) echo "FS_BUILD_LABEL must look like fs<number>, got '$FS_BUILD_LABEL'" >&2; exit 64 ;;
esac

# arm64 → aarch64: так платформу называет приложение (std::env::consts::ARCH).
manifest_arch() {
  case "$1" in
    arm64) echo aarch64 ;;
    x86_64) echo x86_64 ;;
    *) echo "unknown arch $1" >&2; return 1 ;;
  esac
}

# Перезапуск вызывающего скрипта в вычищенном окружении (один раз). Выживают
# только перечисленные ручки; CFLAGS, LIBRARY_PATH, PKG_CONFIG_PATH и PATH
# Homebrew отбрасываются.
clean_env() {
  if [ -z "${FS_CLEAN_ENV:-}" ]; then
    local keep=() v
    for v in FS_BUILD_ROOT FFMPEG_VERSION FFMPEG_SHA256 FS_MACOS_MIN FS_BUILD_LABEL \
             FS_CROSS FS_MIN_APP GPG PYTHON DEVELOPER_DIR; do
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

# Ворота «никаких путей сборщика в бинарнике»: корень сборки, домашняя папка и
# типичные корни CI. Всё это делает сборку невоспроизводимой и раскрывает
# машину сборщика.
no_builder_paths() { # бинарник...
  local f hits
  for f in "$@"; do
    hits="$(strings -a "$f" | grep -c -F -e "$FS_BUILD_ROOT" -e "$HOME/" -e "/Users/runner/" -e "/private/var/folders/" || true)"
    if [ "$hits" != 0 ]; then
      echo "FAIL: $f contains $hits builder path string(s):" >&2
      strings -a "$f" | grep -F -e "$FS_BUILD_ROOT" -e "$HOME/" -e "/Users/runner/" -e "/private/var/folders/" | head -5 >&2
      return 1
    fi
  done
}
