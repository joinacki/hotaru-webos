"""One reviewed historical Hotaru package; never a general scanner waiver."""
from collections import Counter
import hashlib
import json
import subprocess

SOURCE = "bef3369524ceccb0a2fdc8b7c5250923fb17e1a7"
RUN = "50890030608"
VERSION = "0.3.63"
IPK = "de68fd818edd1a76dce7bf96535cf2529038699a7799e72fd283f1aa00868ea2"
CANDIDATE = "b70ce228102c7ecbad25b70cc94076f3b608eacd90c40bde1016a5c2dc21dd7f"
INVENTORY = "845c15c4947c98e4fd3847cfd6273507a98432f6eb177e161ca77714f5208d69"
# Only these release verification changes may differ from the accepted source.
RELEASE_PATHS = {
    ".github/workflows/release.yml", "scripts/candidate_bundle.py",
    "scripts/historical_promotion.py", "tests/baseline/test_candidate_bundle.py",
    "RELEASE_PROCESS.md",
}
# All findings are genuine desktop Dockerfile misconfigurations. The reviewed
# webOS CI/build scripts never invoke these recipes or stage scripts/ into IPK.
# Tuple order: DS-0002 root, DS-0017 apt update, DS-0029 recommends, DS-0010 sudo.
REVIEWED_COUNTS = {
    "bionic": (1, 2, 2, 0), "bullseye": (1, 1, 1, 0),
    "focal": (1, 2, 2, 0), "jammy": (1, 2, 2, 0), "qt6": (1, 2, 3, 14),
}
RULES = (("DS-0002", "HIGH"), ("DS-0017", "HIGH"),
         ("DS-0029", "HIGH"), ("DS-0010", "CRITICAL"))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def verify_tree(root):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args])
    git("merge-base", "--is-ancestor", SOURCE, "HEAD")
    paths = git("diff", "--no-renames", "--name-only", "-z", SOURCE, "HEAD")
    changed = {p.decode("utf-8") for p in paths.split(b"\0") if p}
    require(changed == RELEASE_PATHS, "historical promotion release-only tree mismatch")


def verify_findings(inventory):
    expected = Counter()
    for distro, counts in REVIEWED_COUNTS.items():
        for (rule, severity), count in zip(RULES, counts):
            if count:
                expected[("chiaki-ng/scripts/Dockerfile." + distro, rule, severity, "FAIL")] = count
    observed = Counter()
    for target in inventory["Results"]:
        require(not target.get("Vulnerabilities"), "historical inventory vulnerability")
        for finding in target.get("Misconfigurations", []) or []:
            observed[(target["Target"], finding["ID"], finding["Severity"], finding["Status"])] += 1
    require(observed == expected, "historical reviewed findings mismatch")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify_historical(root, folder, record):
    require((record["source_commit"], record["checkout_commit"], record["ci_run_id"],
             record["version"], record["ipk_sha256"]) == (SOURCE, SOURCE, RUN, VERSION, IPK),
            "historical candidate identity mismatch")
    require(digest(folder / "CANDIDATE.json") == CANDIDATE and
            digest(folder / "inventory.json") == INVENTORY,
            "historical reviewed evidence digest mismatch")
    require(record["trivy_inventory_counts"] == {"Vulnerabilities": 0, "Misconfigurations": 38}
            and record["native_trivy_findings"] == 0 and record["native_active_osv_candidates"] == 0,
            "historical advisory findings mismatch")
    verify_findings(json.loads((folder / "inventory.json").read_text(encoding="utf-8")))
    verify_tree(root)
