"""Assemble and verify a single CI-tested installation bundle; no publication."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests/baseline"))
from validate_ipk import archive_member, outer_members, validate
from historical_promotion import verify_historical

APP = "com.joinacki.hotaru.enhanced"
REPO = "joinacki/hotaru-webos"
LICENSES = ("chiaki-ng", "openssl", "curl", "lvgl", "punktfunk-MIT", "lodepng",
            "qrcodegen", "OFL-1.1", "json-c", "opus", "libevent", "miniupnpc",
            "jerasure", "gf-complete", "nanopb")
MATCH_KEYS = {"elf_sha256", "packaged_elf_sha256", "ipk_sha256", "sbom_sha256",
              "native_archives", "payload", "control", "outer_members"}
EVIDENCE = {"SOURCE.txt", "native-sbom.cdx.json", "native-receipt.json",
            "repro-report.json", "coverage.json", "osv-native-advisories.json",
            "inventory.json", "RELEASE_NOTES.md"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def inspect(folder, source, checkout, version, run_id):
    require(re.fullmatch(r"[a-f0-9]{40}", source) and re.fullmatch(r"[a-f0-9]{40}", checkout),
            "invalid source identity")
    require(re.fullmatch(r"0\.3\.[1-9][0-9]*", version) and re.fullmatch(r"[1-9][0-9]*", run_id),
            "invalid version or run")
    ipk = folder / f"{APP}_{version}_arm.ipk"
    manifest = folder / f"{APP}.manifest.json"
    checksum = folder / (ipk.name + ".sha256")
    expected = EVIDENCE | {ipk.name, manifest.name, checksum.name}
    require({p.name for p in folder.iterdir()} - {"CANDIDATE.json"} == expected,
            "candidate file inventory mismatch")
    require(all(p.is_file() and not p.is_symlink() for p in folder.iterdir()), "unexpected bundle member")
    digest = sha(ipk)
    require(checksum.read_text().split() == [digest, ipk.name], "IPK checksum mismatch")
    require((folder / "SOURCE.txt").read_text().splitlines() ==
            [f"source_commit={source}", f"checkout_commit={checkout}"], "source identity mismatch")
    validate(ipk)
    payload = archive_member(outer_members(ipk.read_bytes()), "data")
    prefix = f"usr/palm/applications/{APP}/"
    appinfo = json.loads(payload[prefix + "appinfo.json"])
    require(appinfo["version"] == version, "packaged app version mismatch")
    require(all(payload.get(prefix + "licenses/" + name + ".txt") for name in LICENSES),
            "missing declared component license")
    m = read(manifest)
    require(m["id"] == APP and m["version"] == version and m["title"] == "Hotaru Enhanced"
            and m["type"] == "native" and m["rootRequired"] is False
            and m["ipkUrl"] == ipk.name and m["ipkHash"] == {"sha256": digest}
            and m["ipkSize"] == ipk.stat().st_size
            and m["sourceUrl"] == "https://github.com/" + REPO, "distribution manifest mismatch")
    bom = read(folder / "native-sbom.cdx.json")
    props = {p["name"]: p["value"] for p in bom["metadata"]["properties"]}
    require(props["hotaru:checkout"] == checkout and props["hotaru:ipk:sha256"] == digest,
            "SBOM provenance mismatch")
    expected_components = {(c["name"], c["version"]) for c in read(ROOT / "native-dependencies.lock.json")["components"]}
    require({(c["name"], c["version"]) for c in bom["components"]} == expected_components
            and len(bom["components"]) == len(expected_components), "SBOM component inventory mismatch")
    bomhash = sha(folder / "native-sbom.cdx.json")
    receipt = read(folder / "native-receipt.json")
    repro = read(folder / "repro-report.json")
    require(repro["inputs"]["checkout"] == checkout and repro["inputs"]["version"] == version
            and repro["inputs"]["lock_inputs"] == receipt["inputs"], "reproducibility inputs mismatch")
    require(set(repro["matches"]) == MATCH_KEYS and all(v is True for v in repro["matches"].values())
            and repro["raw_ipk_repeatability"] == "PASS", "independent build mismatch")
    for key in ("hashes_a", "hashes_b"):
        require(repro[key]["ipk_sha256"] == digest and repro[key]["sbom_sha256"] == bomhash,
                "rebuild digest mismatch")
    osv = read(folder / "osv-native-advisories.json")
    coverage = read(folder / "coverage.json")
    for report in (osv, coverage):
        require(report["sbom_sha256"] == bomhash and report["ipk_sha256_metadata"] == digest,
                "advisory report not bound to package")
        require({(c["name"], c["version"]) for c in report["components"]} == expected_components
                and len(report["components"]) == len(expected_components), "advisory inventory mismatch")
    require(osv["query_execution"] == "PASS" and osv["positive_control"]["detected"] is True
            and osv["coverage"] == "PARTIAL" and coverage["scanner_execution"] == "PASS",
            "advisory query/control failure")
    active = sum(not v["withdrawn"] for c in osv["components"] for v in c["candidates"])
    require(active == 0, "active OSV candidates require triage before candidate approval")
    trivy = read(folder / "inventory.json")
    require(isinstance(trivy["Results"], list), "invalid Trivy inventory")
    counts = {key: sum(len(r.get(key, []) or []) for r in trivy["Results"])
              for key in ("Vulnerabilities", "Misconfigurations")}
    return {"schema": 1, "app_id": APP, "version": version, "source_commit": source,
            "checkout_commit": checkout, "ci_run_id": run_id, "ipk_sha256": digest,
            "software_acceptance": "PASS", "hardware_acceptance": "NOT_RUN",
            "native_advisory_coverage": "PARTIAL", "native_active_osv_candidates": active,
            "native_trivy_findings": len(coverage["vulnerability_findings"]),
            "trivy_inventory_counts": counts, "license_review": "PARTIAL",
            "files": {name: sha(folder / name) for name in sorted(expected)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("assemble", "verify"))
    parser.add_argument("folder", type=Path)
    parser.add_argument("--source", required=True)
    parser.add_argument("--checkout", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--approved-sha256")
    parser.add_argument("--historical-triage", action="store_true")
    args = parser.parse_args()
    record = inspect(args.folder, args.source, args.checkout, args.version, args.run_id)
    path = args.folder / "CANDIDATE.json"
    if args.mode == "assemble":
        require(not args.historical_triage, "historical triage is release verification only")
        require(not path.exists(), "candidate record already exists")
        path.write_text(json.dumps(record, sort_keys=True, indent=2) + "\n")
    else:
        require(read(path) == record, "candidate record mismatch")
        require(args.approved_sha256 == record["ipk_sha256"], "owner-approved IPK hash mismatch")
        require(not record["native_trivy_findings"] and not record["trivy_inventory_counts"]["Vulnerabilities"],
                "Native or inventory vulnerability findings prohibit publication")
        if args.historical_triage:
            verify_historical(ROOT, args.folder, record)
        else:
            require(not any(record["trivy_inventory_counts"].values()),
                    "Trivy findings require manual triage before publishing")
    print("CANDIDATE_BUNDLE=PASS")
    print("IPK_SHA256=" + record["ipk_sha256"])
    print("HARDWARE_ACCEPTANCE=NOT_RUN (CI cannot attest physical hardware)")


if __name__ == "__main__":
    main()
