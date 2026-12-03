"""Fail closed on altered wheel evidence and distinguish raw from normalized repeatability."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


wheel = load("host_python_lock")
repro = load("compare_clean_builds")


class Acceptance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.lock = self.root / "lock"
        self.lock.write_text("demo==1.0 --hash=sha256:" + "a" * 64 + "\n")
        self.report = self.root / "report"
        self.entry = {"metadata": {"name": "demo", "version": "1.0"},
                      "download_info": {"url": "https://files.pythonhosted.org/demo.whl",
                                        "archive_info": {"hashes": {"sha256": "a" * 64}}}}

    def check(self, entries):
        self.report.write_text(json.dumps({"install": entries}))
        wheel.verify(self.lock, self.report, installed=lambda _: "1.0")

    def test_valid(self):
        self.check([self.entry])

    def test_changed_hash(self):
        self.entry["download_info"]["archive_info"]["hashes"]["sha256"] = "b" * 64
        with self.assertRaisesRegex(ValueError, "wheel identity mismatch"):
            self.check([self.entry])

    def test_missing(self):
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.check([])

    def test_wrong_url(self):
        self.entry["download_info"]["url"] = "https://example.invalid/demo.whl"
        with self.assertRaisesRegex(ValueError, "unexpected wheel"):
            self.check([self.entry])

    def test_raw_mismatch_not_normalized_mismatch(self):
        outputs = {k: "a" for k in ("elf_sha256", "packaged_elf_sha256", "ipk_sha256", "sbom_sha256")}
        outputs.update({k: {} for k in ("native_archives", "payload", "control", "outer_members")})
        a = {"schema": 1, "inputs": {"checkout": "a"}, "environment": {}, "outputs": outputs}
        b = json.loads(json.dumps(a))
        b["outputs"]["ipk_sha256"] = "b"
        repro.compare(a, b, self.report)
        result = json.loads(self.report.read_text())
        self.assertEqual(result["raw_ipk_repeatability"], "MISMATCH")
        self.assertTrue(result["matches"]["payload"])
        b["inputs"]["checkout"] = "b"
        with self.assertRaisesRegex(ValueError, "inputs differ"):
            repro.compare(a, b, self.report)


if __name__ == "__main__":
    unittest.main()
