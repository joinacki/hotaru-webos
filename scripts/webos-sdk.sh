#!/usr/bin/env bash
# Install only checksum-verified SDK inputs; never silently adopt an unverified existing tree.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
SDK="${WEBOS_SDK:-$HOME/webos-sdk}"
HOST_PYTHON="$(command -v python3)"
LOCK_TOOL="$ROOT/scripts/sdk_lock.py"
SDK_DIR="$SDK/arm-webos-linux-gnueabi_sdk-buildroot"
ARES_ASSET="$("$HOST_PYTHON" "$LOCK_TOOL" value ares name)"
ARES_DIR="$SDK/bin/${ARES_ASSET%.tar.gz}"

mkdir -p "$SDK/bin"
archive=""
trap 'if [ -n "$archive" ]; then rm -f "$archive"; fi' EXIT

install_component() {
    local kind="$1" dir="$2" dest="$3"
    if [ -e "$dir" ] || [ -L "$dir" ]; then
        "$HOST_PYTHON" "$LOCK_TOOL" check "$kind" "$dir"
        return
    fi
    archive="$(mktemp)"
    curl --fail --silent --show-error --location --retry 3 --proto '=https' --proto-redir '=https' \
        -o "$archive" "$("$HOST_PYTHON" "$LOCK_TOOL" value "$kind" url)"
    "$HOST_PYTHON" "$LOCK_TOOL" verify-archive "$kind" "$archive"
    if [ "$kind" = sdk ]; then
        tar xjf "$archive" -C "$dest"
        (cd "$dir" && ./relocate-sdk.sh)
    else
        tar xzf "$archive" -C "$dest"
    fi
    "$HOST_PYTHON" "$LOCK_TOOL" record "$kind" "$dir" "$archive"
    "$HOST_PYTHON" "$LOCK_TOOL" check "$kind" "$dir"
    rm -f "$archive"
    archive=""
}

install_component sdk "$SDK_DIR" "$SDK"
install_component ares "$ARES_DIR" "$SDK/bin"
"$SDK_DIR/bin/arm-webos-linux-gnueabi-gcc" --version
"$ARES_DIR/ares-package" --help >/dev/null
echo "webOS SDK ready in $SDK"
