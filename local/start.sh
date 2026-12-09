#!/bin/bash
# Запустить локального издателя: http://127.0.0.1:8765/ поверх $FS_LOCAL_ROOT/www.
# Идемпотентно: уже запущен — просто говорит об этом. Журнал — $FS_LOCAL_ROOT/serve.log.
#
#   local/start.sh                    обычная скорость
#   FS_THROTTLE=400000 local/start.sh 400 КБ/с — проверить прерывание и докачку (Range)
#
# Приложение (debug-сборка) смотрит сюда так:
#   FAIRSAVE_TOOLS_MANIFEST=http://127.0.0.1:8765/tools-manifest.json
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO="$(dirname "$HERE")"
ROOT="${FS_LOCAL_ROOT:-$REPO/.local}"
PORT="${FS_PORT:-8765}"
PID="$ROOT/serve.pid"
LOG="$ROOT/serve.log"
[ -f "$ROOT/www/tools-manifest.json" ] || { echo "nothing to serve: run local/publish.py first ($ROOT/www)" >&2; exit 1; }

if [ -f "$PID" ] && kill -0 "$(cat "$PID")" 2>/dev/null; then
  echo "already running: pid $(cat "$PID"), http://127.0.0.1:$PORT/ (serial $(python3 -c "import json;print(json.load(open('$ROOT/www/tools-manifest.json'))['serial'])"))"
  exit 0
fi
if curl -s -o /dev/null --max-time 2 "http://127.0.0.1:$PORT/"; then
  echo "port $PORT is busy with another process" >&2; exit 1
fi
nohup python3 "$HERE/serve.py" "$ROOT/www" --port "$PORT" --throttle "${FS_THROTTLE:-0}" >> "$LOG" 2>&1 &
echo $! > "$PID"
for _ in $(seq 1 50); do
  if curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$PORT/tools-manifest.json"; then
    echo "serving $ROOT/www on http://127.0.0.1:$PORT/ (pid $(cat "$PID"), live serial $(python3 -c "import json;print(json.load(open('$ROOT/www/tools-manifest.json'))['serial'])"), log $LOG)"
    exit 0
  fi
  sleep 0.1
done
echo "server did not come up, see $LOG" >&2
exit 1
