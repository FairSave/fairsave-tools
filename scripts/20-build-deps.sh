#!/bin/bash
# Статические библиотеки кодеков, все с разрешительными лицензиями: libvpx (VP9-энкодер), dav1d
# (AV1-декодер: у M1, M2 и Intel аппаратного нет), SVT-AV1 (AV1-энкодер) и opus. Сборка ffmpeg с ними
# остаётся «LGPL version 2.1 or later».
#
# Всё ставится с prefix $DEPS_PREFIX в $OUT/deps-<arch> через DESTDIR: libvpx вшивает строку
# configure в бинарник, SVT-AV1 — __FILE__, и путей сборщика там быть не должно (common.sh).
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

# Скрипты те же — собирать заново нечего
STAMP="$STAGE/.stamp"
want_stamp="$ARCH $MIN $(cat "$0" "$REPO/scripts/common.sh" | shasum -a 256 | cut -d' ' -f1)"
if [ -f "$STAMP" ] && [ "$(cat "$STAMP")" = "$want_stamp" ]; then
  echo "deps-$ARCH: up to date ($STAMP)"
  exit 0
fi

rm -rf "$STAGE" "$BD"; mkdir -p "$STAGE" "$BD"
cd "$BD"
for t in "libvpx-$VPX_V.tar.gz" "dav1d-$DAV1D_V.tar.xz" "SVT-AV1-v$SVT_V.tar.gz" "opus-$OPUS_V.tar.gz"; do
  tar xf "$SRC/$t"
done
# Подоболочка со своим set -e вне условия: слева от || или в if он не действует, и упавшая
# посреди функции сборка сошла бы за успех
timed() {
  local name="$1" rc t0
  t0=$(date +%s)
  set +e
  ( set -e; "$2" ) > "$LOGS/deps-$ARCH-$name.log" 2>&1
  rc=$?
  set -e
  if [ "$rc" != 0 ]; then
    tail -30 "$LOGS/deps-$ARCH-$name.log" >&2
    echo "FAIL: $name for $ARCH" >&2
    exit 1
  fi
  echo "$name: $(( $(date +%s) - t0 )) s"
}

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
    export CFLAGS="$CF" LDFLAGS="-arch $ARCH -mmacosx-version-min=$MIN"  # до конца подоболочки timed
  fi
  meson setup build ${cross[@]+"${cross[@]}"} --prefix="$DEPS_PREFIX" --libdir=lib --buildtype=release \
    --default-library=static -Denable_tools=false -Denable_tests=false -Denable_examples=false -Denable_docs=false
  DESTDIR="$STAGE" ninja -C build install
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
