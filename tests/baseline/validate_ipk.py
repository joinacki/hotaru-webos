"""Inspect IPK without extracting to disk. Presence checks are not a license audit."""
import io
import json
import re
from pathlib import Path, PurePosixPath
import struct
import sys
import tarfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def tar_members(raw, *, policy=None):
    files = {}
    seen = set()
    writable_dirs = []
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as archive:
        for entry in archive:
            path = PurePosixPath(entry.name)
            require(not path.is_absolute() and ".." not in path.parts, "unsafe path")
            require(not entry.mode & 0o7000, "privileged file")
            require(entry.isfile() or entry.isdir(), "unexpected member type")
            name = str(path)
            require(name not in seen, "duplicate member")
            seen.add(name)
            if policy == "control":
                require(entry.isfile() and name == "control" and entry.uid == 0 and entry.gid == 0
                        and entry.mode & 0o777 == 0o644, "unsafe control member")
            elif policy == "data":
                app = "usr/palm/applications/com.joinacki.hotaru.enhanced"
                package = "usr/palm/packages/com.joinacki.hotaru.enhanced"
                require(entry.uid == 0 and entry.gid == 5000, "unexpected payload owner")
                if entry.isdir():
                    ancestors = {str(p) for base in (PurePosixPath(app), PurePosixPath(package))
                                 for p in (base, *base.parents)}
                    require(name in ancestors - {"."} or name.startswith(app + "/"), "unexpected directory")
                    # ares v0.7.0 deliberately emits 0777 dirs; installed LG jail
                    # ownership/modes and writable HOME are not yet verified.
                    if entry.mode & 0o022:
                        require(entry.mode & 0o777 == 0o777, "unexpected writable directory mode")
                        writable_dirs.append(name)
                    else:
                        require(entry.mode & 0o777 == 0o755, "unexpected directory mode")
                else:
                    require(name.startswith(app + "/") or name == package + "/packageinfo.json",
                            "unexpected payload path")
                    expected = 0o755 if name == app + "/hotaru-enhanced" else 0o644
                    require(entry.mode & 0o777 == expected, "unsafe payload file mode: " + name)
            if entry.isfile():
                name = str(path)
                require(name not in files, "duplicate member")
                files[name] = archive.extractfile(entry).read()
    if policy == "data":
        print("IPK_WRITABLE_DIRECTORIES=" + str(len(writable_dirs)))
        for name in sorted(writable_dirs):
            print("  ares-directory-mode-gap: " + name)
        print("IPK_DIRECTORY_SECURITY=" + ("HARDWARE_REVIEW_REQUIRED" if writable_dirs else "NO_WRITABLE_DIRS_IN_ARCHIVE"))
        print("IPK_FILE_PERMISSION_POLICY=PASS")
    return files


def outer_members(raw):
    if not raw.startswith(b"!<arch>\n"):
        return tar_members(raw)
    files = {}
    pos = 8
    while pos < len(raw):
        header = raw[pos:pos + 60]
        require(len(header) == 60 and header[58:60] == b"`\n", "invalid ar header")
        name = header[:16].decode("ascii").strip().rstrip("/")
        size = int(header[48:58].decode("ascii").strip())
        pos += 60
        require(0 <= size <= len(raw) - pos, "invalid ar size")
        require(name not in files, "duplicate ar member")
        files[name] = raw[pos:pos + size]
        if size % 2:
            require(raw[pos + size:pos + size + 1] == b"\n", "invalid ar member padding")
        pos += size + size % 2
    require(pos == len(raw), "invalid ar alignment")
    return files


def archive_member(files, prefix):
    matches = [v for k, v in files.items() if k.startswith(prefix + ".tar")]
    require(len(matches) == 1, "missing or duplicate " + prefix)
    return tar_members(matches[0], policy=prefix)


