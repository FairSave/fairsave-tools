#!/bin/bash
# Статические библиотеки кодеков с разрешительными лицензиями (конфигурация «smartcut»):
#   libvpx 1.17.0  BSD-3-Clause + патентный грант WebM    VP9-энкодер (перекодирование головы)
#   dav1d 1.5.4    BSD-2-Clause                           AV1-декодер (у M1/M2/Intel нет аппаратного AV1)
#   SVT-AV1 4.2.0  BSD-3-Clause-Clear + AOM Patent License AV1-энкодер
#   opus 1.6.1     BSD-3-Clause                           Opus-энкодер (голова webm-аудио)
# Ни одна не GPL — итоговый ffmpeg остаётся «LGPL version 2.1 or later».
# Замерено на M3: arm64 80 с (vpx 21, dav1d 5, svt 30, opus 24), x86_64 131 с.
#
# Нейтральные пути (см. common.sh): всё ставится с prefix $DEPS_PREFIX в стейджинг
# $OUT/deps-<arch> через DESTDIR. libvpx вшивает свою командную строку configure
# в бинарник (vpx_codec_build_config) — поэтому в ней нет ни одного пути сборщика;
# SVT-AV1 вшивает __FILE__ (59 строк в исследовательской сборке) — их обрезает
# -ffile-prefix-map.
# Использование: scripts/20-build-deps.sh <arm64|x86_64>
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
clean_env "$0" "$@"
ARCH="${1:?arch}"
MIN="$FS_MACOS_MIN"
STAGE="$OUT/deps-$ARCH"; BD="$BUILD/deps-$ARCH"
D="$STAGE$DEPS_PREFIX"       # где файлы реально лежат
export MACOSX_DEPLOYMENT_TARGET="$MIN"
MAP="-ffile-prefix-map=$BD=/fairsave-build/deps"
CF="-arch $ARCH -mmacosx-version-min=$MIN -O2 $MAP"

# Повторная сборка не нужна, если версии и сам скрипт не менялись (локально
# зависимости общие для fs1/fs2/fs3; в CI корень всегда чистый).
STAMP="$STAGE/.stamp"
want_stamp="$(printf '%s\n' "$ARCH $MIN $VPX_V $DAV1D_V $SVT_V $OPUS_V" "$(sha256_of "$0")")"
if [ -f "$STAMP" ] && [ "$(cat "$STAMP")" = "$want_stamp" ]; then
  echo "deps-$ARCH: up to date ($STAMP)"
  exit 0
fi

rm -rf "$STAGE" "$BD"; mkdir -p "$STAGE" "$BD"
cd "$BD"
for t in "libvpx-$VPX_V.tar.gz" "dav1d-$DAV1D_V.tar.xz" "SVT-AV1-v$SVT_V.tar.gz" "opus-$OPUS_V.tar.gz"; do
  tar xf "$SRC/$t"
done
timed() { local n="$1"; shift; local t0; t0=$(date +%s); "$@" > "$LOGS/deps-$ARCH-$n.log" 2>&1 \
  || { tail -30 "$LOGS/deps-$ARCH-$n.log" >&2; exit 1; }; echo "$n: $(( $(date +%s) - t0 )) s"; }

