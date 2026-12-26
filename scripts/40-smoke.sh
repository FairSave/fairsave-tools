#!/bin/bash
# Канарейка готового архива (ci/canary.py) — как из Finder: без окружения и Homebrew в PATH.
# Кросс-сборку x86_64 на arm64 запускает Rosetta 2; без неё запись остаётся без отметки канарейки,
# и в манифест её не возьмут.
# Использование: scripts/40-smoke.sh <arm64|x86_64>
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
ARCH="${1:?arch}"
PYTHON="${PYTHON:-$(command -v python3)}"
if [ "$ARCH" = x86_64 ] && ! arch -x86_64 /usr/bin/true 2>/dev/null; then
  echo "::warning::40-smoke: this Mac cannot run x86_64 - the build stays without a canary"
  exit 0
fi
env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin "$PYTHON" "$REPO/ci/canary.py" \
  "$DIST/ffmpeg-$FFMPEG_VERSION-$FS_BUILD_LABEL-macos-$(manifest_arch "$ARCH").zip"
