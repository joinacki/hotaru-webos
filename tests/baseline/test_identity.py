"""Run the actual config implementation against a synthetic original app HOME."""
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
VALIDATOR = ROOT / "tests/baseline/validate_ipk.py"
APP_ID = "com.joinacki.hotaru.enhanced"
DRIVER = r'''
#include "config/config.h"
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv) {
    if (argc != 3 || strcmp(config_path(), argv[1])) return 1;
    if (!strcmp(argv[2], "write")) {
        if (config_load() || config_psn_count() || config_host_count()) return 2;
        config_get()->input.rumble = false;
        return config_save() ? 0 : 3;
    }
    return config_load() && !config_get()->input.rumble &&
           !config_psn_count() && !config_host_count() ? 0 : 4;
}
'''


def tar_bytes(files, *, payload=False, overrides=None):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as archive:
        for name, value in files.items():
            item = tarfile.TarInfo(name)
            item.size = len(value)
            item.mode = 0o755 if payload and name.endswith("/hotaru-enhanced") else 0o644
            item.uid, item.gid = 0, 5000 if payload else 0
            if overrides and name in overrides:
                for key, val in overrides[name].items():
                    setattr(item, key, val)
            archive.addfile(item, io.BytesIO(value) if item.isfile() else None)
    return stream.getvalue()


def package(app_id=APP_ID, extra=False, original_binary=False, mismatch=False, foreign_metadata=False, service=False,
            extra_permission=False, unsafe_mode=False, unsafe_owner=False, directory_mode=None,
            extra_outer=False, foreign_directory=False):
    prefix = "usr/palm/applications/" + app_id + "/"
    elf = bytearray(52)
    elf[:6] = b"\x7fELF\x01\x01"
    struct.pack_into("<HH", elf, 16, 2, 40)
    for value in (APP_ID, "/tmp/hotaru-enhanced.log", "/tmp/hotaru-enhanced-probe",
                  "/tmp/hotaru-enhanced", "hotaru-enhanced.conf", "conf-enhanced",
                  "joinacki/hotaru-webos"):
        elf.extend(value.encode() + b"\x00")
    if original_binary:
        elf.extend(b"com.renjfk.hotaru\x00")
    data = {
        prefix + "appinfo.json": json.dumps({"id": app_id, "version": "0.3.2" if mismatch else "0.3.1",
                                             "main": "hotaru-enhanced", "title": "Hotaru Enhanced",
                                             "requiredPermissions": ["network.http", "network.https"] +
                                             (["unexpected.permission"] if extra_permission else [])}).encode(),
        prefix + "hotaru-enhanced": bytes(elf),
        "usr/palm/packages/" + app_id + "/packageinfo.json": json.dumps({
            "id": app_id, "app": "com.renjfk.hotaru" if foreign_metadata else app_id,
            "version": "0.3.1", "services": ["com.example.service"] if service else []}).encode(),
    }
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "licenses/chiaki-ng.txt", "licenses/openssl.txt",
                 "licenses/curl.txt", "licenses/lvgl.txt", "licenses/punktfunk-MIT.txt",
                 "licenses/lodepng.txt", "licenses/qrcodegen.txt", "licenses/OFL-1.1.txt",
                 "licenses/json-c.txt", "licenses/opus.txt", "licenses/libevent.txt", "licenses/miniupnpc.txt",
                 "licenses/jerasure.txt", "licenses/gf-complete.txt", "licenses/nanopb.txt"):
        data[prefix + name] = b"synthetic fixture"
    if extra:
        data["usr/palm/applications/com.renjfk.hotaru/appinfo.json"] = b"{}"
    control = f"Package: {app_id}\nVersion: 0.3.1\nArchitecture: arm\n".encode()
    overrides = {}
    if unsafe_mode:
        overrides[prefix + "hotaru-enhanced"] = {"mode": 0o777}
    if unsafe_owner:
        overrides[prefix + "hotaru-enhanced"] = {"uid": 1000}
    if directory_mode is not None:
        directory = "usr/palm/applications/" + ("com.example.foreign" if foreign_directory else app_id)
        data[directory] = b""
        overrides[directory] = {"mode": directory_mode, "type": tarfile.DIRTYPE}
    outer = {"debian-binary": b"2.0\n", "control.tar.gz": tar_bytes({"control": control}),
             "data.tar.gz": tar_bytes(data, payload=True, overrides=overrides)}
    if extra_outer:
        outer["unexpected"] = b"fixture"
    return tar_bytes(outer)


def main():
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp)
        home = base / "home"
        original = home / "conf/hotaru.conf"
        original.parent.mkdir(parents=True)
        sentinel = b"version=1\ninput.rumble=1\npsn.0.online_id=original_fixture\n"
        original.write_bytes(sentinel)
        source = base / "driver.c"
        source.write_text(DRIVER)
        exe = base / "driver"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-pthread", "-I", str(ROOT / "src"),
                        str(source), str(ROOT / "src/config/config.c"), str(ROOT / "src/log.c"),
                        "-o", str(exe)], check=True)
        env = dict(os.environ, HOME=str(home))
        env.pop("HOTARU_CONFIG_DIR", None)
        target = home / "conf-enhanced/hotaru-enhanced.conf"
        for mode in ("write", "read"):
            subprocess.run([str(exe), str(target), mode], env=env, check=True)
        assert original.read_bytes() == sentinel
        assert target.stat().st_mode & 0o777 == 0o600
        assert target.parent.stat().st_mode & 0o777 == 0o700
        assert b"original_fixture" not in target.read_bytes()
        print("CONFIG_ISOLATION=PASS")
        print("ORIGINAL_CONFIG_UNCHANGED=PASS")
        print("CONFIG_PERMISSIONS=PASS")

        fixtures = [("valid", package(), True),
                    ("original", package(app_id="com.renjfk.hotaru"), False),
                    ("foreign_payload", package(extra=True), False),
                    ("original_binary", package(original_binary=True), False),
                    ("version_mismatch", package(mismatch=True), False),
                    ("foreign_metadata", package(foreign_metadata=True), False),
                    ("service_registration", package(service=True), False),
                    ("extra_permission", package(extra_permission=True), False),
                    ("unsafe_mode", package(unsafe_mode=True), False),
                    ("unsafe_owner", package(unsafe_owner=True), False),
                    ("ares_directory_gap", package(directory_mode=0o777), True),
                    ("unsafe_directory_mode", package(directory_mode=0o775), False),
                    ("foreign_directory", package(directory_mode=0o777, foreign_directory=True), False),
                    ("extra_outer", package(extra_outer=True), False)]
        for label, blob, accepted in fixtures:
            ipk = base / (label + ".ipk")
            ipk.write_bytes(blob)
            result = subprocess.run([sys.executable, str(VALIDATOR), str(ipk)], capture_output=True, text=True)
            assert (result.returncode == 0) == accepted, (label, result.stdout, result.stderr)
            print("PACKAGE_FIXTURE_" + label.upper() + "=PASS")
    print("IDENTITY_REGRESSION=PASS")


if __name__ == "__main__":
    main()
