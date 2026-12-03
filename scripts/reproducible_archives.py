"""Deterministically normalize archive envelope timestamps, never compiled/member payloads.

Static ar: retain member order, sizes, modes, symbol tables and object bytes.
IPK: retain the ares-generated ar/tar layout, content, permissions and owners;
normalize timestamps and gzip headers, with semantic equality verified.
Only the regular GNU ar and GNU/USTAR file/directory tar formats used here are accepted.
"""
import gzip
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import tarfile
import tempfile


def require(ok, message):
    if not ok:
        raise ValueError(message)


def ar_members(raw):
    require(raw.startswith(b"!<arch>\n"), "not a regular ar archive")
    pos = 8
    while pos < len(raw):
        header = raw[pos:pos + 60]
        require(len(header) == 60 and header[58:60] == b"\x60\n", "invalid ar member header")
        size = int(header[48:58].decode("ascii").strip())
        pos += 60
        require(0 <= size <= len(raw) - pos, "invalid ar member size")
        data = raw[pos:pos + size]
        if size % 2:
            require(raw[pos + size:pos + size + 1] == b"\n", "invalid ar member padding")
        pos += size + size % 2
        yield header, data
    require(pos == len(raw), "invalid ar alignment")


def ar_name(header):
    return header[:16].decode("ascii").strip().rstrip("/")


def decimal(value, width):
    out = str(value).encode("ascii")
    require(len(out) <= width, "ar field overflow")
    return out.ljust(width, b" ")


def ar_pack(members):
    out = bytearray(b"!<arch>\n")
    for header, data in members:
        require(len(header) == 60, "invalid ar header size")
        out += header[:48] + decimal(len(data), 10) + header[58:60]
        out += data
        if len(data) % 2:
            out += b"\n"
    return bytes(out)


def static_archive(raw):
    original = list(ar_members(raw))
    require(original, "empty static archive")
    normalized = []
    for h, data in original:
        # Keep blank GNU long-name table metadata blank; otherwise canonical zero.
        fields = b"".join(decimal(0, width) if h[offset:offset + width].strip() else b" " * width
                          for offset, width in ((16, 12), (28, 6), (34, 6)))
        normalized.append((h[:16] + fields + h[40:], data))
    out = ar_pack(normalized)
    actual = list(ar_members(out))
    require(len(raw) == len(out) and len(actual) == len(original), "static ar layout changed")
    for (before, a), (after, b) in zip(original, actual):
        require(before[:16] == after[:16] and before[40:] == after[40:] and a == b,
                "static ar member identity changed")
    return out


def tar_semantics(raw):
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as t:
        result = []
        seen = set()
        for m in t:
            p = PurePosixPath(m.name)
            require(not p.is_absolute() and ".." not in p.parts, "unsafe tar member")
            require(m.isfile() or m.isdir(), "unexpected tar member type")
            require(not m.pax_headers, "unexpected PAX metadata")
            require(str(p) not in seen, "duplicate tar member")
            seen.add(str(p))
            result.append((m.name, m.type, m.mode, m.uid, m.gid, m.uname, m.gname,
                           m.size, t.extractfile(m).read() if m.isfile() else None))
        return result


def octal(value, width):
    field = format(value, "o").encode("ascii")
    require(len(field) < width, "tar timestamp overflow")
    return field.rjust(width - 1, b"0") + b"\x00"


