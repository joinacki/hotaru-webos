"""Offline SDK lock, archive and local receipt negative checks."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("sdk_lock", ROOT / "scripts/sdk_lock.py")
sdk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sdk)


class SDKReceipt(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tree = self.root / "sdk"
        self.tree.mkdir()
        (self.tree / "compiler").write_bytes(b"compiler")
        self.archive = self.root / "archive"
        self.archive.write_bytes(b"release archive")
        lock = self.root / "lock.json"
        lock.write_text(json.dumps({"schema": 1, "hosts": {sdk.host(): {"sdk": {
            "sha256": hashlib.sha256(self.archive.read_bytes()).hexdigest(),
            "size": self.archive.stat().st_size}}}}))
        p = patch.object(sdk, "LOCK", lock)
        p.start()
        self.addCleanup(p.stop)

    def test_archive_mismatch(self):
        self.archive.write_bytes(b"releasf archive")
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            sdk.archive_check("sdk", self.archive)

    def test_no_receipt(self):
        with self.assertRaisesRegex(ValueError, "unverified SDK"):
            sdk.check("sdk", self.tree)

    def test_valid_and_mutated_file(self):
        sdk.record("sdk", self.tree, self.archive)
        sdk.check("sdk", self.tree)
        (self.tree / "compiler").write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            sdk.check("sdk", self.tree)

    def test_symlink_change(self):
        link = self.tree / "alias"
        link.symlink_to("compiler")
        sdk.record("sdk", self.tree, self.archive)
        link.unlink()
        link.symlink_to("missing")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            sdk.check("sdk", self.tree)

    def test_added_file(self):
        sdk.record("sdk", self.tree, self.archive)
        (self.tree / "extra").write_text("extra")
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            sdk.check("sdk", self.tree)

    def test_mode_change(self):
        sdk.record("sdk", self.tree, self.archive)
        p = self.tree / "compiler"
        p.chmod(p.stat().st_mode ^ 0o100)
        with self.assertRaisesRegex(ValueError, "receipt mismatch"):
            sdk.check("sdk", self.tree)


if __name__ == "__main__":
    unittest.main()
