#!/bin/bash
# PATH намеренно меняется только в подоболочках сборки инструментов.
# shellcheck disable=SC2030,SC2031
# Инструменты сборки — в $TOOLS, никогда не системно: pkgconf, который видит только наши библиотеки,
# nasm (для x86_64), venv с meson, ninja и cmake — по хэшам из build-requirements.txt.
# Использование: PYTHON=/path/to/python3.10+ scripts/10-build-tools.sh <arm64|x86_64>
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
ARCH="${1:?arch}"
PYTHON="${PYTHON:-$(command -v python3)}"

# Python вызывающего: meson нужен 3.10, а системный — 3.9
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
# И сами инструменты собираются без Homebrew в PATH
if [ ! -x "$TOOLS/bin/pkgconf" ]; then
  ( export PATH="/usr/bin:/bin:/usr/sbin:/sbin"; build_pkgconf )
fi
if [ "$ARCH" = x86_64 ] && [ ! -x "$TOOLS/bin/nasm" ]; then
  ( export PATH="/usr/bin:/bin:/usr/sbin:/sbin"; build_nasm )
fi
echo "tools ready in $(( $(date +%s) - t0 )) s"
"$TOOLS/bin/pkgconf" --version
[ -x "$TOOLS/bin/nasm" ] && "$TOOLS/bin/nasm" -v
"$TOOLS/venv/bin/meson" --version; "$TOOLS/venv/bin/ninja" --version; "$TOOLS/venv/bin/cmake" --version | head -1
