#!/bin/bash
# PATH намеренно меняется только в подоболочках сборки инструментов.
# shellcheck disable=SC2030,SC2031
# Инструменты, нужные только во время сборки, — в $TOOLS, никогда не системно:
#   pkgconf 3.0.10  pkg-config, который в чистом окружении видит ТОЛЬКО наш стейджинг
#   nasm 3.02       x86-ассемблер для FFmpeg/dav1d/libvpx/SVT-AV1 (только для x86_64)
#   venv            meson + ninja (dav1d), cmake (SVT-AV1) — по хэшам из build-requirements.txt
# Замерено на M3: nasm + pkgconf из исходников 23 с.
# Использование: PYTHON=/path/to/python3.10+ scripts/10-build-tools.sh <arm64|x86_64|all>
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
WANT="${1:-all}"
PYTHON="${PYTHON:-$(command -v python3)}"

# venv создаётся python'ом вызывающего (meson 1.12 хочет >= 3.10; системный
# /usr/bin/python3 из CLT — 3.9), поэтому до clean_env.
if [ ! -x "$TOOLS/venv/bin/meson" ]; then
  "$PYTHON" -m venv "$TOOLS/venv"
  "$TOOLS/venv/bin/pip" install --quiet --disable-pip-version-check \
    --require-hashes --only-binary=:all: -r "$REPO/scripts/build-requirements.txt"
fi

build_pkgconf() {
  rm -rf "$BUILD/pkgconf-$PKGCONF_V"; tar xf "$SRC/pkgconf-$PKGCONF_V.tar.xz" -C "$BUILD"
  cd "$BUILD/pkgconf-$PKGCONF_V"
  ./configure --prefix="$TOOLS" --disable-shared \
    --with-system-libdir=/usr/lib --with-system-includedir=/usr/include \
    --with-pkg-config-dir="$TOOLS/lib/pkgconfig" > "$LOGS/tools-pkgconf.log" 2>&1
  make -j"$JOBS" >> "$LOGS/tools-pkgconf.log" 2>&1
  make install >> "$LOGS/tools-pkgconf.log" 2>&1
}
build_nasm() {
  rm -rf "$BUILD/nasm-$NASM_V"; tar xf "$SRC/nasm-$NASM_V.tar.xz" -C "$BUILD"
  cd "$BUILD/nasm-$NASM_V"
  ./configure --prefix="$TOOLS" > "$LOGS/tools-nasm.log" 2>&1
  make -j"$JOBS" nasm >> "$LOGS/tools-nasm.log" 2>&1
  install -m 755 nasm "$TOOLS/bin/nasm"
}

t0=$(date +%s)
# Сборка самих инструментов — тоже без Homebrew в PATH (PATH меняется только в подоболочке).
if [ ! -x "$TOOLS/bin/pkgconf" ]; then
  ( export PATH="/usr/bin:/bin:/usr/sbin:/sbin"; build_pkgconf )
fi
if [ "$WANT" != arm64 ] && [ ! -x "$TOOLS/bin/nasm" ]; then
  ( export PATH="/usr/bin:/bin:/usr/sbin:/sbin"; build_nasm )
fi
echo "tools ready in $(( $(date +%s) - t0 )) s"
"$TOOLS/bin/pkgconf" --version
[ -x "$TOOLS/bin/nasm" ] && "$TOOLS/bin/nasm" -v
"$TOOLS/venv/bin/meson" --version; "$TOOLS/venv/bin/ninja" --version; "$TOOLS/venv/bin/cmake" --version | head -1
