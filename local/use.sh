#!/bin/bash
# Какой выпуск «опубликован»: его манифест копируется в корень www. Сервер перезапускать не нужно.
#
#   local/use.sh 1|2|3   первая установка, обновление или откат (local/publish.py)
#   local/use.sh         что опубликовано сейчас
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${FS_LOCAL_ROOT:-$(dirname "$HERE")/.local}"
W="$ROOT/www"
live() { python3 -c "import json;m=json.load(open('$W/tools-manifest.json'));print('live serial', m['serial'], [(c['name'], c['version']) for c in m['components']])"; }
if [ -z "${1:-}" ]; then
  live
  for d in "$W"/tools-*/; do
    [ -d "$d" ] || continue
    d="${d%/}"; echo "available: ${d##*/tools-}"
  done
  exit 0
fi
S="$1"
[ -f "$W/tools-$S/tools-manifest.json.minisig" ] || { echo "no signed manifest $W/tools-$S" >&2; exit 1; }
for f in tools-manifest.json tools-manifest.json.minisig; do
  cp "$W/tools-$S/$f" "$W/.$f.tmp"
done
# Между двумя mv приложение может взять пару из разных выпусков — отвергнет её и придёт снова
mv "$W/.tools-manifest.json.minisig.tmp" "$W/tools-manifest.json.minisig"
mv "$W/.tools-manifest.json.tmp" "$W/tools-manifest.json"
live
