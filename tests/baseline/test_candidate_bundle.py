"""Verify the candidate gate against synthetic packages and inconsistent evidence."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from candidate_bundle import APP, MATCH_KEYS, REPO, inspect, sha
from test_identity import package

SOURCE, CHECKOUT = "1" * 40, "2" * 40
VERSION, RUN = "0.3.1", "123"
SCRIPT = ROOT / "scripts/candidate_bundle.py"


def write(path, value):
    path.write_text(json.dumps(value) + "\n")


def fixture(folder):
    ipk = folder / f"{APP}_{VERSION}_arm.ipk"
    ipk.write_bytes(package())
    digest = sha(ipk)
    (folder / (ipk.name + ".sha256")).write_text(f"{digest}  {ipk.name}\n")
    (folder / "SOURCE.txt").write_text(f"source_commit={SOURCE}\ncheckout_commit={CHECKOUT}\n")
    write(folder / f"{APP}.manifest.json", {"id": APP, "version": VERSION, "title": "Hotaru Enhanced",
          "type": "native", "rootRequired": False, "ipkUrl": ipk.name, "ipkHash": {"sha256": digest},
          "ipkSize": ipk.stat().st_size, "sourceUrl": "https://github.com/" + REPO})
    components = [{k: c[k] for k in ("name", "version")} for c in
                  json.loads((ROOT / "native-dependencies.lock.json").read_text())["components"]]
    bom = folder / "native-sbom.cdx.json"
    write(bom, {"metadata": {"properties": [{"name": "hotaru:checkout", "value": CHECKOUT},
          {"name": "hotaru:ipk:sha256", "value": digest}]}, "components": components})
    bomhash = sha(bom)
    inputs = {"fixture": "locked"}
    write(folder / "native-receipt.json", {"inputs": inputs})
    hashes = {"ipk_sha256": digest, "sbom_sha256": bomhash}
    write(folder / "repro-report.json", {"inputs": {"checkout": CHECKOUT, "version": VERSION,
          "lock_inputs": inputs}, "matches": {k: True for k in MATCH_KEYS},
          "raw_ipk_repeatability": "PASS", "hashes_a": hashes, "hashes_b": hashes})
    common = {"sbom_sha256": bomhash, "ipk_sha256_metadata": digest}
    write(folder / "osv-native-advisories.json", dict(common, query_execution="PASS", coverage="PARTIAL",
          positive_control={"detected": True}, components=[dict(c, candidates=[]) for c in components]))
    write(folder / "coverage.json", dict(common, scanner_execution="PASS", components=components,
          vulnerability_findings=[]))
    write(folder / "inventory.json", {"Results": []})
    for name in ("HARDWARE-ACCEPTANCE.md", "RELEASE_NOTES.md"):
        (folder / name).write_text("Synthetic documentation fixture\n")
    return digest


class Candidate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        self.digest = fixture(self.folder)

    def verify(self):
        return inspect(self.folder, SOURCE, CHECKOUT, VERSION, RUN)

    def modify(self, filename, change):
        path = self.folder / filename
        value = json.loads(path.read_text())
        change(value)
        write(path, value)

    def test_valid(self):
        record = self.verify()
        self.assertEqual(record["ipk_sha256"], self.digest)
        self.assertEqual(record["hardware_acceptance"], "NOT_RUN")
        self.assertEqual(record["native_advisory_coverage"], "PARTIAL")

    def test_manifest(self):
        self.modify(f"{APP}.manifest.json", lambda x: x.update(rootRequired=True))
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.verify()

    def test_source(self):
        with self.assertRaisesRegex(ValueError, "source identity"):
            inspect(self.folder, CHECKOUT, CHECKOUT, VERSION, RUN)

    def test_rebuild_mismatch(self):
        self.modify("repro-report.json", lambda x: x["hashes_b"].update(ipk_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "rebuild digest"):
            self.verify()

    def test_osv_candidate(self):
        self.modify("osv-native-advisories.json", lambda x: x["components"][0]["candidates"].append({"withdrawn": None}))
        with self.assertRaisesRegex(ValueError, "active OSV"):
            self.verify()

    def test_wrong_report(self):
        self.modify("coverage.json", lambda x: x.update(sbom_sha256="0" * 64))
        with self.assertRaisesRegex(ValueError, "not bound"):
            self.verify()

    def test_unexpected_file(self):
        (self.folder / "extra").write_text("unexpected")
        with self.assertRaisesRegex(ValueError, "inventory"):
            self.verify()

    def test_verify_owner_hash_and_record(self):
        base = [sys.executable, str(SCRIPT)]
        args = [str(self.folder), "--source", SOURCE, "--checkout", CHECKOUT,
                "--version", VERSION, "--run-id", RUN]
        subprocess.run(base + ["assemble"] + args, check=True, capture_output=True)
        for digest, expected in ((self.digest, 0), ("0" * 64, 1)):
            result = subprocess.run(base + ["verify"] + args + ["--approved-sha256", digest],
                                    capture_output=True)
            self.assertEqual(result.returncode == 0, expected == 0)
        self.modify("CANDIDATE.json", lambda x: x.update(hardware_acceptance="PASS"))
        result = subprocess.run(base + ["verify"] + args + ["--approved-sha256", self.digest],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
