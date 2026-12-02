"""Inspect IPK without extracting to disk. Presence checks are not a license audit."""
import io
import json
from pathlib import Path, PurePosixPath
import struct
import sys
import tarfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def tar_members(raw):
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as archive:
        for entry in archive:
            path = PurePosixPath(entry.name)
            require(not path.is_absolute() and ".." not in path.parts, "unsafe path")
            require(not entry.mode & 0o6000, "privileged file")
            require(entry.isfile() or entry.isdir(), "unexpected member type")
            if entry.isfile():
                name = str(path)
                require(name not in files, "duplicate member")
                files[name] = archive.extractfile(entry).read()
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
        pos += size + size % 2
    require(pos == len(raw), "invalid ar alignment")
    return files


def archive_member(files, prefix):
    matches = [v for k, v in files.items() if k.startswith(prefix + ".tar")]
    require(len(matches) == 1, "missing or duplicate " + prefix)
    return tar_members(matches[0])


def validate(path):
    outer = outer_members(path.read_bytes())
    require(outer.get("debian-binary", b"").strip() == b"2.0", "invalid IPK version")
    control = archive_member(outer, "control")
    require("control" in control, "missing control")
    require(not any(PurePosixPath(k).name in {"preinst", "postinst", "prerm", "postrm"} for k in control), "maintainer scripts")
    data = archive_member(outer, "data")
    app = "usr/palm/applications/com.renjfk.hotaru/"
    manifests = [k for k in data if k == app + "appinfo.json" or k.endswith("/" + app + "appinfo.json")]
    require(len(manifests) == 1, "missing or duplicate app manifest")
    prefix = manifests[0].removesuffix("appinfo.json")
    manifest = json.loads(data[manifests[0]])
    require(manifest.get("id") == "com.renjfk.hotaru" and manifest.get("version") == "0.3.0" and manifest.get("main") == "hotaru", "manifest mismatch")
    elf = data.get(prefix + "hotaru", b"")
    require(len(elf) >= 52 and elf[:6] == b"\x7fELF\x01\x01", "not ELF32 LE")
    kind, machine = struct.unpack_from("<HH", elf, 16)
    require(kind in (2, 3) and machine == 40, "not ARM executable")
    for name in ("LICENSE", "THIRD_PARTY_NOTICES.md", "licenses/chiaki-ng.txt", "licenses/openssl.txt", "licenses/curl.txt", "licenses/lvgl.txt"):
        require(bool(data.get(prefix + name)), "missing " + name)
    print("IPK_BUILD=PASS\nARM_ELF_VALIDATION=PASS\nLICENSE_FILES_PRESENT=PASS")
    print("LICENSE_VALIDATION=PARTIAL\nSECURITY_AUDIT=NOT_RUN")


if __name__ == "__main__":
    validate(Path(sys.argv[1]))
