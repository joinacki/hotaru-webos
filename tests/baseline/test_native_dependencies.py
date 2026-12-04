"""Negative tests for the native lock, cache receipt and final linker inventory."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("native_dependencies", ROOT / "scripts/native_dependencies.py")
native = importlib.util.module_from_spec(spec)
spec.loader.exec_module(native)


class NativeInventory(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        stage, build = root / "out/chiaki-lib-staging", root / "out/build"
        downloads = root / "out/chiaki-lib-build/downloads"
        for p in (stage / "lib", stage / "include/openssl", build / "CMakeFiles/hotaru.dir",
                  build / "third_party/lvgl", stage / "include/curl", stage / "include/json-c", stage / "include/event2",
                  stage / "lib/pkgconfig", stage / "include/miniupnpc", downloads, root / "scripts", root / "patches"):
            p.mkdir(parents=True)
        for p in ("native_dependencies.py", "chiaki-lib-build-webos.sh", "webos-sdk.sh", "sdk_lock.py", "host_python_lock.py", "reproducible_archives.py", "harden_chiaki_tls.py"):
            (root / "scripts" / p).write_text(p)
        for p in ("sdk-lock.json", "host-python-requirements.txt"):
            (root / p).write_text(p)
        lock = {"schema": 1, "components": [
            {"name": "openssl", "version": "3.5.10", "license": "Apache-2.0",
             "url": "https://example.invalid/openssl.tar.gz", "download": "openssl.tar.gz",
             "sha256": hashlib.sha256(b"source").hexdigest(), "archives": ["libssl.a", "libcrypto.a"]},
            {"name": "curl", "version": "8.23.0", "license": "curl",
             "url": "https://example.invalid/curl.tar.xz", "download": "curl.tar.xz",
             "sha256": hashlib.sha256(b"curl source").hexdigest(), "archives": ["libcurl.a"]},
            {"name": "json-c", "version": "0.19", "license": "MIT",
             "url": "https://example.invalid/json-c.tar.gz", "download": "json-c.tar.gz",
             "sha256": hashlib.sha256(b"json-c source").hexdigest(), "archives": ["libjson-c.a"],
             "patches": [{"path": "patches/json-c.patch", "commit": "b" * 40,
                          "sha256": hashlib.sha256(b"patch").hexdigest()}]},
            {"name": "libevent", "version": "2.1.13", "license": "BSD-3-Clause",
             "url": "https://example.invalid/libevent.tar.gz", "download": "libevent.tar.gz",
             "sha256": hashlib.sha256(b"event source").hexdigest(), "archives": ["libevent.a"]},
            {"name": "opus", "version": "1.6.1", "license": "BSD-3-Clause",
             "url": "https://example.invalid/opus.tar.gz", "download": "opus.tar.gz",
             "sha256": hashlib.sha256(b"opus source").hexdigest(), "archives": ["libopus.a"]},
            {"name": "miniupnpc", "version": "2.3.5", "api_version": 21, "license": "BSD-3-Clause",
             "url": "https://example.invalid/miniupnpc.tar.gz", "download": "miniupnpc.tar.gz",
             "sha256": hashlib.sha256(b"mini source").hexdigest(), "archives": ["libminiupnpc.a"]},
            {"name": "lvgl", "version": "8.3.11", "license": "MIT", "path": "third_party/lvgl",
             "commit": "a" * 40, "archives": ["liblvgl.a"]}]}
        (root / "native-dependencies.lock.json").write_text(json.dumps(lock))
        (downloads / "openssl.tar.gz").write_bytes(b"source")
        (downloads / "curl.tar.xz").write_bytes(b"curl source")
        (stage / "include/curl/curlver.h").write_text('#define LIBCURL_VERSION "8.23.0"\n')
        (downloads / "json-c.tar.gz").write_bytes(b"json-c source")
        (root / "patches/json-c.patch").write_bytes(b"patch")
        (stage / "include/json-c/json_c_version.h").write_text('#define JSON_C_VERSION "0.19"\n')
        (downloads / "libevent.tar.gz").write_bytes(b"event source")
        (stage / "include/event2/event-config.h").write_text('#define EVENT__VERSION "2.1.13-stable"\n')
        (downloads / "opus.tar.gz").write_bytes(b"opus source")
        (stage / "lib/pkgconfig/opus.pc").write_text("Version: 1.6.1\n")
        (downloads / "miniupnpc.tar.gz").write_bytes(b"mini source")
        (stage / "include/miniupnpc/miniupnpc.h").write_text(
            '#define MINIUPNPC_VERSION "2.3.5"\n#define MINIUPNPC_API_VERSION 21\n')
        for a in ("libssl.a", "libcrypto.a", "libcurl.a", "libjson-c.a", "libevent.a", "libopus.a", "libminiupnpc.a"):
            (stage / "lib" / a).write_bytes(b"!<arch>\nexample")
        (stage / "include/openssl/opensslv.h").write_text(
            "# define OPENSSL_VERSION_MAJOR 3\n# define OPENSSL_VERSION_MINOR 5\n# define OPENSSL_VERSION_PATCH 10\n")
        (stage / "link.txt").write_text("@STAGING@/lib/libssl.a @STAGING@/lib/libcrypto.a @STAGING@/lib/libcurl.a @STAGING@/lib/libjson-c.a @STAGING@/lib/libevent.a @STAGING@/lib/libopus.a @STAGING@/lib/libminiupnpc.a -lm")
        (build / "third_party/lvgl/liblvgl.a").write_bytes(b"!<arch>\nlvgl")
        (build / "hotaru-enhanced").write_bytes(b"binary")
        (root / "appinfo.json").write_text('{"id":"com.joinacki.hotaru.enhanced","version":"0.3.99"}')
        self.link = build / "CMakeFiles/hotaru.dir/link.txt"
        self.link.write_text(f"cc {stage}/lib/libssl.a {stage}/lib/libcrypto.a {stage}/lib/libcurl.a {stage}/lib/libjson-c.a {stage}/lib/libevent.a {stage}/lib/libopus.a {stage}/lib/libminiupnpc.a third_party/lvgl/liblvgl.a -lm")
        self.ipk = root / "dist.ipk"
        self.ipk.write_bytes(b"ipk")
        self.root, self.stage, self.downloads = root, stage, downloads
        p = patch.multiple(native, ROOT=root, LOCK_PATH=root / "native-dependencies.lock.json", STAGE=stage,
                           DOWNLOADS=downloads, BUILD=build, RECEIPT=stage / "native-receipt.json")
        p.start()
        self.addCleanup(p.stop)
        g = patch.object(native, "git", side_effect=lambda path, *args: "a" * 40 if args[0] == "rev-parse" else "")
        g.start()
        self.addCleanup(g.stop)

    def test_inventory(self):
        native.record_stage()
        native.sbom(self.ipk)
        b = json.loads((self.root / "dist/native-sbom.cdx.json").read_text())
        self.assertEqual(len(b["components"]), 7)
        mini = next(c for c in b["components"] if c["name"] == "miniupnpc")
        self.assertEqual(mini["version"], "2.3.5")
        opus = next(c for c in b["components"] if c["name"] == "opus")
        self.assertEqual(opus["version"], "1.6.1")
        event = next(c for c in b["components"] if c["name"] == "libevent")
        self.assertEqual(event["version"], "2.1.13")
        jsonc = next(c for c in b["components"] if c["name"] == "json-c")
        self.assertIn({"name": "hotaru:patch:" + "b" * 40 + ":sha256",
                       "value": hashlib.sha256(b"patch").hexdigest()}, jsonc["properties"])
        curl = next(c for c in b["components"] if c["name"] == "curl")
        self.assertEqual(curl["version"], "8.23.0")
        self.assertTrue(any(p["name"] == "hotaru:source:sha256" for p in curl["properties"]))
        self.assertEqual(b["metadata"]["component"]["version"], "0.3.99")
        self.assertEqual(b["metadata"]["properties"][0]["value"], native.digest(self.ipk))

    def test_modified_archive(self):
        native.record_stage()
        (self.stage / "lib/libssl.a").write_bytes(b"changed archive")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            native.check_stage()

    def test_modified_lock(self):
        native.record_stage()
        native.LOCK_PATH.write_text(native.LOCK_PATH.read_text() + "\n")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            native.check_stage()

    def test_bad_source_hash(self):
        (self.downloads / "openssl.tar.gz").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "source checksum"):
            native.record_stage()

    def test_wrong_header(self):
        header = self.stage / "include/openssl/opensslv.h"
        header.write_text(header.read_text().replace("PATCH 10", "PATCH 9"))
        with self.assertRaisesRegex(ValueError, "header version mismatch"):
            native.record_stage()

    def test_wrong_curl_header(self):
        (self.stage / "include/curl/curlver.h").write_text('#define LIBCURL_VERSION "8.11.1"\n')
        with self.assertRaisesRegex(ValueError, "curl staged header version mismatch"):
            native.record_stage()

    def test_bad_curl_source_hash(self):
        (self.downloads / "curl.tar.xz").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "curl: source checksum mismatch"):
            native.record_stage()

    def test_wrong_jsonc_header(self):
        (self.stage / "include/json-c/json_c_version.h").write_text('#define JSON_C_VERSION "0.17"\n')
        with self.assertRaisesRegex(ValueError, "json-c staged header version mismatch"):
            native.record_stage()

    def test_modified_jsonc_patch(self):
        native.record_stage()
        (self.root / "patches/json-c.patch").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "json-c: patch checksum mismatch"):
            native.check_stage()

    def test_wrong_libevent_header(self):
        (self.stage / "include/event2/event-config.h").write_text('#define EVENT__VERSION "2.1.12-stable"\n')
        with self.assertRaisesRegex(ValueError, "libevent staged header version mismatch"):
            native.record_stage()

    def test_bad_libevent_source_hash(self):
        (self.downloads / "libevent.tar.gz").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "libevent: source checksum mismatch"):
            native.record_stage()

    def test_wrong_opus_version(self):
        (self.stage / "lib/pkgconfig/opus.pc").write_text("Version: 1.4\n")
        with self.assertRaisesRegex(ValueError, "opus staged package version mismatch"):
            native.record_stage()

    def test_bad_opus_source_hash(self):
        (self.downloads / "opus.tar.gz").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "opus: source checksum mismatch"):
            native.record_stage()

    def test_wrong_miniupnpc_version(self):
        header = self.stage / "include/miniupnpc/miniupnpc.h"
        header.write_text(header.read_text().replace("2.3.5", "2.2.7"))
        with self.assertRaisesRegex(ValueError, "miniupnpc staged header version mismatch"):
            native.record_stage()

    def test_wrong_miniupnpc_api(self):
        header = self.stage / "include/miniupnpc/miniupnpc.h"
        header.write_text(header.read_text().replace("VERSION 21", "VERSION 17"))
        with self.assertRaisesRegex(ValueError, "miniupnpc staged API version mismatch"):
            native.record_stage()

    def test_bad_miniupnpc_source_hash(self):
        (self.downloads / "miniupnpc.tar.gz").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "miniupnpc: source checksum mismatch"):
            native.record_stage()

    def test_changed_sdk_lock(self):
        native.record_stage()
        (self.root / "sdk-lock.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            native.check_stage()

    def test_changed_host_python_lock(self):
        native.record_stage()
        (self.root / "host-python-requirements.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            native.check_stage()

    def test_unknown_link_archive(self):
        native.record_stage()
        self.link.write_text(self.link.read_text() + " libunexpected.a")
        with self.assertRaisesRegex(ValueError, "final link archives"):
            native.sbom(self.ipk)

    def test_wrong_lvgl_commit(self):
        native.record_stage()
        with patch.object(native, "git", return_value="b" * 40):
            with self.assertRaisesRegex(ValueError, "unexpected source commit"):
                native.sbom(self.ipk)


if __name__ == "__main__":
    unittest.main()
