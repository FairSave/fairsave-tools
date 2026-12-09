#!/bin/bash
# Весь рецепт сборки ffmpeg для macOS по порядку — то, что зовёт CI (job build-macos)
# и локальный издатель (local/publish.sh). Результат: $FS_BUILD_ROOT/dist/
#   ffmpeg-<ver>-fs<N>-macos-<arch>.zip (+ .entry.json), BUILDINFO-*.json, configure-*.txt
#
# Использование: scripts/build-macos.sh <arm64|x86_64>
# Окружение:
#   FS_BUILD_LABEL=fs<N>   метка сборки (CI: serial будущего манифеста), обязательна
#   FFMPEG_VERSION=9.1     версия из плана (ci/plan.py), FFMPEG_SHA256 — если известна;
#                          без них — самая новая версия линии ci/pins.json с известной суммой
#   FS_BUILD_ROOT=DIR      корень сборки (по умолчанию <repo>/.build)
#   FS_SKIP_SMOKE=1        не запускать канарейку (кросс-сборка без Rosetta)
# Замерено на M3 (8 ядер), FFmpeg 9.0.2: инструменты 23 с, зависимости arm64 80 с,
# ffmpeg arm64 38+116 с; на раннере macos-15 (M1, 3 ядра) ожидаемо в 2–3 раза дольше.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ARCH="${1:?usage: build-macos.sh <arm64|x86_64>}"
: "${FS_BUILD_LABEL:?set FS_BUILD_LABEL=fs<serial>}"
export FS_BUILD_LABEL
# Абсолютные пути инструментов вызывающего: шаги идут в вычищенном окружении.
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
if [ -z "${FS_SKIP_SMOKE:-}" ]; then
  "$HERE/40-smoke.sh" "$ARCH"
fi
echo "build-macos $ARCH $FS_BUILD_LABEL: $(( $(date +%s) - t0 )) s total"
