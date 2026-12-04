#!/usr/bin/env bash
# scripts/chiaki-lib-build-webos.sh - cross-compile libchiaki (chiaki-ng/lib) and its static deps for webOS
#
# Builds on a macOS or Linux host with the webosbrew buildroot toolchain (the one ./build.sh uses) and
# installs a staging tree the app links against:
#   out/chiaki-lib-staging/include   chiaki/*.h (+ the generated chiaki/config.h), curl/, openssl/, ...
#   out/chiaki-lib-staging/lib       libchiaki.a and every static archive it needs
#   out/chiaki-lib-staging/link.txt  the ordered link line (archives, then system libs)
#   out/chiaki-lib-staging/licenses  every bundled component's license, shipped in the .ipk
# Sources, build trees and the host Python venv (nanopb generator) live in out/chiaki-lib-build.
#
#   scripts/chiaki-lib-build-webos.sh
#   REBUILD=1 scripts/chiaki-lib-build-webos.sh               rebuild every step from scratch
#   REBUILD="openssl chiaki" scripts/chiaki-lib-build-webos.sh only the named steps
# Steps: openssl opus jsonc miniupnpc libevent chiaki. A dependency is skipped while its archive is in
# staging; chiaki (with chiaki-ng's own curl, jerasure, gf-complete and nanopb) is an incremental build.
#
# OpenSSL, Opus, json-c, miniupnpc and libevent are cross-built from their release tarballs, with workarounds for
# the TV's old glibc; curl is a separately pinned release archive; jerasure, gf-complete and nanopb
# come from chiaki-ng's own submodules. Only libchiaki
# is built: no GUI or CLI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git -C "$ROOT" show -s --format=%ct HEAD)}"
umask 022
TOOLCHAIN_DIR="${TOOLCHAIN_DIR:-${WEBOS_SDK:-$HOME/webos-sdk}/arm-webos-linux-gnueabi_sdk-buildroot}"
TOOLCHAIN_FILE="$TOOLCHAIN_DIR/share/buildroot/toolchainfile.cmake"
SYSROOT="$TOOLCHAIN_DIR/arm-webos-linux-gnueabi/sysroot"
TARGET=arm-webos-linux-gnueabi
CHIAKI_NG="$ROOT/chiaki-ng"
STAGING="$ROOT/out/chiaki-lib-staging"
WORK="$ROOT/out/chiaki-lib-build"
REBUILD="${REBUILD:-0}"
JOBS="$(sysctl -n hw.ncpu 2>/dev/null || nproc)"

log() { printf '\n== %s\n' "$*"; }
die() { echo "error: $*" >&2; exit 1; }

[ -f "$TOOLCHAIN_DIR/environment-setup" ] || die "toolchain not found at $TOOLCHAIN_DIR"
[ -f "$CHIAKI_NG/lib/CMakeLists.txt" ] || die "chiaki-ng submodule missing: git submodule update --init chiaki-ng"

# Host tools, resolved before the SDK environment puts its own bin/ first in PATH
HOST_PYTHON="$(command -v python3)" || die "python3 not found"
"$HOST_PYTHON" "$ROOT/scripts/sdk_lock.py" check sdk "$TOOLCHAIN_DIR"
HOST_PKG_CONFIG="$(command -v pkg-config || echo "$TOOLCHAIN_DIR/bin/pkgconf")"

# The Linux toolchain's bin/ has a perl and shasum that only run on its build machine, and
# it goes on PATH below: keep the host's ahead of them (a no-op on macOS)
HOSTBIN="$WORK/hostbin"
mkdir -p "$HOSTBIN"
for tool in perl shasum; do
    host_tool="$(command -v "$tool")" && ln -sfn "$host_tool" "$HOSTBIN/$tool"
done

# shellcheck disable=SC1091
source "$TOOLCHAIN_DIR/environment-setup" >/dev/null

START=$SECONDS
mkdir -p "$STAGING/include" "$STAGING/lib" "$WORK"/{downloads,src,build,bin,toolchain}

