#!/usr/bin/env bash
# scripts/webos-sdk.sh - install what ./build.sh needs into ~/webos-sdk (Linux ARM64 or macOS ARM64):
# webosbrew's native toolchain (cross gcc, sysroot with SDL2 and NDL DirectMedia) and ares-cli-rs
# (ares-package makes the .ipk). Skips what is already there. The release workflow runs it too.
#
#   scripts/webos-sdk.sh
#
# Env: WEBOS_SDK (default ~/webos-sdk).
set -euo pipefail

TOOLCHAIN_TAG="webos-d7ed7ee.6"
ARES_TAG="v0.7.0"
SDK="${WEBOS_SDK:-$HOME/webos-sdk}"

case "$(uname -s)-$(uname -m)" in
    Linux-aarch64)
        TOOLCHAIN_ASSET="arm-webos-linux-gnueabi_sdk-buildroot_linux-aarch64.tar.bz2"
        ARES_NAME="ares-cli-rs-$ARES_TAG-linux-aarch64"
        ARES_SHA256="dd35c60939c0024a26eeb1268c13a6c539fd129c293080ebc2901bb29346fd99"
        ;;
    Darwin-arm64)
        TOOLCHAIN_ASSET="arm-webos-linux-gnueabi_sdk-buildroot_darwin-arm64.tar.bz2"
        ARES_NAME="ares-cli-rs-$ARES_TAG-macos-aarch64"
        ARES_SHA256=""
        ;;
    *) echo "error: pinned SDK requires Linux aarch64 or Darwin arm64" >&2; exit 1 ;;
esac
# Reject a cached SDK for the wrong host before attempting to execute it.
SDK_COMPILER="$SDK/arm-webos-linux-gnueabi_sdk-buildroot/bin/arm-webos-linux-gnueabi-gcc"
if [ -f "$SDK/arm-webos-linux-gnueabi_sdk-buildroot/environment-setup" ]; then
    "$SDK_COMPILER" --version >/dev/null || { echo "error: existing SDK is not usable on this host; use a separate WEBOS_SDK directory" >&2; exit 1; }
fi
mkdir -p "$SDK/bin"

if [ ! -f "$SDK/arm-webos-linux-gnueabi_sdk-buildroot/environment-setup" ]; then
    echo "== toolchain $TOOLCHAIN_TAG"
    curl -fL --retry 3 "https://github.com/webosbrew/native-toolchain/releases/download/$TOOLCHAIN_TAG/$TOOLCHAIN_ASSET" |
        tar xj -C "$SDK"
    (cd "$SDK/arm-webos-linux-gnueabi_sdk-buildroot" && ./relocate-sdk.sh)
fi

if [ ! -x "$SDK/bin/$ARES_NAME/ares-package" ]; then
    echo "== ares-cli-rs $ARES_TAG"
    archive=$(mktemp)
    trap 'rm -f "$archive"' EXIT
    curl -fL --retry 3 -o "$archive" "https://github.com/webosbrew/ares-cli-rs/releases/download/$ARES_TAG/$ARES_NAME.tar.gz"
    if [ -n "$ARES_SHA256" ]; then
        printf '%s  %s\n' "$ARES_SHA256" "$archive" | sha256sum -c -
    fi
    tar xz -C "$SDK/bin" -f "$archive"
    rm -f "$archive"
    trap - EXIT
fi

"$SDK_COMPILER" --version
"$SDK/bin/$ARES_NAME/ares-package" --help >/dev/null
echo "webOS SDK ready in $SDK"
