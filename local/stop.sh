#!/bin/bash
# Остановить сервер local/start.sh.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${FS_LOCAL_ROOT:-$(dirname "$HERE")/.local}"
PORT="${FS_PORT:-8765}"
PID="$ROOT/serve.pid"
pid="$(cat "$PID" 2>/dev/null || true)"
# Номер из файла мог достаться другой программе
running() { [ -n "$pid" ] && ps -o command= -p "$pid" 2>/dev/null | grep -qF "$HERE/serve.py"; }
if running; then
  kill "$pid"
  for _ in $(seq 1 50); do running || break; sleep 0.1; done
  if running; then kill -9 "$pid"; fi
  echo "stopped pid $pid"
else
  echo "not running"
fi
rm -f "$PID"
if curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$PORT/"; then
  echo "port $PORT still answers: another process holds it" >&2
  exit 1
fi
