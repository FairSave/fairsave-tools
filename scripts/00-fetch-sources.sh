#!/bin/bash
# Скачать и проверить ВСЕ исходники сборки в $SRC:
#   * FFmpeg: подпись GPG обязана быть от прибитого отпечатка (VALIDSIG), плюс
#     SHA-256, если он известен заранее;
#   * libvpx, dav1d, SVT-AV1, opus, nasm, pkgconf: прибитые SHA-256.
# Эти же файлы потом уходят в релиз как «соответствующий исходный код» (LGPL 2.1 §4,
# ffmpeg.org/legal.html: «distribute the source ... even if unmodified»).
# Использование: scripts/00-fetch-sources.sh
set -euo pipefail
# shellcheck source=common.sh
source "$(dirname "$0")/common.sh"
GPG="${GPG:-$(find_gpg || true)}"
[ -n "$GPG" ] && [ -x "$GPG" ] || { echo "gpg not found (set GPG=/path/to/gpg)" >&2; exit 1; }
export GPG
clean_env "$0" "$@"

TB="ffmpeg-$FFMPEG_VERSION.tar.xz"
cd "$SRC"
[ -f "$TB" ] || { curl -fsSL --retry 3 -o "$TB.part" "https://ffmpeg.org/releases/$TB"; mv "$TB.part" "$TB"; }
curl -fsSL --retry 3 -o "$TB.asc" "https://ffmpeg.org/releases/$TB.asc"

# gpgv, а не gpg --verify: ему не нужен gpg-agent и состояние в GNUPGHOME.
# (Живая находка: gpg --import в длинном каталоге сборки падает с «can't connect
# to the gpg-agent: File name too long» — путь сокета длиннее 104 байт macOS.)
GPGV="$(dirname "$GPG")/gpgv"
[ -x "$GPGV" ] || { echo "gpgv not found next to $GPG" >&2; exit 1; }
export GNUPGHOME="$FS_BUILD_ROOT/gnupg"   # --show-keys ничего не пишет в ~/.gnupg
rm -rf "$GNUPGHOME"; mkdir -p "$GNUPGHOME"; chmod 700 "$GNUPGHOME"
# Сначала проверяем сам файл ключа: в репозитории должен лежать именно ключ с
# прибитым отпечатком (подмену файла в PR видно по красной сборке).
keyfpr="$("$GPG" --batch --with-colons --show-keys "$FFMPEG_KEY_FILE" 2>/dev/null | awk -F: '/^fpr:/{print $10; exit}')"
if [ "$keyfpr" != "$FFMPEG_KEY_FPR" ]; then
  echo "scripts/keys: key fingerprint is '$keyfpr', expected $FFMPEG_KEY_FPR" >&2
  exit 1
fi
"$GPG" --batch --dearmor < "$FFMPEG_KEY_FILE" > "$GNUPGHOME/ffmpeg-release.gpg"
status="$("$GPGV" --keyring "$GNUPGHOME/ffmpeg-release.gpg" --status-fd 1 "$TB.asc" "$TB" 2>/dev/null || true)"
# VALIDSIG <отпечаток подписавшего ключа> ... <отпечаток основного ключа>: подпись
# может быть сделана подключом, поэтому принимаем совпадение в первом или последнем поле.
if ! awk -v fpr="$FFMPEG_KEY_FPR" '$1=="[GNUPG:]" && $2=="VALIDSIG" && ($3==fpr || $NF==fpr) {ok=1} END {exit !ok}' <<<"$status"; then
  echo "GPG: no VALID signature by $FFMPEG_KEY_FPR on $TB" >&2
  echo "$status" >&2
  exit 1
fi
echo "GPG OK: $(grep -E '^\[GNUPG:\] VALIDSIG' <<<"$status" | cut -d' ' -f1-5)"
if [ -n "$FFMPEG_SHA256" ]; then
  sha256_check "$TB" "$FFMPEG_SHA256"
  echo "SHA-256 OK (pinned): $FFMPEG_SHA256"
else
  echo "SHA-256 (new release, recorded in BUILDINFO): $(sha256_of "$TB")"
fi

fetch "https://github.com/webmproject/libvpx/archive/refs/tags/v$VPX_V.tar.gz" "libvpx-$VPX_V.tar.gz" "$VPX_SHA"
fetch "https://downloads.videolan.org/pub/videolan/dav1d/$DAV1D_V/dav1d-$DAV1D_V.tar.xz" "dav1d-$DAV1D_V.tar.xz" "$DAV1D_SHA"
fetch "https://gitlab.com/AOMediaCodec/SVT-AV1/-/archive/v$SVT_V/SVT-AV1-v$SVT_V.tar.gz" "SVT-AV1-v$SVT_V.tar.gz" "$SVT_SHA"
fetch "https://downloads.xiph.org/releases/opus/opus-$OPUS_V.tar.gz" "opus-$OPUS_V.tar.gz" "$OPUS_SHA"
fetch "https://www.nasm.us/pub/nasm/releasebuilds/$NASM_V/nasm-$NASM_V.tar.xz" "nasm-$NASM_V.tar.xz" "$NASM_SHA"
fetch "https://distfiles.ariadne.space/pkgconf/pkgconf-$PKGCONF_V.tar.xz" "pkgconf-$PKGCONF_V.tar.xz" "$PKGCONF_SHA"
echo "sources OK in $SRC"
