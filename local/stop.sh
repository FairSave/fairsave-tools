#!/bin/bash
# Остановить локального издателя (local/start.sh). Идемпотентно.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${FS_LOCAL_ROOT:-$(dirname "$HERE")/.local}"
PORT="${FS_PORT:-8765}"
PID="$ROOT/serve.pid"
if [ -f "$PID" ]; then
  pid="$(cat "$PID")"
  if kill -0 "$pid" 2>/dev/null; then
    kill "$pid"
    for _ in $(seq 1 50); do kill -0 "$pid" 2>/dev/null || break; sleep 0.1; done
    kill -0 "$pid" 2>/dev/null && kill -9 "$pid"
    echo "stopped pid $pid"
  else
    echo "not running (stale pid $pid)"
  fi
  rm -f "$PID"
else
  echo "not running"
fi
if curl -s -o /dev/null --max-time 1 "http://127.0.0.1:$PORT/"; then
  echo "port $PORT still answers: another process holds it" >&2
  exit 1
fi