# The darwin toolchain-wrapper fails when run by bare name from PATH ("readlink: No such file or
# directory") and otherwise derives a wrong default sysroot from its own path. CMake is unaffected
# (absolute compiler path + CMAKE_SYSROOT); the OpenSSL, Opus and link-test builds use these shims.
for tool in gcc g++ cpp; do
    printf '#!/bin/sh\nexec "%s" --sysroot="%s" "$@"\n' "$TOOLCHAIN_DIR/bin/$TARGET-$tool" "$SYSROOT" \
        > "$WORK/toolchain/$TARGET-$tool"
    chmod +x "$WORK/toolchain/$TARGET-$tool"
done
for tool in ar as ld nm objcopy objdump ranlib readelf strip; do
    ln -sfn "$TOOLCHAIN_DIR/bin/$TARGET-$tool" "$WORK/toolchain/$TARGET-$tool"
done
CROSS="$WORK/toolchain/$TARGET-"
export PATH="$WORK/toolchain:$HOSTBIN:$TOOLCHAIN_DIR/bin:$PATH"
export CC="${CROSS}gcc" CXX="${CROSS}g++" CPP="${CROSS}cpp" AR="${CROSS}ar" AS="${CROSS}as" LD="${CROSS}ld" \
    NM="${CROSS}nm" RANLIB="${CROSS}ranlib" STRIP="${CROSS}strip" OBJCOPY="${CROSS}objcopy" \
    OBJDUMP="${CROSS}objdump" READELF="${CROSS}readelf"

rebuild_requested() { # step
    [ "$REBUILD" = 1 ] || [[ " ${REBUILD//,/ } " == *" $1 "* ]]
}

# True when the step must run: a rebuild was requested or its marker file is missing
need() { # step marker
    rebuild_requested "$1" && return 0
    if [ -f "$2" ]; then
        echo "-- $1: cached (${2#"$ROOT"/})"
        return 1
    fi
    return 0
}

fetch() { # file sha256 url...
    local file="$WORK/downloads/$1" sum="$2" url
    shift 2
    if [ ! -s "$file" ]; then
        for url in "$@"; do
            echo "-- download $url"
            if curl -fL --retry 3 --silent --show-error -o "$file.part" "$url"; then
                mv "$file.part" "$file"
                break
            fi
        done
    fi
    [ -s "$file" ] || die "download failed: $1"
    echo "$sum  $file" | shasum -a 256 -c --status || die "checksum mismatch: $file"
}

unpack() { # tarball top-level-dir
    rm -rf "$WORK/src/$2"
    tar xf "$WORK/downloads/$1" -C "$WORK/src"
    [ -d "$WORK/src/$2" ] || die "$1 did not unpack to $2"
}

fresh_build_dir() { # name -> prints the path
    rm -rf "$WORK/build/$1"
    mkdir -p "$WORK/build/$1"
    echo "$WORK/build/$1"
}

CMAKE_COMMON=(
    -G "Unix Makefiles"
    -DCMAKE_TOOLCHAIN_FILE="$TOOLCHAIN_FILE"
    -DCMAKE_BUILD_TYPE=Release
    -DCMAKE_POLICY_VERSION_MINIMUM=3.5
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON
    -DBUILD_SHARED_LIBS=OFF
)

cmake_dep() { # name src-dir extra-args...
    local name="$1" src="$2" b
    shift 2
    b="$(fresh_build_dir "$name")"
    cmake -S "$src" -B "$b" "${CMAKE_COMMON[@]}" \
        -DCMAKE_INSTALL_PREFIX="$STAGING" -DCMAKE_INSTALL_LIBDIR=lib "$@"
    cmake --build "$b" -j"$JOBS"
    cmake --install "$b"
}

