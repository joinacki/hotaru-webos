"""Reproducible archive envelopes without modifying payloads or permissions."""
import gzip
import importlib.util
import io
from pathlib import Path
import tarfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("archive", ROOT / "scripts/reproducible_archives.py")
ar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ar)


def header(name, timestamp, uid=0, gid=0, mode=0o100644):
    return (name.encode().ljust(16) + ar.decimal(timestamp, 12) +
            ar.decimal(uid, 6) + ar.decimal(gid, 6) + format(mode, "o").encode().ljust(8) +
            b"0         \x60\n")


def tar_blob(timestamp, value=b"payload"):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:", format=tarfile.GNU_FORMAT) as t:
        d = tarfile.TarInfo("usr/palm/applications/demo")
        d.type = tarfile.DIRTYPE
        d.mode = 0o777
        d.uid, d.gid, d.mtime = 0, 5000, timestamp
        t.addfile(d)
        m = tarfile.TarInfo("usr/palm/applications/demo/" + "long" * 40)
        m.mode, m.uid, m.gid, m.mtime = 0o755, 0, 5000, timestamp
        m.size = len(value)
        t.addfile(m, io.BytesIO(value))
    return out.getvalue()


def ipk(timestamp, value=b"payload"):
    return ar.ar_pack([(header("debian-binary", timestamp), b"2.0\n"),
                       (header("control.tar.gz", timestamp), gzip.compress(tar_blob(timestamp), mtime=timestamp)),
                       (header("data.tar.gz", timestamp), gzip.compress(tar_blob(timestamp, value), mtime=timestamp))])


class ArchiveTests(unittest.TestCase):
    def test_static_metadata_only(self):
        a = ar.ar_pack([(header("/", 5), b"index"),
                        (header("member.o/", 123, 1000, 1000), b"object")])
        b = ar.ar_pack([(header("/", 9), b"index"),
                        (header("member.o/", 987, 1001, 1002), b"object")])
        self.assertNotEqual(a, b)
        self.assertEqual(ar.static_archive(a), ar.static_archive(b))
        self.assertEqual(ar.static_archive(ar.static_archive(a)), ar.static_archive(a))

    def test_static_object_difference_preserved(self):
        a = ar.ar_pack([(header("member.o/", 2), b"object1")])
        b = ar.ar_pack([(header("member.o/", 3), b"object2")])
        self.assertNotEqual(ar.static_archive(a), ar.static_archive(b))

    def test_ipk_determinism_and_semantics(self):
        a, b = ipk(100), ipk(200)
        result = ar.ipk_archive(a, 50)
        self.assertNotEqual(a, b)
        self.assertEqual(result, ar.ipk_archive(b, 50))
        self.assertEqual(result, ar.ipk_archive(result, 50))
        old = list(ar.ar_members(a))
        new = list(ar.ar_members(result))
        self.assertEqual(ar.tar_semantics(gzip.decompress(old[2][1])),
                         ar.tar_semantics(gzip.decompress(new[2][1])))

    def test_ipk_payload_difference_preserved(self):
        self.assertNotEqual(ar.ipk_archive(ipk(100, b"first"), 50),
                            ar.ipk_archive(ipk(100, b"second"), 50))

    def test_invalid_archive(self):
        with self.assertRaises(ValueError):
            ar.static_archive(b"!<thin>\n")
        with self.assertRaises(ValueError):
            ar.ipk_archive(ar.ar_pack([(header("bad", 1), b"bad")]), 50)

    def test_unsafe_tar(self):
        out = io.BytesIO()
        with tarfile.open(fileobj=out, mode="w:", format=tarfile.GNU_FORMAT) as t:
            m = tarfile.TarInfo("../escape")
            t.addfile(m, io.BytesIO())
        with self.assertRaisesRegex(ValueError, "unsafe"):
            ar.normalize_tar(out.getvalue(), 50)


if __name__ == "__main__":
    unittest.main()
