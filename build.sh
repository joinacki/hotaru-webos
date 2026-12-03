#!/usr/bin/env bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HOST_PYTHON="$(command -v python3.12)"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$SCRIPT_DIR" show -s --format=%ct HEAD)}"
umask 022
SDK="${WEBOS_SDK:-$HOME/webos-sdk}"
TOOLCHAIN_DIR="${TOOLCHAIN_DIR:-$SDK/arm-webos-linux-gnueabi_sdk-buildroot}"
case "$(uname -s)-$(uname -m)" in
    Linux-aarch64) ares_platform=linux-aarch64 ;;
    Darwin-arm64) ares_platform=macos-aarch64 ;;
    *) ares_platform=unsupported ;;
esac
ARES_BIN="${ARES_BIN:-$SDK/bin/ares-cli-rs-v0.7.0-$ares_platform}"

[ -f "$TOOLCHAIN_DIR/environment-setup" ] || { echo "Toolchain not found at $TOOLCHAIN_DIR" >&2; exit 1; }
[ -x "$ARES_BIN/ares-package" ] || { echo "ares-package not found at $ARES_BIN" >&2; exit 1; }

# Verify the actual installation paths before sourcing or executing SDK tools.
python3 "$SCRIPT_DIR/scripts/sdk_lock.py" check sdk "$TOOLCHAIN_DIR"
python3 "$SCRIPT_DIR/scripts/sdk_lock.py" check ares "$ARES_BIN"

# LVGL is not vendored in git; fetch the pinned tag on first build.
if [ ! -f "$SCRIPT_DIR/third_party/lvgl/lvgl.h" ]; then
    echo "Fetching LVGL v8.3.11..."
    git clone --depth 1 --branch v8.3.11 https://github.com/lvgl/lvgl.git "$SCRIPT_DIR/third_party/lvgl"
fi
python3 "$SCRIPT_DIR/scripts/native_dependencies.py" check-lvgl

export PATH="$TOOLCHAIN_DIR/bin:$ARES_BIN:$PATH"
# shellcheck disable=SC1091
source "$TOOLCHAIN_DIR/environment-setup"

# Link the real libchiaki when a staging tree from scripts/chiaki-lib-build-webos.sh
# is present (out/ is gitignored); otherwise the app builds with the simulated backend.
CHIAKI_STAGING="${CHIAKI_LIB_STAGING:-}"
if [ -z "$CHIAKI_STAGING" ] && [ -f "$SCRIPT_DIR/out/chiaki-lib-staging/lib/libchiaki.a" ]; then
    CHIAKI_STAGING="$SCRIPT_DIR/out/chiaki-lib-staging"
fi
if [ -n "$CHIAKI_STAGING" ]; then
    echo "Using libchiaki from $CHIAKI_STAGING"
else
    echo "libchiaki staging not found: building with the simulated session backend"
fi

BUILD="$SCRIPT_DIR/out/build"
rm -rf "$BUILD"
cmake -S "$SCRIPT_DIR" -B "$BUILD" -G "Unix Makefiles" \
    -DCMAKE_TOOLCHAIN_FILE="$TOOLCHAIN_DIR/share/buildroot/toolchainfile.cmake" \
    -DCMAKE_BUILD_TYPE=Release \
    -DCHIAKI_LIB_STAGING="$CHIAKI_STAGING"
cmake --build "$BUILD" --target lvgl -j"$(nproc 2>/dev/null || sysctl -n hw.ncpu)"
"$HOST_PYTHON" "$SCRIPT_DIR/scripts/reproducible_archives.py" lvgl "$BUILD"
cmake --build "$BUILD" --target hotaru -j"$(nproc 2>/dev/null || sysctl -n hw.ncpu)"
cmake --build "$BUILD" --target hotaru-package
"$HOST_PYTHON" "$SCRIPT_DIR/scripts/reproducible_archives.py" ipk "$SCRIPT_DIR/dist" "$SCRIPT_DIR/appinfo.json"

echo
echo "== built =="
# shellcheck disable=SC2012 # only shows the package and its size
ls -lht "$SCRIPT_DIR"/dist/*.ipk 2>/dev/null | head -1