# ── OpenSSL ─────────────────────────────────────────────────────────────────────
# Static (no-shared, no-module): the TV ships 1.0.2 and the sysroot 1.1, neither may be loaded at runtime.
# openssldir=/etc/ssl so the default verify paths (curl's CA fallback) point at the TV's tree, not at
# this host; SSL_CERT_FILE / SSL_CERT_DIR override them at runtime. no-async: glibc 2.12 on ARM has only
# failing {get,set,make}context stubs (and a link warning for each); nothing here uses async jobs.
build_openssl() {
    local v b
    v="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value openssl version)"
    need openssl "$STAGING/lib/libcrypto.a" || return 0
    log "OpenSSL $v"
    fetch "openssl-$v.tar.gz" "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value openssl sha256)" \
        "https://github.com/openssl/openssl/releases/download/openssl-$v/openssl-$v.tar.gz"
    unpack "openssl-$v.tar.gz" "openssl-$v"
    b="$(fresh_build_dir openssl)"
    (
        cd "$b"
        # --cross-compile-prefix is prepended to gcc/ar/ranlib, so drop the full tool names; the SDK's
        # CFLAGS would replace OpenSSL's own optimisation flags
        unset CC CXX CPP AR AS LD NM RANLIB STRIP OBJCOPY OBJDUMP READELF CROSS_COMPILE CFLAGS CXXFLAGS CPPFLAGS LDFLAGS
        perl "$WORK/src/openssl-$v/Configure" linux-armv4 --cross-compile-prefix="$CROSS" \
            --prefix="$STAGING" --libdir=lib --openssldir=/etc/ssl \
            no-shared no-module no-async no-tests no-docs -fPIC
        make -j"$JOBS" build_libs
        make install_dev
    )
}

# ── Opus ────────────────────────────────────────────────────────────────────────
build_opus() {
    local v b
    v="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value opus version)"
    need opus "$STAGING/lib/libopus.a" || return 0
    log "Opus $v"
    fetch "opus-$v.tar.gz" "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value opus sha256)" \
        "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value opus url)" \
        "https://github.com/xiph/opus/releases/download/v$v/opus-$v.tar.gz"
    unpack "opus-$v.tar.gz" "opus-$v"
    b="$(fresh_build_dir opus)"
    (
        cd "$b"
        "$WORK/src/opus-$v/configure" --host="$TARGET" --prefix="$STAGING" --libdir="$STAGING/lib" \
            --enable-static --disable-shared --with-pic --disable-doc --disable-extra-programs \
            --disable-dred --disable-deep-plc --disable-osce --disable-osce-training-data
        make -j"$JOBS"
        make install
    )
}

# ── json-c ──────────────────────────────────────────────────────────────────────
build_jsonc() {
    local v
    v="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value json-c version)"
    need jsonc "$STAGING/lib/libjson-c.a" || return 0
    log "json-c $v (upstream memory fixes)"
    fetch "json-c-$v.tar.gz" "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value json-c sha256)" \
        "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value json-c url)"
    unpack "json-c-$v.tar.gz" "json-c-$v"
    "$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" apply-patches json-c "$WORK/src/json-c-$v"
    cmake_dep jsonc "$WORK/src/json-c-$v" -DBUILD_STATIC_LIBS=ON -DBUILD_TESTING=OFF -DBUILD_APPS=OFF -DDISABLE_WERROR=ON
}

# ── miniupnpc ───────────────────────────────────────────────────────────────────
build_miniupnpc() {
    local v
    v="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value miniupnpc version)"
    need miniupnpc "$STAGING/lib/libminiupnpc.a" || return 0
    log "miniupnpc $v"
    fetch "miniupnpc-$v.tar.gz" "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value miniupnpc sha256)" \
        "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value miniupnpc url)" \
        "https://distfiles.macports.org/miniupnpc/miniupnpc-$v.tar.gz" \
        "https://mse.uk.distfiles.macports.org/miniupnpc/miniupnpc-$v.tar.gz"
    unpack "miniupnpc-$v.tar.gz" "miniupnpc-$v"
    cmake_dep miniupnpc "$WORK/src/miniupnpc-$v" \
        -DUPNPC_BUILD_STATIC=ON -DUPNPC_BUILD_SHARED=OFF -DUPNPC_BUILD_TESTS=OFF -DUPNPC_BUILD_SAMPLE=OFF
}

