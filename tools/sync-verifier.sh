#!/bin/bash
# Проверка манифеста у издателя — байт-в-байт копия приложения. Этот скрипт
# копирует её из репозитория FairSave (или только сверяет) и пересчитывает сумму
# в src/manifest.rs.sync, которую сверяет тест lib.rs.
#
#   tools/sync-verifier.sh <путь к репозиторию FairSave>           скопировать + cargo test
#   tools/sync-verifier.sh --check <путь к репозиторию FairSave>   только сверить (код 1 — разошлись)
#
# Почему копия, а не общий крейт: репозиторий инструментов публичный и живёт в
# отдельной организации (снос одного не сносит другой), а приложение — нет;
# ссылка из одного в другой связала бы их снова. Копия + сумма + векторы
# согласия (testdata/agreement) дают ту же гарантию без связи.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
check=0
if [ "${1:-}" = --check ]; then check=1; shift; fi
APP="${1:?usage: sync-verifier.sh [--check] <FairSave repo>}"
SRC="$APP/src-tauri/src/manifest.rs"
FIX="$APP/src-tauri/tests/fixtures"
[ -f "$SRC" ] || { echo "no $SRC" >&2; exit 2; }

ours="$(shasum -a 256 "$HERE/src/manifest.rs" | cut -d' ' -f1)"
theirs="$(shasum -a 256 "$SRC" | cut -d' ' -f1)"
if [ "$check" = 1 ]; then
  rc=0
  if [ "$ours" = "$theirs" ]; then
    echo "manifest.rs: identical ($ours)"
  else
    echo "manifest.rs DIFFERS: tools $ours, app $theirs"; rc=1
    diff -u "$HERE/src/manifest.rs" "$SRC" | head -40 || true
  fi
  # фикстуры, которые manifest.rs подключает include_bytes!
  for f in tools-manifest-62.json tools-manifest-62.json.minisig; do
    if ! cmp -s "$HERE/tests/fixtures/$f" "$FIX/$f"; then echo "fixture $f DIFFERS"; rc=1; fi
  done
  exit $rc
fi

cp "$SRC" "$HERE/src/manifest.rs"
mkdir -p "$HERE/tests/fixtures"
# Всё, что manifest.rs подключает через include_bytes!/include_str!, едет вместе с ним.
grep -o 'include_\(bytes\|str\)!("\.\./tests/fixtures/[^"]*")' "$SRC" | sed 's/.*fixtures\/\([^"]*\)".*/\1/' | sort -u |
  while read -r f; do cp "$FIX/$f" "$HERE/tests/fixtures/$f"; done
tmp="$(mktemp "$HERE/src/manifest.rs.sync.XXXXXX")"
{
  sed -n '1,/^# Тест lib.rs/p' "$HERE/src/manifest.rs.sync"
  echo "sha256 $theirs"
  echo "from src-tauri/src/manifest.rs (+ the fixtures it include_bytes!)"
  echo "synced $(date -u +%Y-%m-%d)"
} > "$tmp"
mv "$tmp" "$HERE/src/manifest.rs.sync"
echo "copied manifest.rs ($theirs) from $APP"
echo "running the publisher tests against it (agreement vectors included)..."
cd "$HERE" && cargo test --quiet
