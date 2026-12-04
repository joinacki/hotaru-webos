"""Exact source identities, deterministic transforms and fail-closed policy."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("hardening", ROOT / "scripts/harden_chiaki_tls.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source, target = root / "source", root / "target"
    for name in h.BLOBS:
        for directory in (source, target):
            dest = directory / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "chiaki-ng" / name, dest)
    h.apply(source, target)
    first = {name: (target / name).read_bytes() for name in h.BLOBS}
    h.apply(source, target)
    assert first == {name: (target / name).read_bytes() for name in h.BLOBS}
    transport = first["lib/src/remote/holepunch.c"].decode()
    assert transport.count("hotaru_secure_perform(curl, false)") == 11
    assert transport.count("hotaru_secure_perform(curl, true)") == 1
    assert transport.count("curl_easy_perform(curl)") == 1
    for name in h.BLOBS:
        assert h.source_blob((source / name).read_bytes()) == h.BLOBS[name]
    changed = source / next(iter(h.BLOBS))
    changed.write_bytes(changed.read_bytes() + b"\n")
    try:
        h.apply(source, target)
    except ValueError:
        pass
    else:
        raise AssertionError("modified upstream accepted")
    assert first == {name: (target / name).read_bytes() for name in h.BLOBS}
    # Compile and exercise the exact injected function with an instrumented
    # libcurl ABI double. Every policy setopt failure must prevent transfer.
    code = r'''
#include <stdbool.h>
#include <assert.h>
#include <string.h>
#include <curl/curl.h>
#undef curl_easy_setopt
static int call_count, fail_at, transfers, protocols;
static bool ws;
static CURLcode fake_setopt(CURL *curl, CURLoption option, ...)
{
    (void)curl;
    call_count++;
    if(option == CURLOPT_PROTOCOLS_STR || option == CURLOPT_REDIR_PROTOCOLS_STR) protocols++;
    return call_count == fail_at ? CURLE_UNKNOWN_OPTION : CURLE_OK;
}
static CURLcode fake_perform(CURL *curl) { (void)curl; transfers++; return CURLE_OK; }
#define curl_easy_setopt fake_setopt
#define curl_easy_perform fake_perform
''' + h.POLICY + r'''
int main(void)
{
    for(int w = 0; w <= 1; w++) {
        ws = w;
        call_count = fail_at = transfers = protocols = 0;
        assert(hotaru_secure_perform(NULL, ws) == CURLE_OK);
        assert(transfers == 1 && protocols == 2 && call_count == 9);
        for(int i = 1; i <= 9; i++) {
            call_count = transfers = protocols = 0;
            fail_at = i;
            assert(hotaru_secure_perform(NULL, ws) == CURLE_FAILED_INIT);
            assert(transfers == 0 && call_count == i);
        }
    }
    return 0;
}
'''
    # Runner's libcurl headers are supplied by libcurl4-openssl-dev below in CI.
    c, binary = root / "policy.c", root / "policy"
    c.write_text(code)
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", str(c), "-o", str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
print("CHIAKI_TLS_PATCH_REGRESSION=PASS")