# ── libevent ────────────────────────────────────────────────────────────────────
# holepunch.c only uses the event core; no OpenSSL glue (it would find the sysroot's 1.1).
build_libevent() {
    local v
    v="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value libevent version)"
    need libevent "$STAGING/lib/libevent.a" || return 0
    log "libevent $v"
    fetch "libevent-$v-stable.tar.gz" "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value libevent sha256)" \
        "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value libevent url)"
    unpack "libevent-$v-stable.tar.gz" "libevent-$v-stable"
    cmake_dep libevent "$WORK/src/libevent-$v-stable" \
        -DEVENT__LIBRARY_TYPE=STATIC -DEVENT__DISABLE_OPENSSL=ON -DEVENT__DISABLE_MBEDTLS=ON \
        -DEVENT__DISABLE_TESTS=ON -DEVENT__DISABLE_REGRESS=ON -DEVENT__DISABLE_SAMPLES=ON \
        -DEVENT__DISABLE_BENCHMARK=ON
}

# ── Host tools for the chiaki build ─────────────────────────────────────────────
# takion.proto is compiled by nanopb's generator on the host. grpcio-tools provides protoc, so neither a
# protoc binary nor a pip-installed nanopb (whose version could drift from the submodule) is needed.
setup_host_tools() {
    PYENV="$WORK/pyenv"
    local requirements="$ROOT/host-python-requirements.txt"
    local generator_python
    generator_python="$(command -v python3.12)" || die "CPython 3.12 required for pinned generator wheels"
    "$generator_python" -c 'import sys; assert sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12)'
    # Never adopt an older version-only venv. Every actual native build installs hash-pinned wheels.
    log "host Python venv (SHA256-locked generator wheels)"
    rm -rf "$PYENV"
    "$generator_python" -m venv "$PYENV"
    "$PYENV/bin/pip" --isolated install -q --disable-pip-version-check \
        --index-url https://pypi.org/simple --only-binary=:all: --no-deps --no-cache-dir \
        --require-hashes --report "$WORK/host-python-install.json" -r "$requirements"
    "$PYENV/bin/python3" "$ROOT/scripts/host_python_lock.py" "$requirements" "$WORK/host-python-install.json"
    "$PYENV/bin/pip" check
    "$PYENV/bin/python3" --version
    "$PYENV/bin/pip" freeze --all
    [ "$("$PYENV/bin/python3" -m grpc_tools.protoc --version)" = "libprotoc 35.1" ] || die "protoc version mismatch"
    echo "HOST_PROTOC_VERSION=35.1"
    echo "HOST_PYTHON_DEPENDENCIES=PASS"
    # nanopb's generator/protoc wrapper runs through `env python3`, so the venv must come first
    export PATH="$PYENV/bin:$PATH"
    # keep nanopb from writing its nanopb_pb2.py or __pycache__ into the submodule
    export NANOPB_PB2_TEMP_DIR="$WORK/nanopb-pb2" PYTHONDONTWRITEBYTECODE=1
    mkdir -p "$NANOPB_PB2_TEMP_DIR"

    # pkg-config limited to the staging tree; the toolchain file sets PKG_CONFIG_SYSROOT_DIR, which would
    # prefix the sysroot to our absolute staging paths
    cat > "$WORK/bin/pkg-config" <<EOF
#!/bin/sh
unset PKG_CONFIG_SYSROOT_DIR PKG_CONFIG_PATH
PKG_CONFIG_LIBDIR="$STAGING/lib/pkgconfig" exec "$HOST_PKG_CONFIG" "\$@"
EOF
    chmod +x "$WORK/bin/pkg-config"
    export PKG_CONFIG="$WORK/bin/pkg-config"
}

# ── chiaki-ng source tree (patched copy) ────────────────────────────────────────
# The submodule stays pristine: the build reads a copy of chiaki-ng's CMake + lib/ with the
# third-party submodules symlinked in. Patched files are only rewritten when their content changes.
CHIAKI_SRC="$WORK/chiaki-src"
CURL_VERSION="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value curl version)"
CURL_SOURCE="$WORK/src/curl-$CURL_VERSION"
CURL_SHA256="$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value curl sha256)"

