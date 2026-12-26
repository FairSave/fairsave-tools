#!/bin/bash
# ffmpeg и ffprobe только под LGPL; библиотеки FFmpeg и кодеков — внутри, снаружи — лишь /usr/lib и
# системные фреймворки. Родные кодеки, VideoToolbox и AudioToolbox, https через SecureTransport,
# libvpx, dav1d, SVT-AV1, libopus. Без --enable-small: 2 МБ экономии стоят 20 % скорости декодера.
# Строка configure вшивается в бинарник, поэтому в ней нет абсолютных путей (common.sh).
# Использование: scripts/30-build-ffmpeg.sh <arm64|x86_64>
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
clean_env "$0" "$@"

ARCH="${1:?arch}"
MIN="$FS_MACOS_MIN"
TAG="$ARCH-$FS_BUILD_LABEL"
B="$BUILD/ffmpeg-$TAG"
P="$OUT/ffmpeg-$TAG"
FFSRC="$BUILD/src-ffmpeg-$FFMPEG_VERSION"
STAGE="$OUT/deps-$ARCH"
[ -d "$STAGE$DEPS_PREFIX/lib/pkgconfig" ] || { echo "run 20-build-deps.sh $ARCH first" >&2; exit 1; }

if [ ! -x "$FFSRC/configure" ]; then
  rm -rf "$FFSRC.tmp"; mkdir -p "$FFSRC.tmp"
  tar xf "$SRC/ffmpeg-$FFMPEG_VERSION.tar.xz" -C "$FFSRC.tmp"
  mv "$FFSRC.tmp/ffmpeg-$FFMPEG_VERSION" "$FFSRC"; rmdir "$FFSRC.tmp"
fi

export MACOSX_DEPLOYMENT_TARGET="$MIN"
# Только наш стейджинг, никогда Homebrew; -I/-L получают префикс стейджинга.
export PKG_CONFIG_LIBDIR="$STAGE$DEPS_PREFIX/lib/pkgconfig"
export PKG_CONFIG_SYSROOT_DIR="$STAGE"
unset PKG_CONFIG_PATH

args=(
  --prefix="$FFMPEG_PREFIX"
  --extra-version="$FS_BUILD_LABEL"
  --target-os=darwin
  --cc="clang -arch $ARCH"
  --extra-cflags="-mmacosx-version-min=$MIN"
  --extra-ldflags="-mmacosx-version-min=$MIN"
  # Умолчания, но выписаны явно: строка configure — часть записи о лицензии
  --disable-gpl --disable-version3 --disable-nonfree
  # Ничего «нашедшегося само»: SDL2, xz и libxcb из Homebrew стали бы зависимостями
  --disable-autodetect
  --enable-pthreads
  --enable-videotoolbox --enable-audiotoolbox
  --enable-securetransport
  --enable-zlib --enable-bzlib --enable-iconv
  # С --disable-autodetect configure ищет iconv только в libc, а на macOS он отдельно
  --extra-libs=-liconv
  --enable-static --disable-shared
  --disable-ffplay --disable-doc --disable-debug
  --pkg-config=pkgconf --pkg-config-flags=--static
  --enable-libvpx --enable-libdav1d --enable-libsvtav1 --enable-libopus
)
case "$ARCH" in
  arm64) args+=(--arch=aarch64) ;;
  # Кросс-режим и на родном раннере: строка configure, а с ней и байты, одна на обоих
  x86_64) args+=(--arch=x86_64 --enable-cross-compile --x86asmexe=nasm) ;;
esac

rm -rf "$B" "$P"; mkdir -p "$B"
cd "$B"
t0=$(date +%s)
if ! "$FFSRC/configure" "${args[@]}" > "$LOGS/ffmpeg-$TAG-configure.log" 2>&1; then
  tail -30 "$B/ffbuild/config.log" >&2; exit 1
fi
t1=$(date +%s)
make -j"$JOBS" > "$LOGS/ffmpeg-$TAG-make.log" 2>&1 || { tail -40 "$LOGS/ffmpeg-$TAG-make.log" >&2; exit 1; }
t2=$(date +%s)
make install DESTDIR="$B/stage" > "$LOGS/ffmpeg-$TAG-install.log" 2>&1
mkdir -p "$P"; mv "$B/stage$FFMPEG_PREFIX/bin" "$P/bin"   # в поставку идут только программы
# Из config.h, а не из запущенного бинарника: кросс-сборку здесь может быть нечем запустить
sed -n 's/^#define FFMPEG_CONFIGURATION "\(.*\)"$/\1/p' "$B/config.h" > "$P/configure.txt"
t3=$(date +%s)
echo "== ffmpeg $TAG: configure $((t1-t0)) s, make $((t2-t1)) s, install $((t3-t2)) s"

for b in ffmpeg ffprobe; do
  f="$P/bin/$b"
  # Снаружи — только система
  bad="$(otool -L "$f" | tail -n +2 | awk '{print $1}' | grep -v -E '^/(System/Library/Frameworks|usr/lib)/' || true)"
  if [ -n "$bad" ]; then echo "FAIL: $b links non-system libraries: $bad" >&2; exit 1; fi
  # Лицензия, которую называет каждая библиотека FFmpeg
  lic="$(strings -a "$f" | grep -E '^lib[a-z]+ license: ' | sed 's/^lib[a-z]* license: //' | sort -u)"
  if [ "$lic" != "LGPL version 2.1 or later" ]; then
    echo "FAIL: $b licence is '$lic'" >&2; exit 1
  fi
  # Без MACOSX_DEPLOYMENT_TARGET здесь стояла бы версия системы сборщика
  minos="$(vtool -show-build "$f" 2>/dev/null | awk '/minos/{print $2; exit}')"
  if [ "$minos" != "$MIN" ]; then echo "FAIL: $b minos '$minos', want $MIN" >&2; exit 1; fi
done
no_builder_traces "$P/bin/ffmpeg" "$P/bin/ffprobe"
if grep -q -F -e "$FS_BUILD_ROOT" -e "$HOME/" "$P/configure.txt"; then
  echo "FAIL: configure line contains a builder path: $(cat "$P/configure.txt")" >&2; exit 1
fi
for b in ffmpeg ffprobe; do
  f="$P/bin/$b"
  echo "-- $b: $(stat -f %z "$f") bytes  $(lipo -archs "$f")  minos $(vtool -show-build "$f" | awk '/minos/{print $2; exit}')  sha256 $(sha256_of "$f")"
done
echo "configure: $(cat "$P/configure.txt")"
