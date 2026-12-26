#!/bin/bash
# Манифест, который пользователи получают сейчас, — в current/. Каждый job берёт его сам: пока
# прогон ждал одобрения, мог выйти другой выпуск.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p current
for f in tools-manifest.json tools-manifest.json.minisig; do
  curl -fsSL --retry 3 -o "current/$f" \
    "https://github.com/${GITHUB_REPOSITORY:?}/releases/latest/download/$f"
done