patch_copy() { # relpath perl-substitution grep-pattern why
    local rel="$1" expr="$2" pattern="$3" why="$4" dst="$CHIAKI_SRC/$1"
    if grep -q -- "$pattern" "$CHIAKI_NG/$rel"; then
        perl -pe "$expr" "$CHIAKI_NG/$rel" > "$dst.tmp"
        ! grep -q -- "$pattern" "$dst.tmp" || die "patch for $rel did not apply"
        echo "-- patch $rel: $why"
    else
        cp "$CHIAKI_NG/$rel" "$dst.tmp"
        echo "-- patch $rel: not needed (pattern gone upstream)"
    fi
    if cmp -s "$dst.tmp" "$dst"; then rm "$dst.tmp"; else mv "$dst.tmp" "$dst"; fi
}

sync_chiaki_src() {
    local d f
    for f in nanopb/CMakeLists.txt jerasure/src/jerasure.c gf-complete/src/gf.c; do
        if [ ! -f "$CHIAKI_NG/third-party/$f" ]; then
            git -C "$CHIAKI_NG" submodule update --init \
                third-party/gf-complete third-party/jerasure third-party/nanopb
            break
        fi
    done
    mkdir -p "$CHIAKI_SRC/third-party"
    rsync -a "$CHIAKI_NG/CMakeLists.txt" "$CHIAKI_SRC/CMakeLists.txt"
    rsync -a --delete "$CHIAKI_NG/cmake/" "$CHIAKI_SRC/cmake/"
    rsync -a "$CHIAKI_NG/third-party/CMakeLists.txt" "$CHIAKI_SRC/third-party/CMakeLists.txt"
    fetch "curl-$CURL_VERSION.tar.xz" "$CURL_SHA256" \
        "$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value curl url)"
    unpack "curl-$CURL_VERSION.tar.xz" "curl-$CURL_VERSION"
    ln -sfn "$CURL_SOURCE" "$CHIAKI_SRC/third-party/curl"
    for d in gf-complete jerasure nanopb; do
        ln -sfn "$CHIAKI_NG/third-party/$d" "$CHIAKI_SRC/third-party/$d"
    done
    rsync -a --delete --exclude=/src/thread.c --exclude=/src/common.c "$CHIAKI_NG/lib/" "$CHIAKI_SRC/lib/"

    "$HOST_PYTHON" "$ROOT/scripts/harden_chiaki_tls.py" "$CHIAKI_NG" "$CHIAKI_SRC"

    # The SDK sysroot is glibc 2.12 (the floor for every binary built with it). It has neither
    # pthread_clockjoin_np (2.31) nor aligned_alloc (2.16). pthread_timedjoin_np takes a CLOCK_REALTIME
    # deadline, so the deadline is recomputed on that clock (set_timeout() uses CLOCK_MONOTONIC).
    # Each replacement stays on one line so line numbers match upstream.
    # shellcheck disable=SC2016
    patch_copy lib/src/thread.c \
        's/^(\s*)int r = pthread_clockjoin_np\(thread->thread, retval, CLOCK_MONOTONIC, &timeout\);/${1}clock_gettime(CLOCK_REALTIME, &timeout); timeout.tv_sec += timeout_ms \/ 1000; timeout.tv_nsec += (long)(timeout_ms % 1000) * 1000000; if(timeout.tv_nsec >= 1000000000) { timeout.tv_sec++; timeout.tv_nsec -= 1000000000; } int r = pthread_timedjoin_np(thread->thread, retval, &timeout); \/* webOS: glibc 2.12 *\//' \
        'pthread_clockjoin_np(' 'pthread_clockjoin_np -> pthread_timedjoin_np (CLOCK_REALTIME deadline)'
    # shellcheck disable=SC2016
    patch_copy lib/src/common.c \
        's/^(\s*)return aligned_alloc\(alignment, size\);/${1}{ void *r; return posix_memalign(&r, alignment, size) == 0 ? r : NULL; } \/* webOS: glibc 2.12 *\//' \
        'return aligned_alloc(' 'aligned_alloc -> posix_memalign'
}