# ---- libvpx: только VP9-энкодер (родной декодер FFmpeg быстрее), high bit depth для HDR
vpx() {
  cd "$BD/libvpx-$VPX_V"
  local target asm=()
  case "$ARCH" in arm64) target=arm64-darwin20-gcc ;; x86_64) target=x86_64-darwin20-gcc ;; esac
  [ "$ARCH" = x86_64 ] && asm=(--as=nasm)
  CC="clang" CXX="clang++" ./configure --target="$target" --prefix="$DEPS_PREFIX" ${asm[@]+"${asm[@]}"} \
    --extra-cflags="-mmacosx-version-min=$MIN" --extra-cxxflags="-mmacosx-version-min=$MIN" \
    --enable-static --disable-shared --enable-pic \
    --disable-examples --disable-tools --disable-docs --disable-unit-tests \
    --disable-vp8 --disable-vp9-decoder --enable-vp9-highbitdepth --enable-runtime-cpu-detect
  make -j"$JOBS"; make install DESTDIR="$STAGE"
}
# ---- dav1d: meson, статически; meson передаёт компилятору относительные пути
dav1d() {
  cd "$BD/dav1d-$DAV1D_V"
  local cross=()
  if [ "$ARCH" = x86_64 ] && [ "$(uname -m)" != x86_64 ]; then
    cat > cross-x86_64.txt <<EOF
[binaries]
c = ['clang', '-arch', 'x86_64']
ar = 'ar'
strip = 'strip'
nasm = '$TOOLS/bin/nasm'
[built-in options]
c_args = ['-mmacosx-version-min=$MIN', '$MAP']
c_link_args = ['-mmacosx-version-min=$MIN']
[host_machine]
system = 'darwin'
cpu_family = 'x86_64'
cpu = 'x86_64'
endian = 'little'
EOF
    cross=(--cross-file cross-x86_64.txt)
  else
    export CFLAGS="$CF" LDFLAGS="-arch $ARCH -mmacosx-version-min=$MIN"
  fi
  meson setup build ${cross[@]+"${cross[@]}"} --prefix="$DEPS_PREFIX" --libdir=lib --buildtype=release \
    --default-library=static -Denable_tools=false -Denable_tests=false -Denable_examples=false -Denable_docs=false
  DESTDIR="$STAGE" ninja -C build install
  unset CFLAGS LDFLAGS
}
# ---- SVT-AV1: только библиотека энкодера
svt() {
  cd "$BD/SVT-AV1-v$SVT_V"
  local x=()
  [ "$ARCH" = x86_64 ] && x=(-DCMAKE_ASM_NASM_COMPILER="$TOOLS/bin/nasm")
  [ "$ARCH" = x86_64 ] && [ "$(uname -m)" != x86_64 ] && x+=(-DCMAKE_SYSTEM_NAME=Darwin -DCMAKE_SYSTEM_PROCESSOR=x86_64)
  cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$DEPS_PREFIX" -DCMAKE_INSTALL_LIBDIR=lib \
    -DCMAKE_OSX_ARCHITECTURES="$ARCH" -DCMAKE_OSX_DEPLOYMENT_TARGET="$MIN" ${x[@]+"${x[@]}"} \
    -DCMAKE_C_FLAGS="$MAP" -DCMAKE_CXX_FLAGS="$MAP" \
    -DBUILD_SHARED_LIBS=OFF -DBUILD_APPS=OFF -DBUILD_TESTING=OFF -DSVT_AV1_LTO=OFF
  DESTDIR="$STAGE" ninja -C build install
}
# ---- opus: autotools, без DNN-дополнений
opus() {
  cd "$BD/opus-$OPUS_V"
  local host; case "$ARCH" in arm64) host=aarch64-apple-darwin ;; x86_64) host=x86_64-apple-darwin ;; esac
  CC=clang ./configure --host="$host" --prefix="$DEPS_PREFIX" --enable-static --disable-shared \
    --disable-doc --disable-extra-programs CFLAGS="$CF" LDFLAGS="-arch $ARCH -mmacosx-version-min=$MIN"
  make -j"$JOBS"; make install DESTDIR="$STAGE"
}

t0=$(date +%s)
timed libvpx vpx
timed dav1d dav1d
timed svt-av1 svt
timed opus opus
echo "deps-$ARCH total: $(( $(date +%s) - t0 )) s"

# Тексты лицензий — из тех же архивов, из которых собрано (BSD требует их распространять).
L="$STAGE/licenses"; mkdir -p "$L"
cp "$BD/libvpx-$VPX_V/LICENSE" "$L/libvpx-LICENSE"
cp "$BD/libvpx-$VPX_V/PATENTS" "$L/libvpx-PATENTS"
cp "$BD/dav1d-$DAV1D_V/COPYING" "$L/dav1d-COPYING"
cp "$BD/SVT-AV1-v$SVT_V/LICENSE.md" "$L/SVT-AV1-LICENSE.md"
cp "$BD/SVT-AV1-v$SVT_V/PATENTS.md" "$L/SVT-AV1-PATENTS.md"
cp "$BD/opus-$OPUS_V/COPYING" "$L/opus-COPYING"
ls -l "$D/lib"/*.a
for a in "$D/lib"/*.a; do echo "$(basename "$a"): $(lipo -archs "$a" 2>/dev/null || echo '?')"; done
PKG_CONFIG_SYSROOT_DIR="$STAGE" PKG_CONFIG_LIBDIR="$D/lib/pkgconfig" \
  "$TOOLS/bin/pkgconf" --static --modversion vpx dav1d SvtAv1Enc opus
printf '%s' "$want_stamp" > "$STAMP"
