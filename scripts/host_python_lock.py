"""Verify the actual pip wheel install report against a reviewed SHA256 lock."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlparse
from importlib.metadata import version


def normalize(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(path):
    packages = {}
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        requirement, *args = line.split()
        name, ver = requirement.split("==")
        name = normalize(name)
        if name in packages or not args or any(not re.fullmatch(r"--hash=sha256:[a-f0-9]{64}", a) for a in args):
            raise ValueError("invalid or duplicate wheel lock entry")
        packages[name] = (ver, {a.split(":")[1] for a in args})
    if not packages:
        raise ValueError("empty wheel lock")
    return packages


def verify(lock, report, installed=version):
    expected = parse_lock(lock)
    seen = set()
    for entry in json.loads(report.read_text())["install"]:
        name = normalize(entry["metadata"]["name"])
        if name not in expected or name in seen:
            raise ValueError("unexpected or duplicate installed wheel: " + name)
        ver, hashes = expected[name]
        url = urlparse(entry["download_info"]["url"])
        if url.scheme != "https" or url.hostname != "files.pythonhosted.org" or not url.path.endswith(".whl"):
            raise ValueError("unexpected wheel download URL")
        digest = entry["download_info"]["archive_info"]["hashes"]["sha256"]
        if digest not in hashes or entry["metadata"]["version"] != ver or installed(name) != ver:
            raise ValueError("wheel identity mismatch: " + name)
        seen.add(name)
    if seen != set(expected):
        raise ValueError("incomplete wheel installation report")
    print("HOST_PYTHON_WHEELS=PASS")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