# ── libchiaki (+ chiaki-ng's curl, jerasure, gf-complete, nanopb) ───────────────
CHIAKI_BUILD="$WORK/build/chiaki"

build_chiaki() {
    log "libchiaki (chiaki-ng $(git -C "$CHIAKI_NG" rev-parse --short HEAD))"
    sync_chiaki_src
    if rebuild_requested chiaki || [ ! -f "$CHIAKI_BUILD/curl-source.sha256" ] ||
        [ "$(cat "$CHIAKI_BUILD/curl-source.sha256")" != "$CURL_SHA256" ]; then
        rm -rf "$CHIAKI_BUILD"
    fi
    # curl: chiaki-ng builds it HTTP(S)/WS(S)-only with WebSockets (holepunch.c uses curl_ws_*); every
    # optional dependency is off so nothing is picked up from the sysroot. The TV's CA bundle/path are
    # compiled in (CURLINFO_CAINFO/CAPATH): libchiaki's AIA chain recovery loads the trust store from
    # CURLINFO_CAINFO, so an empty default fails the PSN push-notification websocket closed.
    cmake -S "$CHIAKI_SRC" -B "$CHIAKI_BUILD" "${CMAKE_COMMON[@]}" \
        -DCMAKE_FIND_ROOT_PATH="$STAGING;$SYSROOT" \
        -DCMAKE_PREFIX_PATH="$STAGING" \
        -DPKG_CONFIG_EXECUTABLE="$WORK/bin/pkg-config" \
        -DPYTHON_EXECUTABLE="$PYENV/bin/python3" -DPython_EXECUTABLE="$PYENV/bin/python3" \
        -DPROTOC="$CHIAKI_SRC/third-party/nanopb/generator/protoc" \
        -DOPENSSL_ROOT_DIR="$STAGING" -DOPENSSL_USE_STATIC_LIBS=TRUE \
        -DOPENSSL_INCLUDE_DIR="$STAGING/include" \
        -DOPENSSL_CRYPTO_LIBRARY="$STAGING/lib/libcrypto.a" \
        -DOPENSSL_SSL_LIBRARY="$STAGING/lib/libssl.a" \
        -DOpus_INCLUDE_DIRS="$STAGING/include" -DOpus_LIBRARIES="$STAGING/lib/libopus.a" \
        -DCHIAKI_ENABLE_GUI=OFF -DCHIAKI_ENABLE_CLI=OFF -DCHIAKI_ENABLE_TESTS=OFF \
        -DCHIAKI_ENABLE_FFMPEG_DECODER=OFF -DCHIAKI_ENABLE_PI_DECODER=OFF -DCHIAKI_ENABLE_SPEEX=OFF \
        -DCHIAKI_ENABLE_SETSU=OFF -DCHIAKI_ENABLE_STEAMDECK_NATIVE=OFF -DCHIAKI_ENABLE_ANDROID=OFF \
        -DCHIAKI_ENABLE_BOREALIS=OFF -DCHIAKI_ENABLE_STEAM_SHORTCUT=OFF -DCHIAKI_ENABLE_RUDP=ON \
        -DCHIAKI_LIB_ENABLE_MBEDTLS=OFF -DCHIAKI_LIB_ENABLE_OPUS=ON \
        -DCHIAKI_USE_SYSTEM_JERASURE=OFF -DCHIAKI_USE_SYSTEM_NANOPB=OFF -DCHIAKI_USE_SYSTEM_CURL=OFF \
        -Dnanopb_BUILD_GENERATOR=OFF \
        -DBUILD_CURL_EXE=OFF -DBUILD_STATIC_LIBS=ON -DBUILD_TESTING=OFF \
        -DHTTP_ONLY=ON -DENABLE_WEBSOCKETS=ON -DCURL_USE_OPENSSL=ON \
        -DCURL_ZLIB=OFF -DCURL_BROTLI=OFF -DCURL_ZSTD=OFF -DUSE_NGHTTP2=OFF -DUSE_LIBIDN2=OFF \
        -DCURL_USE_LIBPSL=OFF -DCURL_USE_LIBSSH2=OFF -DCURL_USE_LIBSSH=OFF -DCURL_USE_GSSAPI=OFF \
        -DENABLE_ARES=OFF -DCURL_DISABLE_LDAP=ON -DCURL_USE_PKGCONFIG=OFF \
        -DCURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt -DCURL_CA_PATH=/etc/ssl/certs -DCURL_CA_FALLBACK=ON \
        -DBUILD_LIBCURL_DOCS=OFF -DBUILD_MISC_DOCS=OFF -DENABLE_CURL_MANUAL=OFF -DPICKY_COMPILER=OFF
    cmake --build "$CHIAKI_BUILD" -j"$JOBS" --target chiaki-lib jerasure gf_complete protobuf-nanopb-static libcurl_static
    printf '%s\n' "$CURL_SHA256" > "$CHIAKI_BUILD/curl-source.sha256"
}

