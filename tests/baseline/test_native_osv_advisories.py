"""Offline checks for advisory identity and OSV response integrity."""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import native_osv_advisories as osv

LOCK = json.loads((ROOT / "native-dependencies.lock.json").read_text())
MAPPING = json.loads((ROOT / "native-advisory-identities.json").read_text())
RECORD = {"id": "OSV-test", "aliases": ["CVE-2023-38545"], "modified": "2026-01-01T00:00:00Z"}
COMMIT = "a" * 40


class AdvisoryTests(unittest.TestCase):
    def test_inventory(self):
        rows = osv.identities(LOCK["components"], MAPPING)
        self.assertEqual(len(rows), len(LOCK["components"]))
        self.assertEqual(sum(r["identity"] == "release-tag proxy" for r in rows), 6)

    def test_stale_release_hash(self):
        m = copy.deepcopy(MAPPING)
        m["release_commit_mappings"][0]["archive_sha256"] = "0" * 64
        with self.assertRaisesRegex(ValueError, "stale release mapping"):
            osv.identities(LOCK["components"], m)

    def test_missing_mapping(self):
        m = copy.deepcopy(MAPPING)
        m["release_commit_mappings"].pop()
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            osv.identities(LOCK["components"], m)

    def test_patches_bound(self):
        m = copy.deepcopy(MAPPING)
        next(r for r in m["release_commit_mappings"] if r["name"] == "json-c")["patch_commits"] = []
        with self.assertRaisesRegex(ValueError, "stale release mapping"):
            osv.identities(LOCK["components"], m)

    def test_pagination(self):
        requests = []
        def request(p):
            requests.append(p)
            return {"vulns": [RECORD], "next_page_token": "next"} if len(requests) == 1 else {"vulns": [RECORD]}
        self.assertEqual(len(osv.query(COMMIT, request)), 1)
        self.assertEqual(requests[1]["page_token"], "next")

    def test_pagination_loop(self):
        with self.assertRaisesRegex(ValueError, "pagination"):
            osv.query(COMMIT, lambda _: {"next_page_token": "same"})

    def test_empty_is_not_coverage(self):
        self.assertEqual(osv.query(COMMIT, lambda _: {}), [])

    def test_bad_schema(self):
        with self.assertRaisesRegex(ValueError, "schema"):
            osv.query(COMMIT, lambda _: {"error": "unavailable"})

    def test_control(self):
        self.assertTrue(osv.positive_control(MAPPING["positive_control"], lambda _: {"vulns": [RECORD]})["detected"])
        with self.assertRaisesRegex(ValueError, "positive control"):
            osv.positive_control(MAPPING["positive_control"], lambda _: {})

    def test_withdrawn_control(self):
        with self.assertRaisesRegex(ValueError, "positive control"):
            osv.positive_control(MAPPING["positive_control"], lambda _: {"vulns": [dict(RECORD, withdrawn="2026-01-02")]})


if __name__ == "__main__":
    unittest.main()