def normalize_tar(raw, epoch):
    original = tar_semantics(raw)
    require(len(raw) % 512 == 0, "invalid tar alignment")
    data = bytearray(raw)
    pos = 0
    while pos < len(data):
        header = data[pos:pos + 512]
        if not any(header):
            require(len(data) - pos >= 1024 and not any(data[pos:]), "invalid tar trailer")
            break
        require(header[156:157] in (b"0", b"\x00", b"5", b"L"), "unsupported tar header type")
        require(header[257:265] in (b"ustar  \x00", b"ustar\x0000"), "unsupported tar format")
        size_field = header[124:136].strip(b"\x00 ")
        require(re.fullmatch(rb"[0-7]+", size_field), "unsupported tar member size")
        size = int(size_field, 8)
        header[136:148] = octal(epoch, 12)
        # GNU tar stores atime/ctime in the otherwise unused USTAR prefix area.
        # Preserve absent fields, normalize present timestamps without touching paths.
        if header[257:265] == b"ustar  \x00":
            for start in (345, 357):
                if header[start:start + 12].strip(b"\x00 "):
                    header[start:start + 12] = octal(epoch, 12)
        header[148:156] = b" " * 8
        header[148:156] = f"{sum(header):06o}\x00 ".encode("ascii")
        data[pos:pos + 512] = header
        pos += 512 + ((size + 511) // 512) * 512
        require(pos <= len(data), "truncated tar member")
    out = bytes(data)
    require(tar_semantics(out) == original, "tar member content or metadata changed")
    return out


def gzip_bytes(raw, epoch):
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, filename="", mode="wb", mtime=epoch, compresslevel=9) as f:
        f.write(raw)
    return out.getvalue()


def ipk_archive(raw, epoch):
    require(0 <= epoch <= 0xFFFFFFFF, "epoch outside gzip range")
    members = list(ar_members(raw))
    require([ar_name(h) for h, _ in members] == ["debian-binary", "control.tar.gz", "data.tar.gz"],
            "unexpected IPK ar members")
    require(members[0][1] == b"2.0\n", "unexpected IPK version")
    normalized = []
    for h, data in members:
        if ar_name(h).endswith(".tar.gz"):
            data = gzip_bytes(normalize_tar(gzip.decompress(data), epoch), epoch)
        normalized.append((h[:16] + decimal(epoch, 12) + h[28:], data))
    out = ar_pack(normalized)
    for (h, old), (new_h, new) in zip(members, ar_members(out)):
        require(h[:16] == new_h[:16] and h[28:48] == new_h[28:48],
                "IPK ar identity or permissions changed")
        if ar_name(h).endswith(".tar.gz"):
            require(tar_semantics(gzip.decompress(old)) == tar_semantics(gzip.decompress(new)),
                    "IPK tar semantics changed")
        else:
            require(old == new, "IPK header content changed")
    return out


def replace(path, transform):
    require(path.is_file() and not path.is_symlink(), "invalid archive file")
    raw = path.read_bytes()
    normalized = transform(raw)
    if raw != normalized:
        fd, name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(normalized)
            tmp.chmod(stat.S_IMODE(path.stat().st_mode))
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    require(transform(path.read_bytes()) == path.read_bytes(), "archive normalization is not idempotent")


def main():
    kind = sys.argv[1]
    if kind == "static":
        paths = [Path(p) for p in sys.argv[2:]]
        require(paths, "missing static archives")
        for path in paths:
            replace(path, static_archive)
        print("DETERMINISTIC_STATIC_AR=PASS (" + str(len(paths)) + ")")
    elif kind == "lvgl":
        path, = Path(sys.argv[2]).rglob("liblvgl.a")
        replace(path, static_archive)
        print("DETERMINISTIC_LVGL_AR=PASS")
    elif kind == "ipk":
        folder, appfile = map(Path, sys.argv[2:4])
        app = json.loads(appfile.read_text())
        require(app["id"] == "com.joinacki.hotaru.enhanced", "unexpected package identity")
        require(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", app["version"]), "invalid package version")
        path = folder / (app["id"] + "_" + app["version"] + "_arm.ipk")
        epoch = int(os.environ["SOURCE_DATE_EPOCH"])
        replace(path, lambda raw: ipk_archive(raw, epoch))
        print("DETERMINISTIC_IPK_ENVELOPE=PASS")
    else:
        raise SystemExit("usage: static AR... | lvgl BUILD | ipk DIST APPINFO")


if __name__ == "__main__":
    main()