# ── Staging install for chiaki + its in-tree deps ───────────────────────────────
stage_archive() { # file-name-in-build-tree
    local f
    f="$(find "$CHIAKI_BUILD" -name "$1" -type f | head -1)"
    [ -n "$f" ] || die "$1 not found in $CHIAKI_BUILD"
    rsync -a "$f" "$STAGING/lib/$1"
}

stage_chiaki() {
    log "staging"
    # rsync keeps mtimes, so an unchanged header does not trigger app rebuilds
    rsync -a --delete --exclude=/config.h "$CHIAKI_SRC/lib/include/chiaki/" "$STAGING/include/chiaki/"
    # the checked-in lib/include/chiaki/config.h is stale; the configured one is authoritative
    rsync -a "$CHIAKI_BUILD/lib/include/chiaki/config.h" "$STAGING/include/chiaki/config.h"
    # curl headers too, for app-side HTTPS (the PSN token exchange) against the same libcurl
    mkdir -p "$STAGING/include/curl"
    rsync -a --delete --include='*.h' --exclude='*' "$CURL_SOURCE/include/curl/" "$STAGING/include/curl/"
    for a in libchiaki.a libcurl.a libjerasure.a libgf_complete.a libprotobuf-nanopb.a; do
        stage_archive "$a"
    done
    # @STAGING@ keeps the link line relocatable: CMake expands it to wherever the staging tree
    # actually is, so a cached tree (CI) or a moved checkout still links.
    { printf '%s ' "${LINK_ARCHIVES[@]/#/@STAGING@/lib/}"; echo "${LINK_SYSLIBS[*]}"; } > "$STAGING/link.txt"
}

# Static link order: dependents before their dependencies
LINK_ARCHIVES=(
    libchiaki.a libcurl.a libjerasure.a libgf_complete.a libprotobuf-nanopb.a
    libjson-c.a libminiupnpc.a libevent.a libopus.a libssl.a libcrypto.a
)
# glibc 2.12: clock_gettime lives in librt
LINK_SYSLIBS=(-lpthread -ldl -lrt -lm)

