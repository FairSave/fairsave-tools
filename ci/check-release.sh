#!/bin/bash
# Проверить каталог release/ кодом приложения и правилами выпуска; ответ — и в сводку прогона, по
# ней владелец решает. С --unsigned — до подписи.
# Рядом — current/ (ci/published.sh) и собранный fs-verify, в окружении — SERIAL и PREFIX.
set -euo pipefail
cd "$(dirname "$0")/.."
rc=0
report="$(tools/target/release/fs-verify "$@" --trust ci/trust.json --manifest release/tools-manifest.json \
  --published current/tools-manifest.json --oldest-macos "$(jq -r .oldest_macos ci/pins.json)" \
  --release-prefix "$PREFIX" --assets-dir release 2>&1)" || rc=$?
echo "$report"
{
  echo "### tools-$SERIAL, built from \`${GITHUB_SHA:0:12}\`"
  echo '```'
  echo "$report"
  echo '```'
} >> "$GITHUB_STEP_SUMMARY"
exit "$rc"
