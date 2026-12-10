"""Collect SDK archive digest evidence without executing downloaded artifacts."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import urllib.request

RELEASES = [
    ("webosbrew/native-toolchain", "webos-d7ed7ee.6", [
        "arm-webos-linux-gnueabi_sdk-buildroot_linux-aarch64.tar.bz2",
        "arm-webos-linux-gnueabi_sdk-buildroot_darwin-arm64.tar.bz2"]),
    ("webosbrew/ares-cli-rs", "v0.7.0", [
        "ares-cli-rs-v0.7.0-linux-aarch64.tar.gz",
        "ares-cli-rs-v0.7.0-macos-aarch64.tar.gz"]),
]


def get_release(repo, tag):
    url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "hotaru-sdk-evidence"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def observe(repo, tag, name, release):
    asset, = [a for a in release["assets"] if a["name"] == name]
    url = f"https://github.com/{repo}/releases/download/{tag}/{name}"
    if asset["browser_download_url"] != url:
        raise ValueError("unexpected asset URL")
    digest = asset.get("digest")
    if digest and re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        sha, method = digest[7:], "github-release-asset-digest"
    else:
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / name
            subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
                            "--proto", "=https", "--proto-redir", "=https", "--max-time", "600",
                            "--output", str(archive), url], check=True)
            if archive.stat().st_size != asset["size"]:
                raise ValueError("release asset size mismatch")
            with archive.open("rb") as f:
                sha = hashlib.file_digest(f, "sha256").hexdigest()
        method = "observed-download-sha256"
    return {"repository": repo, "tag": tag, "release_id": release["id"], "asset_id": asset["id"],
            "name": name, "size": asset["size"], "sha256": sha, "method": method, "url": url}


if __name__ == "__main__":
    rows = []
    for repo, tag, names in RELEASES:
        release = get_release(repo, tag)
        if release["tag_name"] != tag or release["draft"]:
            raise ValueError("unexpected release")
        rows.extend(observe(repo, tag, name, release) for name in names)
    report = {"schema": 1, "assets": rows, "independent_signature_verification": False}
    Path(sys.argv[1]).write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    print("SDK_RELEASE_EVIDENCE=PASS")