# ── Verification ────────────────────────────────────────────────────────────────
verify() {
    local t="$WORK/linktest" a archives=()
    log "link test"
    for a in "${LINK_ARCHIVES[@]}"; do
        [ -f "$STAGING/lib/$a" ] || die "missing $STAGING/lib/$a"
        archives+=("$STAGING/lib/$a")
    done
    mkdir -p "$t"
    cat > "$t/linktest.c" <<'EOF'
/* out/chiaki-lib-build/linktest/linktest.c - proves libchiaki links for the TV */
#include <chiaki/discovery.h>
#include <chiaki/regist.h>
#include <chiaki/session.h>

#include <stdio.h>

int main(void)
{
    void *volatile syms[] = {
        (void *)chiaki_regist_start, (void *)chiaki_session_start, (void *)chiaki_discovery_wakeup,
    };
    for (size_t i = 0; i < sizeof(syms) / sizeof(syms[0]); i++)
        printf("%p\n", syms[i]);
    printf("%s\n", chiaki_error_string(CHIAKI_ERR_SUCCESS));
    return 0;
}
EOF
    # the app's flags: gnu11, -Wall -Wextra, no warnings
    "${CROSS}gcc" -std=gnu11 -Wall -Wextra -Werror -O2 -I"$STAGING/include" \
        "$t/linktest.c" -o "$t/linktest" "${archives[@]}" "${LINK_SYSLIBS[@]}"
    # every object in libchiaki must resolve against the sysroot glibc, not only what the test pulls in
    "${CROSS}gcc" -O2 -I"$STAGING/include" "$t/linktest.c" -o "$t/linktest-whole" \
        -Wl,--whole-archive "${archives[0]}" -Wl,--no-whole-archive "${archives[@]:1}" "${LINK_SYSLIBS[@]}"

    file "$t/linktest" | grep -q 'ELF 32-bit LSB.*ARM' || die "linktest is not an ARM ELF"
    if "${CROSS}readelf" -d "$t/linktest-whole" | grep NEEDED | grep -E 'libssl|libcrypto|libcurl|json-c|opus|event'; then
        die "linktest needs a shared library that must be static"
    fi
    echo "-- linktest: $(file -b "$t/linktest" | cut -d, -f1-2)"
    echo "-- NEEDED: $("${CROSS}readelf" -d "$t/linktest-whole" | sed -n 's/.*Shared library: \[\(.*\)\]/\1/p' | tr '\n' ' ')"
    echo "-- newest glibc symbol version: $("${CROSS}objdump" -T "$t/linktest-whole" | grep -o 'GLIBC_[0-9.]*' | sort -t. -k2,2n -k3,3n -u | tail -1)"
}

# every statically linked component's license, for the .ipk (CMakeLists.txt installs licenses/)
stage_licenses() {
    local dir="$STAGING/licenses"
    mkdir -p "$dir"
    lic() { # name candidate-files...
        local name="$1" f
        shift
        for f in "$@"; do
            if [ -f "$f" ]; then cp "$f" "$dir/$name.txt"; return 0; fi
        done
        die "no license file for $name"
    }
    lic chiaki-ng "$CHIAKI_NG/COPYING"
    lic openssl "$WORK/src/openssl-$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value openssl version)/LICENSE.txt"
    lic opus "$WORK/src/opus-$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value opus version)/COPYING"
    lic json-c "$WORK/src/json-c-$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value json-c version)/COPYING"
    lic miniupnpc "$WORK/src/miniupnpc-$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value miniupnpc version)/LICENSE"
    lic libevent "$WORK/src/libevent-$("$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" value libevent version)-stable/LICENSE"
    lic curl "$CURL_SOURCE/COPYING"
    lic nanopb "$CHIAKI_NG/third-party/nanopb/LICENSE.txt"
    lic jerasure "$CHIAKI_NG/third-party/jerasure/COPYING"
    lic gf-complete "$CHIAKI_NG/third-party/gf-complete/COPYING"
    echo "-- licenses: $(find "$dir" -name '*.txt' | wc -l | tr -d ' ') in $dir"
}

# Refuse to reuse a pre-lock or mismatched local staging tree.
if [ -f "$STAGING/lib/libcrypto.a" ] && ! "$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" check-stage; then
    log "native receipt absent or changed; rebuilding all static dependencies"
    REBUILD=1
fi

build_openssl
build_opus
build_jsonc
build_miniupnpc
build_libevent
setup_host_tools
build_chiaki
stage_chiaki
stage_licenses
# Canonicalize envelope metadata of the exact static archives before verification/linking.
archives=()
for a in "${LINK_ARCHIVES[@]}"; do archives+=("$STAGING/lib/$a"); done
"$HOST_PYTHON" "$ROOT/scripts/reproducible_archives.py" static "${archives[@]}"
verify
"$HOST_PYTHON" "$ROOT/scripts/native_dependencies.py" record-stage

log "done in $((SECONDS - START))s"
echo "include: -I$STAGING/include"
echo "link:    $(cat "$STAGING/link.txt")"
