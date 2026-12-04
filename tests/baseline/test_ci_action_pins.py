"""Prevent mutable external actions in the reviewed CI/release/build workflows."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[2]
FILES = (".github/workflows/ci.yml", ".github/workflows/release.yml",
         ".github/actions/build-ipk/action.yml")


def check(text):
    count = 0
    for line in text.splitlines():
        match = re.match(r"^\s*(?:-\s*)?uses:\s*(\S+)", line)
        if not match:
            continue
        value = match[1].strip("'\"")
        if value.startswith("./"):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}", value):
            raise ValueError("unlocked external action: " + value)
        count += 1
    return count


class Pins(unittest.TestCase):
    def test_reviewed_workflows(self):
        for name in FILES:
            self.assertGreater(check((ROOT / name).read_text()), 0)

    def test_retired_publication_paths(self):
        for name in ("prerelease.yml", "slash-command.yml"):
            text = (ROOT / ".github/workflows" / name).read_text()
            self.assertEqual(check(text), 0)
            for forbidden in ("contents: write", "actions: write", "pull-requests: write",
                              "gh workflow run", "gh release create", "git push", "uses:"):
                self.assertNotIn(forbidden, text)

    def test_release_separates_verification_and_write(self):
        text = (ROOT / ".github/workflows/release.yml").read_text()
        verify, publish = text.split("\n  publish:\n")
        self.assertNotIn("contents: write", verify)
        self.assertIn("needs: verify", publish)
        self.assertNotIn("actions/checkout", publish)
        self.assertNotIn("build-ipk", text)
        self.assertIn("candidate_bundle.py verify", verify)
        self.assertIn("sha256sum --check --strict", publish)
        self.assertIn("test \"$ACCEPTED\" = true", verify)

    def test_negative(self):
        for value in ("actions/checkout@v4", "owner/action@main", "docker://alpine:latest"):
            with self.assertRaises(ValueError):
                check("      - uses: " + value)

    def test_local(self):
        self.assertEqual(check("    uses: ./.github/actions/build-ipk"), 0)


if __name__ == "__main__":
    unittest.main()
