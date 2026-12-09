#!/bin/bash
# Канарейка на готовом архиве: распаковать внутри процесса (как приложение),
# сверить sha256 каждого файла с записью манифеста и прогнать ci/canary.py с
# профилем macos (версия, ворота лицензии, кодеки, кодирования, мини-smart-cut).
# Кросс-сборку x86_64 на arm64 запускаем под Rosetta 2, если она есть; иначе
# остаются статические ворота из 30-build-ffmpeg.sh (otool, лицензии, minos, пути),
# запись НЕ получает canary.ok, и make_manifest её не подпишет (только --allow-uncanaried
# локального издателя).
# Использование: scripts/40-smoke.sh <arm64|x86_64>
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
ARCH="${1:?arch}"
PYTHON="${PYTHON:-$(command -v python3)}"
PLAT="macos-$(manifest_arch "$ARCH")"
VERSION="$FFMPEG_VERSION-$FS_BUILD_LABEL"
ZIP="$DIST/ffmpeg-$VERSION-$PLAT.zip"
T="$BUILD/smoke-$ARCH-$FS_BUILD_LABEL"

prefix=()
if [ "$ARCH" = x86_64 ] && [ "$(uname -m)" != x86_64 ]; then
  if arch -x86_64 /usr/bin/true 2>/dev/null; then
    prefix=(arch -x86_64)
  else
    echo "::warning::40-smoke: no Rosetta 2 on this arm64 host - x86_64 build checked statically only"
    exit 0
  fi
fi

"$PYTHON" "$REPO/ci/verify_archive.py" "$ZIP" "$ZIP.entry.json" "$T/unpacked" > "$T.unpack.json"
# Как Finder-запуск: пустое окружение, PATH без Homebrew (факт A1).
env -i HOME="$HOME" PATH=/usr/bin:/bin:/usr/sbin:/sbin ${prefix[@]+"${prefix[@]}"} \
  "$PYTHON" "$REPO/ci/canary.py" --ffmpeg "$T/unpacked/bin/ffmpeg" --ffprobe "$T/unpacked/bin/ffprobe" \
  --reports "$VERSION" --profile macos --work "$T/work" --json "$DIST/canary-$VERSION-$PLAT.json" > /dev/null \
  || { cat "$DIST/canary-$VERSION-$PLAT.json" >&2; exit 1; }
# Канарейка прошла — отметка в записи. Без неё make_manifest запись не возьмёт: так
# кросс-сборка x86_64, которую нечем было запустить, не уйдёт пользователям непроверенной.
"$PYTHON" - "$DIST/canary-$VERSION-$PLAT.json" "$ZIP.entry.json" <<'EOF'
import json, sys
r = json.load(open(sys.argv[1]))
print(f"canary {r['profile']} {r['reports']}: ok={r['ok']} hard={r['hard_failures']} soft={r['soft_failures']}")
print(f"  encoded: {r['info'].get('encoded')} smart_cut: {r['info'].get('smart_cut')} counts: {r['info'].get('counts')}")
e = json.load(open(sys.argv[2]))
e['canary'] = {'ok': bool(r['ok']), 'report': sys.argv[1].rsplit('/', 1)[-1], 'soft_failures': r['soft_failures']}
with open(sys.argv[2], 'w') as f:
    f.write(json.dumps(e, indent=1, ensure_ascii=False) + '\n')
EOF
