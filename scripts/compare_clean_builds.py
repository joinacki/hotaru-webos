"""Measure two cache-free builds without pretending timestamp-normalized payload is raw IPK equality."""
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/baseline"))
from validate_ipk import outer_members, validate


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_text())


def write(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n")


def command(*args):
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def inventory(raw):
    entries = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as t:
        for member in t:
            path = PurePosixPath(member.name)
            if path.is_absolute() or ".." in path.parts or not (member.isfile() or member.isdir()):
                raise ValueError("unexpected package member")
            name = str(path)
            if name in entries:
                raise ValueError("duplicate package member")
            item = {"type": "file" if member.isfile() else "dir", "mode": member.mode,
                    "uid": member.uid, "gid": member.gid}
            if member.isfile():
                item["sha256"] = sha(t.extractfile(member).read())
            entries[name] = item
    return entries


def capture(path):
    ipk, = (ROOT / "dist").glob("com.joinacki.hotaru.enhanced_*.ipk")
    validate(ipk)
    outer = outer_members(ipk.read_bytes())
    control, = [v for k, v in outer.items() if k.startswith("control.tar")]
    payload, = [v for k, v in outer.items() if k.startswith("data.tar")]
    data = inventory(payload)
    package_elf, = [v["sha256"] for k, v in data.items() if k.endswith("/hotaru-enhanced")]
    receipt = read(ROOT / "out/chiaki-lib-staging/native-receipt.json")
    bom = read(ROOT / "dist/native-sbom.cdx.json")
    generator_report = read(ROOT / "out/chiaki-lib-build/host-python-install.json")
    wheels = {x["metadata"]["name"]: x["download_info"]["archive_info"]["hashes"]["sha256"]
              for x in generator_report["install"]}
    inputs = {"checkout": command("git", "rev-parse", "HEAD"),
              "epoch": os.environ["SOURCE_DATE_EPOCH"],
              "version": read(ROOT / "appinfo.json")["version"],
              "lock_inputs": receipt["inputs"], "wheel_sha256": wheels}
    actual = {"elf_sha256": sha((ROOT / "out/build/hotaru-enhanced").read_bytes()),
              "packaged_elf_sha256": package_elf,
              "ipk_sha256": sha(ipk.read_bytes()), "native_archives": receipt["archives"],
              "payload": data, "control": inventory(control),
              "outer_members": {k: sha(v) for k, v in outer.items()},
              "sbom_sha256": sha((ROOT / "dist/native-sbom.cdx.json").read_bytes())}
    if bom["metadata"]["component"]["hashes"][0]["content"] != actual["elf_sha256"]:
        raise ValueError("SBOM ELF checksum mismatch")
    if {p["name"]: p["value"] for p in bom["metadata"]["properties"]}["hotaru:ipk:sha256"] != actual["ipk_sha256"]:
        raise ValueError("SBOM IPK checksum mismatch")
    environment = {"image_os": os.environ.get("ImageOS"), "image_version": os.environ.get("ImageVersion"),
                   "python": command("python3.12", "--version"), "cmake": command("cmake", "--version"),
                   "make": command("make", "--version"), "gcc": command("gcc", "--version"),
                   "runner_arch": os.environ.get("RUNNER_ARCH"), "checkout_path": str(ROOT)}
    write(path, {"schema": 1, "inputs": inputs, "environment": environment, "outputs": actual})
    print("CLEAN_BUILD_EVIDENCE=PASS")


def differences(a, b):
    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))


def compare(a, b, path):
    if a["schema"] != 1 or b["schema"] != 1 or a["inputs"] != b["inputs"]:
        raise ValueError("independent build inputs differ")
    x, y = a["outputs"], b["outputs"]
    same = {k: x[k] == y[k] for k in ("elf_sha256", "packaged_elf_sha256", "ipk_sha256", "sbom_sha256",
                                      "native_archives", "payload", "control", "outer_members")}
    report = {"schema": 1, "inputs": a["inputs"], "environment_a": a["environment"],
              "environment_b": b["environment"], "environment_differences": differences(a["environment"], b["environment"]),
              "matches": same, "archive_differences": differences(x["native_archives"], y["native_archives"]),
              "payload_differences": differences(x["payload"], y["payload"]),
              "control_differences": differences(x["control"], y["control"]),
              "outer_member_differences": differences(x["outer_members"], y["outer_members"]),
              "hashes_a": {k: x[k] for k in ("elf_sha256", "packaged_elf_sha256", "ipk_sha256", "sbom_sha256")},
              "hashes_b": {k: y[k] for k in ("elf_sha256", "packaged_elf_sha256", "ipk_sha256", "sbom_sha256")},
              "raw_ipk_repeatability": "PASS" if same["ipk_sha256"] else "MISMATCH",
              "policy": "compare all raw and normalized outputs; CI requires all matches"}
    write(path, report)
    print(json.dumps(report, indent=2))
    print("CLEAN_BUILD_COMPARISON=PASS")
    print("RAW_IPK_REPEATABILITY=" + report["raw_ipk_repeatability"])
    return report


if __name__ == "__main__":
    if sys.argv[1] == "capture":
        capture(Path(sys.argv[2]))
    elif sys.argv[1] == "compare":
        result = compare(read(Path(sys.argv[2])), read(Path(sys.argv[3])), Path(sys.argv[4]))
        if "--require-match" in sys.argv[5:] and not all(result["matches"].values()):
            raise SystemExit("clean-build output mismatch; see report")
    else:
        raise SystemExit("usage: capture OUT | compare A B OUT")
