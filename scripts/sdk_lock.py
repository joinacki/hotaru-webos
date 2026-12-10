"""Checksum-pinned SDK/ares inputs and local installation consistency receipts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import stat

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "sdk-lock.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def host():
    return platform.system() + "-" + platform.machine()


def asset(kind):
    data = json.loads(LOCK.read_text())
    require(data["schema"] == 1, "unsupported SDK lock")
    require(host() in data["hosts"], "unsupported SDK host " + host())
    a = data["hosts"][host()][kind]
    require(re.fullmatch(r"[a-f0-9]{64}", a["sha256"]), "invalid archive SHA256")
    require(type(a["size"]) is int and a["size"] > 0, "invalid asset size")
    return a


def archive_check(kind, archive):
    a = asset(kind)
    require(archive.stat().st_size == a["size"], "SDK archive size mismatch")
    require(digest(archive) == a["sha256"], "SDK archive checksum mismatch")


def tree_snapshot(path):
    require(path.is_dir() and not path.is_symlink(), "invalid SDK component directory")
    h = hashlib.sha256()
    entries = 0

    def visit(directory):
        nonlocal entries
        for p in sorted(directory.iterdir(), key=lambda x: x.name):
            mode = p.lstat().st_mode
            if stat.S_ISLNK(mode):
                record = ["symlink", os.readlink(p)]
            elif stat.S_ISREG(mode):
                record = ["file", mode & 0o777, digest(p)]
            elif stat.S_ISDIR(mode):
                record = ["directory", mode & 0o777]
            else:
                raise ValueError("unexpected SDK tree entry: " + str(p))
            line = json.dumps([p.relative_to(path).as_posix(), *record], ensure_ascii=True)
            h.update(line.encode() + b"\n")
            entries += 1
            if stat.S_ISDIR(mode):
                visit(p)

    visit(path)
    require(entries > 0, "empty SDK component directory")
    return {"entries": entries, "tree_sha256": h.hexdigest()}


def receipt_path(path):
    return path.parent / ("." + path.name + ".hotaru-sdk-receipt.json")


def snapshot(kind, path):
    return {"schema": 1, "host": host(), "kind": kind, "path": str(path.resolve()),
            "asset": asset(kind), "installed": tree_snapshot(path)}


def record(kind, path, archive):
    archive_check(kind, archive)
    receipt = receipt_path(path)
    require(not receipt.exists() and not receipt.is_symlink(), "SDK receipt already exists")
    # Local consistency only; not signed or protected from a malicious local user.
    obj = snapshot(kind, path)
    tmp = receipt.with_suffix(".tmp")
    with tmp.open("x") as f:
        json.dump(obj, f, sort_keys=True, indent=2)
        f.write("\n")
    tmp.replace(receipt)


def check(kind, path):
    receipt = receipt_path(path)
    require(receipt.is_file() and not receipt.is_symlink(),
            "unverified SDK install; choose a fresh WEBOS_SDK directory and rerun scripts/webos-sdk.sh")
    require(json.loads(receipt.read_text()) == snapshot(kind, path),
            "SDK receipt mismatch; choose a fresh WEBOS_SDK directory")
    print("SDK_" + kind.upper() + "_RECEIPT=PASS")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["value", "verify-archive", "record", "check"])
    parser.add_argument("kind", choices=["sdk", "ares"])
    parser.add_argument("args", nargs="+")
    a = parser.parse_args()
    if a.command == "value":
        item = asset(a.kind)
        field, = a.args
        if field == "url":
            print("https://github.com/" + item["repository"] + "/releases/download/" + item["tag"] + "/" + item["name"])
        else:
            print(item[field])
    elif a.command == "verify-archive":
        path, = a.args
        archive_check(a.kind, Path(path))
        print("SDK_" + a.kind.upper() + "_ARCHIVE_SHA256=PASS")
    elif a.command == "record":
        path, archive = a.args
        record(a.kind, Path(path), Path(archive))
    elif a.command == "check":
        path, = a.args
        check(a.kind, Path(path))


if __name__ == "__main__":
    main()
