"""Native build receipt and CycloneDX 1.5 SBOM for the actually linked static archives.
No external packages. A receipt is a local consistency record, not a signed attestation.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
LOCK_PATH = ROOT / "native-dependencies.lock.json"
STAGE = ROOT / "out/chiaki-lib-staging"
DOWNLOADS = ROOT / "out/chiaki-lib-build/downloads"
BUILD = ROOT / "out/build"
RECEIPT = STAGE / "native-receipt.json"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open("rb") as f:
        h = hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def lock():
    obj = json.loads(LOCK_PATH.read_text())
    require(obj["schema"] == 1, "unsupported native lock")
    names = [c["name"] for c in obj["components"]]
    require(len(names) == len(set(names)), "duplicate dependency name")
    archives = [a for c in obj["components"] for a in c["archives"]]
    require(len(archives) == len(set(archives)), "duplicate archive")
    for c in obj["components"]:
        require(bool(c.get("version")) and bool(c.get("license")), "missing component metadata")
        require(bool(c.get("download")) != bool(c.get("path")), "ambiguous source type")
        if "download" in c:
            require(re.fullmatch(r"[a-f0-9]{64}", c["sha256"]), "invalid source hash")
        else:
            require(re.fullmatch(r"[a-f0-9]{40}", c["commit"]), "invalid source commit")
        for patch in c.get("patches", []):
            require(re.fullmatch(r"patches/[A-Za-z0-9_./-]+[.]patch", patch["path"])
                    and ".." not in Path(patch["path"]).parts, "invalid patch path")
            require(re.fullmatch(r"[a-f0-9]{64}", patch["sha256"]), "invalid patch hash")
            require(re.fullmatch(r"[a-f0-9]{40}", patch["commit"]), "invalid patch commit")
        for a in c["archives"]:
            require(re.fullmatch(r"lib[A-Za-z0-9_.-]+[.]a", a), "invalid archive name")
    return obj


def git(path, *args):
    return subprocess.check_output(["git", "-C", str(path), *args], text=True).strip()


def check_git(c):
    path = ROOT / c["path"]
    require(git(path, "rev-parse", "HEAD") == c["commit"], c["name"] + ": unexpected source commit")
    require(not git(path, "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"),
            c["name"] + ": tracked source changes")


def staged_components():
    return [c for c in lock()["components"] if c["name"] != "lvgl"]


def patch_paths(component):
    paths = []
    for p in component.get("patches", []):
        path = ROOT / p["path"]
        require(digest(path) == p["sha256"], component["name"] + ": patch checksum mismatch")
        paths.append(path)
    return paths


def apply_patches(name, source):
    component = next(c for c in lock()["components"] if c["name"] == name)
    for path in patch_paths(component):
        subprocess.run(["patch", "-p1", "-F", "0", "-f", "-i", str(path.resolve())],
                       cwd=source, check=True)
    print("NATIVE_PATCHES=" + name + ":PASS")


def inputs():
    paths = [ROOT / p for p in ("native-dependencies.lock.json", "scripts/native_dependencies.py",
                               "scripts/chiaki-lib-build-webos.sh", "scripts/webos-sdk.sh",
                               "sdk-lock.json", "scripts/sdk_lock.py", "host-python-requirements.txt",
                               "scripts/host_python_lock.py", "scripts/reproducible_archives.py", "scripts/harden_chiaki_tls.py")]
    for c in staged_components():
        paths.extend(patch_paths(c))
    return {str(p.relative_to(ROOT)): digest(p) for p in paths}


def check_link_list():
    args = shlex.split((STAGE / "link.txt").read_text())
    actual = [a for a in args if a.endswith(".a")]
    expected = ["@STAGING@/lib/" + a for c in staged_components() for a in c["archives"]]
    require(len(actual) == len(expected) and set(actual) == set(expected), "staging link list differs from lock")
    return args


def stage_snapshot():
    check_link_list()
    archives = {}
    for c in staged_components():
        if "path" in c:
            check_git(c)
        for a in c["archives"]:
            p = STAGE / "lib" / a
            require(p.is_file() and p.stat().st_size > 8, "missing or empty archive " + a)
            archives[a] = digest(p)
    header = (STAGE / "include/openssl/opensslv.h").read_text()
    version = next(c["version"] for c in staged_components() if c["name"] == "openssl")
    for macro, value in zip(("MAJOR", "MINOR", "PATCH"), version.split(".")):
        require(re.search(r"^\s*#\s*define\s+OPENSSL_VERSION_" + macro + r"\s+" + value + r"\b", header, re.M),
                "OpenSSL staged header version mismatch: " + macro)
    curl = next((c for c in staged_components() if c["name"] == "curl"), None)
    if curl is not None:
        curl_header = (STAGE / "include/curl/curlver.h").read_text()
        require(re.search(r'^\s*#\s*define\s+LIBCURL_VERSION\s+"' + re.escape(curl["version"]) + r'"\s*$',
                          curl_header, re.M), "curl staged header version mismatch")
    jsonc = next((c for c in staged_components() if c["name"] == "json-c"), None)
    if jsonc is not None:
        jsonc_header = (STAGE / "include/json-c/json_c_version.h").read_text()
        require(re.search(r'^\s*#\s*define\s+JSON_C_VERSION\s+"' + re.escape(jsonc["version"]) + r'"\s*$',
                          jsonc_header, re.M), "json-c staged header version mismatch")
    event = next((c for c in staged_components() if c["name"] == "libevent"), None)
    if event is not None:
        event_header = (STAGE / "include/event2/event-config.h").read_text()
        require(re.search(r'^\s*#\s*define\s+EVENT__VERSION\s+"' + re.escape(event["version"] + "-stable") + r'"\s*$',
                          event_header, re.M), "libevent staged header version mismatch")
    opus = next((c for c in staged_components() if c["name"] == "opus"), None)
    if opus is not None:
        opus_pc = (STAGE / "lib/pkgconfig/opus.pc").read_text()
        require(re.search(r'^Version:\s*' + re.escape(opus["version"]) + r'\s*$', opus_pc, re.M),
                "opus staged package version mismatch")
    mini = next((c for c in staged_components() if c["name"] == "miniupnpc"), None)
    if mini is not None:
        mini_header = (STAGE / "include/miniupnpc/miniupnpc.h").read_text()
        require(re.search(r'^\s*#\s*define\s+MINIUPNPC_VERSION\s+"' + re.escape(mini["version"]) + r'"\s*$',
                          mini_header, re.M), "miniupnpc staged header version mismatch")
        require(re.search(r'^\s*#\s*define\s+MINIUPNPC_API_VERSION\s+' + str(mini["api_version"]) + r'\s*$',
                          mini_header, re.M), "miniupnpc staged API version mismatch")
    return {"schema": 1, "inputs": inputs(), "archives": archives, "link_sha256": digest(STAGE / "link.txt")}


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, sort_keys=True) + "\n")
    tmp.replace(path)


def record_stage():
    for c in staged_components():
        if "download" in c:
            require(digest(DOWNLOADS / c["download"]) == c["sha256"], c["name"] + ": source checksum mismatch")
    write_json(RECEIPT, stage_snapshot())
    print("NATIVE_STAGE_RECEIPT=PASS")


def check_stage():
    expected = json.loads(RECEIPT.read_text())
    require(expected == stage_snapshot(), "native staging receipt mismatch; rebuild all dependencies")
    print("NATIVE_STAGE_VERIFICATION=PASS")
    return expected


def sbom(ipk):
    receipt = check_stage()
    lvgl = next(c for c in lock()["components"] if c["name"] == "lvgl")
    check_git(lvgl)
    cmd = shlex.split((BUILD / "CMakeFiles/hotaru.dir/link.txt").read_text())
    paths = [((BUILD / a).resolve() if not Path(a).is_absolute() else Path(a).resolve())
             for a in cmd if a.endswith(".a")]
    require(len(paths) == len(set(paths)), "duplicate static library in final link")
    expected = {(STAGE / "lib" / a).resolve() for a in receipt["archives"]}
    lvgl_paths = [p for p in paths if p.name == "liblvgl.a" and p.is_relative_to(BUILD)]
    require(len(lvgl_paths) == 1, "missing or ambiguous LVGL archive in final linker command")
    expected.add(lvgl_paths[0])
    require(set(paths) == expected, "final link archives differ from native receipt")
    binary = BUILD / "hotaru-enhanced"
    require(binary.is_file() and ipk.is_file(), "missing final build output")
    app = json.loads((ROOT / "appinfo.json").read_text())
    root_ref = "app:" + app["id"]
    components = []
    for c in lock()["components"]:
        name, version = c["name"], c["version"]
        props = []
        for a in c["archives"]:
            sha = digest(lvgl_paths[0]) if name == "lvgl" else receipt["archives"][a]
            props.append({"name": "hotaru:archive:" + a + ":sha256", "value": sha})
        if "commit" in c:
            props.append({"name": "hotaru:source:commit", "value": c["commit"]})
        else:
            props += [{"name": "hotaru:source:sha256", "value": c["sha256"]},
                      {"name": "hotaru:source:url", "value": c["url"]}]
        for p in c.get("patches", []):
            props.append({"name": "hotaru:patch:" + p["commit"] + ":sha256", "value": p["sha256"]})
        if name == "chiaki-ng":
            props.append({"name": "hotaru:local-hardening:sha256",
                          "value": receipt["inputs"]["scripts/harden_chiaki_tls.py"]})
        if "license_note" in c:
            props.append({"name": "hotaru:license:note", "value": c["license_note"]})
        components.append({"type": "library", "bom-ref": "native:" + name, "name": name, "version": version,
                           "purl": "pkg:generic/" + quote(name, safe="") + "@" + quote(version, safe=""),
                           "licenses": [{"license": {"id": c["license"]}}], "properties": props})
    result = {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
              "metadata": {"component": {"type": "application", "bom-ref": root_ref, "name": app["id"],
                                         "version": app["version"], "hashes": [{"alg": "SHA-256", "content": digest(binary)}]},
                           "properties": [{"name": "hotaru:ipk:sha256", "value": digest(ipk)},
                                          {"name": "hotaru:scope", "value": "static-linked-native-libraries only"},
                                          {"name": "hotaru:checkout", "value": git(ROOT, "rev-parse", "HEAD")}]},
              "components": components,
              "dependencies": [{"ref": root_ref, "dependsOn": [c["bom-ref"] for c in components]}]}
    write_json(ROOT / "dist/native-sbom.cdx.json", result)
    print("NATIVE_SBOM_LINKED_ARCHIVES=PASS")
    print("NATIVE_SBOM_COMPONENTS=" + str(len(components)))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["value", "record-stage", "check-stage", "check-lvgl", "sbom", "apply-patches"])
    parser.add_argument("args", nargs="*")
    args = parser.parse_args()
    if args.command == "value":
        name, field = args.args
        print(next(c[field] for c in lock()["components"] if c["name"] == name))
    elif args.command == "apply-patches":
        apply_patches(args.args[0], Path(args.args[1]))
    elif args.command == "record-stage":
        record_stage()
    elif args.command == "check-stage":
        check_stage()
    elif args.command == "check-lvgl":
        check_git(next(c for c in lock()["components"] if c["name"] == "lvgl"))
    elif args.command == "sbom":
        sbom(Path(args.args[0]))


if __name__ == "__main__":
    main()
