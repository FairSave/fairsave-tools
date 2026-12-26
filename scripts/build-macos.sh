#!/bin/bash
# Весь рецепт ffmpeg для macOS по порядку: его зовут CI (job build-macos) и local/publish.py.
# Результат — $FS_BUILD_ROOT/dist/ffmpeg-<версия>-fs<N>-macos-<arch>.zip, его запись манифеста
# (.entry.json) и отчёт канарейки. На M3 — около 5 минут с нуля, 2 — с готовыми зависимостями.
#
# Использование: FS_BUILD_LABEL=fs<N> scripts/build-macos.sh <arm64|x86_64>
#   FFMPEG_VERSION, FFMPEG_SHA256   что собирать (по умолчанию — политика ci/pins.json)
#   FS_BUILD_ROOT                   корень сборки (по умолчанию <repo>/.build)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ARCH="${1:?usage: build-macos.sh <arm64|x86_64>}"
: "${FS_BUILD_LABEL:?set FS_BUILD_LABEL=fs<serial>}"
PYTHON="${PYTHON:-$(command -v python3)}"; export PYTHON
# shellcheck source=common.sh
source "$HERE/common.sh"
GPG="${GPG:-$(find_gpg || true)}"; export GPG

t0=$(date +%s)
"$HERE/00-fetch-sources.sh"
"$HERE/10-build-tools.sh" "$ARCH"
"$HERE/20-build-deps.sh" "$ARCH"
"$HERE/30-build-ffmpeg.sh" "$ARCH"
"$PYTHON" "$HERE/package.py" "$ARCH"
"$HERE/40-smoke.sh" "$ARCH"
echo "build-macos $ARCH $FS_BUILD_LABEL: $(( $(date +%s) - t0 )) s total"
