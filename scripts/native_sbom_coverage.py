"""Scan real linked SBOM, distinguish scanner inventory from advisory coverage."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return json.loads(path.read_text())


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate(folder):
    bomfile = folder / "native-sbom.cdx.json"
    bom = read(bomfile)
    props = {p["name"]: p["value"] for p in bom["metadata"]["properties"]}
    checkout = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    source = dict(line.split("=", 1) for line in (folder / "SOURCE.txt").read_text().splitlines())
    if source["checkout_commit"] != checkout or props["hotaru:checkout"] != checkout:
        raise ValueError("SBOM checkout mismatch")
    digestfile, = folder.glob("*.ipk.sha256")
    ipkhash = digestfile.read_text().split()[0]
    if not re.fullmatch(r"[a-f0-9]{64}", ipkhash) or props["hotaru:ipk:sha256"] != ipkhash:
        raise ValueError("SBOM IPK checksum metadata mismatch")
    expected = {(c["name"], c["version"]) for c in read(ROOT / "native-dependencies.lock.json")["components"]}
    actual = {(c["name"], c["version"]) for c in bom["components"]}
    if expected != actual or len(bom["components"]) != len(expected):
        raise ValueError("native SBOM components do not match lock")
    return bomfile, bom, ipkhash


def scan(path, output):
    subprocess.run(["trivy", "sbom", "--scanners", "vuln", "--list-all-pkgs", "--exit-code", "0",
                    "--timeout", "8m", "--format", "json", "--output", str(output), str(path)],
                   check=True)
    return read(output)


def control(path):
    for kind in ("generic", "conan"):
        component = {"type": "library", "name": "openssl", "version": "1.1.1l",
                     "bom-ref": "control:" + kind, "purl": f"pkg:{kind}/openssl@1.1.1l"}
        filename = path / (kind + "-control.cdx.json")
        filename.write_text(json.dumps({"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
                                        "components": [component]}))
        report = scan(filename, path / (kind + "-control-report.json"))
        yield kind, any(v.get("VulnerabilityID") == "CVE-2022-0778"
                        for r in report.get("Results", []) or []
                        for v in r.get("Vulnerabilities", []) or [])


def coverage(bom, report):
    packages = {}
    findings = []
    for r in report.get("Results", []) or []:
        for p in r.get("Packages", []) or []:
            packages.setdefault((p.get("Name"), p.get("Version")), set()).add(r.get("Type", "unknown"))
        for v in r.get("Vulnerabilities", []) or []:
            findings.append({k: v.get(k) for k in ("VulnerabilityID", "PkgName", "InstalledVersion",
                                                    "FixedVersion", "Severity")})
    components = []
    for c in bom["components"]:
        types = sorted(packages.get((c["name"], c["version"]), set()))
        components.append({"name": c["name"], "version": c["version"], "purl": c["purl"],
                           "scanner_inventory_types": types, "inventory_recognized": bool(types),
                           "advisory_coverage": "UNPROVEN"})
    return components, findings


def main():
    folder, out = map(Path, sys.argv[1:3])
    out.mkdir(parents=True, exist_ok=True)
    bomfile, bom, ipkhash = validate(folder)
    report = scan(bomfile, out / "actual-trivy.json")
    components, findings = coverage(bom, report)
    controls = dict(control(out))
    summary = {"schema": 1, "sbom_sha256": sha(bomfile), "ipk_sha256_metadata": ipkhash,
               "scanner_execution": "PASS", "synthetic_control_CVE_2022_0778": controls,
               "components": components, "vulnerability_findings": findings,
               "advisory_coverage": "UNPROVEN", "policy": "findings and gaps report-only"}
    (out / "coverage.json").write_text(json.dumps(summary, indent=2) + "\n")
    recognized = sum(c["inventory_recognized"] for c in components)
    message = (f"Native SBOM inventory recognized: {recognized}/{len(components)}\n"
               f"Synthetic generic control: {controls['generic']}; Conan control: {controls['conan']}\n"
               f"Native CVE findings: {len(findings)}; advisory coverage: UNPROVEN\n")
    print(message)
    print("NATIVE_SBOM_SCAN_EXECUTION=PASS")
    print("NATIVE_SBOM_ADVISORY_COVERAGE=UNPROVEN")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(message)


if __name__ == "__main__":
    main()