def validate(path):
    outer = outer_members(path.read_bytes())
    require(set(outer) == {"debian-binary", "control.tar.gz", "data.tar.gz"}, "unexpected outer IPK members")
    require(outer.get("debian-binary", b"").strip() == b"2.0", "invalid IPK version")
    control = archive_member(outer, "control")
    require("control" in control, "missing control")
    require(not any(PurePosixPath(k).name in {"preinst", "postinst", "prerm", "postrm"} for k in control), "maintainer scripts")
    fields = {}
    for line in control["control"].decode("utf-8").splitlines():
        if line and not line[0].isspace() and ":" in line:
            key, value = line.split(":", 1)
            require(key not in fields, "duplicate control field")
            fields[key] = value.strip()
    app_id = "com.joinacki.hotaru.enhanced"
    require(fields.get("Package") == app_id, "refusing non-experimental package")
    version = fields.get("Version", "")
    require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "invalid version")
    require(fields.get("Architecture") == "arm", "unexpected package architecture")
    data = archive_member(outer, "data")
    app = "usr/palm/applications/" + app_id + "/"
    manifests = [k for k in data if k == app + "appinfo.json" or k.endswith("/" + app + "appinfo.json")]
    require(len(manifests) == 1, "missing or duplicate app manifest")
    prefix = manifests[0].removesuffix("appinfo.json")
    require(prefix == app, "unexpected app prefix")
    manifest = json.loads(data[manifests[0]])
    require(manifest.get("requiredPermissions") == ["network.http", "network.https"],
            "unexpected app permissions")
    # ares-package v0.7.0 creates one mandatory packageinfo.json outside the app.
    # Allow exactly this file, verify ownership, and reject service registration.
    package_info_path = "usr/palm/packages/" + app_id + "/packageinfo.json"
    require(package_info_path in data, "missing package metadata")
    require(all(k.startswith(prefix) or k == package_info_path for k in data),
            "payload outside experimental app")
    package_info = json.loads(data[package_info_path])
    require(package_info.get("id") == app_id and package_info.get("app") == app_id
            and package_info.get("version") == version
            and package_info.get("services", []) == [], "package metadata mismatch")
    require(manifest.get("id") == app_id and manifest.get("version") == version
            and manifest.get("main") == "hotaru-enhanced"
            and manifest.get("title") == "Hotaru Enhanced", "manifest mismatch")
    elf = data.get(prefix + "hotaru-enhanced", b"")
    require(len(elf) >= 52 and elf[:6] == b"\x7fELF\x01\x01", "not ELF32 LE")
    kind, machine = struct.unpack_from("<HH", elf, 16)
    require(kind in (2, 3) and machine == 40, "not ARM executable")
    for value in (app_id, "/tmp/hotaru-enhanced.log", "/tmp/hotaru-enhanced-probe",
                  "/tmp/hotaru-enhanced", "hotaru-enhanced.conf", "conf-enhanced",
                  "joinacki/hotaru-webos"):
        require(value.encode() + b"\x00" in elf or value.encode() in elf, "missing binary identity " + value)
    for value in ("com.renjfk.hotaru", "/tmp/hotaru.log", "/tmp/hotaru-probe", "renjfk/hotaru-webos"):
        require(value.encode() not in elf, "upstream runtime identity " + value)
    print("PACKAGE_IDENTITY=PASS\nRUNTIME_IDENTITY_STRINGS=PASS")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "licenses/chiaki-ng.txt", "licenses/openssl.txt", "licenses/curl.txt", "licenses/lvgl.txt", "licenses/punktfunk-MIT.txt"):
        require(bool(data.get(prefix + name)), "missing " + name)
    print("IPK_BUILD=PASS\nARM_ELF_VALIDATION=PASS\nLICENSE_FILES_PRESENT=PASS")
    print("LICENSE_VALIDATION=PARTIAL\nSECURITY_AUDIT=NOT_RUN")


if __name__ == "__main__":
    validate(Path(sys.argv[1]))
