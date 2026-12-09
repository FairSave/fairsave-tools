#!/bin/bash
# Какой манифест «опубликован» сейчас (то, что отдаёт latest/download): скопировать
# www/tools-<serial>/tools-manifest.json(.minisig) в корень www атомарно (копия + rename).
# Сервер перезапускать не нужно.
#
#   local/use.sh 1    исходная установка: ffmpeg <версия>-fs1 + deno
#   local/use.sh 2    обновление: ffmpeg <версия>-fs2 (приложение обновит в фоне)
#   local/use.sh 3    серверный откат: снова <версия>-fs1, но serial 3 (желаемое состояние)
#   local/use.sh      показать, что опубликовано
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
# Между двумя rename есть окно: приложение, попавшее в него, получит пару из разных
# serial, отвергнет её (bad signature) и возьмёт снова при следующей синхронизации.
# У настоящего релиза GitHub такого окна нет: latest переключается одной публикацией.
mv "$W/.tools-manifest.json.minisig.tmp" "$W/tools-manifest.json.minisig"
mv "$W/.tools-manifest.json.tmp" "$W/tools-manifest.json"
live
