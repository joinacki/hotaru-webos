"""Build the exact patched json-c source in Release and exercise its real static archive."""
import json
from pathlib import Path
import subprocess
import tempfile
import hashlib
import os

ROOT = Path(__file__).resolve().parents[2]
LOCK = json.loads((ROOT / "native-dependencies.lock.json").read_text())
COMP = next(c for c in LOCK["components"] if c["name"] == "json-c")

TEST = r'''
#include <json.h>
#include <stdio.h>
#include <stdlib.h>

static int deleted;
static void destructor(struct json_object *obj, void *userdata)
{
    (void)obj;
    free(userdata);
    ++deleted;
}

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); return 1; } } while (0)

int main(void)
{
    CHECK(json_object_put(json_object_new_object()) == 1);
    CHECK(json_object_put(json_object_new_array()) == 1);
    CHECK(json_object_put(json_object_new_int(42)) == 1);
    for (int i = 0; i < 1000; ++i) {
        struct json_object *root = json_object_new_object();
        struct json_object *array = json_object_new_array();
        struct json_object *child = json_object_new_object();
        void *userdata = malloc(32);
        CHECK(root && array && child && userdata);
        json_object_set_userdata(child, userdata, destructor);
        CHECK(json_object_object_add(child, "value", json_object_new_string("test")) == 0);
        CHECK(json_object_array_add(array, child) == 0);
        CHECK(json_object_object_add(root, "array", array) == 0);
        json_object_get(root);
        CHECK(json_object_put(root) == 0);
        CHECK(deleted == i);
        CHECK(json_object_put(root) == 1);
        CHECK(deleted == i + 1);
    }
    puts("JSONC_RELEASE_MEMORY=PASS");
    return 0;
}
'''

def run(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


with tempfile.TemporaryDirectory(prefix="hotaru-jsonc-") as tmp:
    root = Path(tmp)
    archive = root / COMP["download"]
    run("curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
        "--proto", "=https", "--proto-redir", "=https", "--output", str(archive), COMP["url"])
    if hashlib.sha256(archive.read_bytes()).hexdigest() != COMP["sha256"]:
        raise RuntimeError("json-c archive checksum mismatch")
    run("tar", "-xzf", str(archive), "-C", str(root))
    src = root / ("json-c-" + COMP["version"])
    run("python3", str(ROOT / "scripts/native_dependencies.py"), "apply-patches", "json-c", str(src))
    build = root / "build"
    run("cmake", "-S", str(src), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
        "-DBUILD_SHARED_LIBS=OFF", "-DBUILD_STATIC_LIBS=ON", "-DBUILD_TESTING=OFF",
        "-DBUILD_APPS=OFF", "-DDISABLE_WERROR=ON", "-DCMAKE_C_FLAGS=-fsanitize=address -fno-omit-frame-pointer",
        "-DCMAKE_EXE_LINKER_FLAGS=-fsanitize=address -no-pie")
    run("cmake", "--build", str(build), "--parallel", "2")
    test = root / "regression.c"
    test.write_text(TEST)
    binary = root / "regression"
    run("cc", "-O2", "-DNDEBUG", "-fsanitize=address", "-fno-omit-frame-pointer", "-no-pie",
        "-I" + str(src), "-I" + str(build), str(test), str(build / "libjson-c.a"),
        "-lm", "-o", str(binary))
    run(str(binary), env={**os.environ, "ASAN_OPTIONS": "detect_leaks=1:halt_on_error=1"})
