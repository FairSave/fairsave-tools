#!/bin/bash
# Скопировать проверку манифеста из приложения: у издателя она та же байт в байт, чтобы CI не
# подписал того, что приложение отвергнет. Сумму в src/manifest.rs.sync сверяет тест lib.rs. Копия,
# а не общий крейт, — чтобы репозитории не зависели друг от друга. Заодно сверяет ключи и адреса:
# ci/trust.json — то же, что вкомпилировано в приложение.
#
#   tools/sync-verifier.sh <репозиторий FairSave>           скопировать и прогнать тесты
#   tools/sync-verifier.sh --check <репозиторий FairSave>   только сверить: код 1 — разошлись
set -euo pipefail
cd "$(dirname "$0")"
check=0
if [ "${1:-}" = --check ]; then check=1; shift; fi
app="${1:?usage: sync-verifier.sh [--check] <FairSave repo>}/src-tauri"

# manifest.rs и всё, что он подключает из фикстур приложения
files=(src/manifest.rs)
while read -r f; do files+=("tests/fixtures/$f"); done < <(
  grep -oE 'include_(bytes|str)!\("\.\./tests/fixtures/[^"]+' "$app/src/manifest.rs" | sed 's|.*/||' | sort -u)

rc=0
diff -u --label ci/trust.json --label "the app, PRODUCTION" \
  <(jq -r '(.manifest_urls + .pinned_keys + .allowed_urls)[]' ../ci/trust.json) \
  <(sed -n '/^const PRODUCTION/,/^};/p' "$app/src/supply/config.rs" | grep -oE '^[^/]*"[^"]+"' | cut -d'"' -f2) || rc=1
for f in "${files[@]}"; do
  if [ "$check" = 0 ]; then
    cp "$app/$f" "$f"
  elif ! diff -u "$f" "$app/$f"; then
    rc=1
  fi
done
if [ "$check" = 1 ]; then
  [ "$rc" = 0 ] && echo "identical: ci/trust.json ${files[*]}"
  exit "$rc"
fi
[ "$rc" = 0 ] || exit 1
{
  echo "# Сумма копии: пишет tools/sync-verifier.sh, сверяет тест lib.rs. Правки — только в приложении."
  echo "sha256 $(shasum -a 256 src/manifest.rs | cut -d' ' -f1)"
} > src/manifest.rs.sync
cargo test --quiet
