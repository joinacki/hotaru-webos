"""Query OSV by source commits for the actual same-run linked native SBOM.

Release-tag mapping is a proxy for the checksum-pinned archive, not proof of
byte-equivalence. Local backports are not automatically evaluated.
No findings means no database match, never a proof of safety.
"""
import datetime
import json
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

from native_sbom_coverage import validate, sha

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.osv.dev/v1/query"
LIMIT = 16 * 1024 * 1024
HEX = re.compile(r"[0-9a-f]{40}")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text())


def identities(components, mapping):
    require(mapping["schema"] == 1, "unsupported advisory mapping schema")
    rows = mapping["release_commit_mappings"]
    by_name = {r["name"]: r for r in rows}
    require(len(by_name) == len(rows), "duplicate release mapping")
    require(set(by_name) == {c["name"] for c in components if "download" in c},
            "release mapping inventory mismatch")
    output = []
    for c in components:
        row = {"name": c["name"], "version": c["version"]}
        patches = [p["commit"] for p in c.get("patches", [])]
        if "download" in c:
            r = by_name[c["name"]]
            require(r["version"] == c["version"] and r["archive_sha256"] == c["sha256"]
                    and r["patch_commits"] == patches, "stale release mapping: " + c["name"])
            require(r["repository"].startswith("https://github.com/") and r["tag"],
                    "invalid release repository/tag")
            row.update(commit=r["commit"], repository=r["repository"], tag=r["tag"],
                       identity="release-tag proxy", archive_sha256=c["sha256"])
        else:
            require(c["path"] and c["commit"], "missing git identity")
            row.update(commit=c["commit"], path=c["path"], identity="pinned source commit")
        require(HEX.fullmatch(row["commit"]), "invalid source commit")
        row["patch_commits"] = patches
        output.append(row)
    require(len({r["name"] for r in output}) == len(output), "duplicate component")
    return output


def post(payload):
    request = urllib.request.Request(API, data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "hotaru-native-advisories/1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                require(response.geturl() == API, "unexpected OSV endpoint")
                data = response.read(LIMIT + 1)
                require(len(data) <= LIMIT, "oversized OSV response")
                return json.loads(data)
        except (urllib.error.URLError, TimeoutError) as error:
            if isinstance(error, urllib.error.HTTPError) and error.code not in (429, 500, 502, 503, 504):
                raise
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def query(commit, request=post):
    require(HEX.fullmatch(commit), "invalid query commit")
    found = {}
    seen = set()
    token = None
    for _ in range(50):
        payload = {"commit": commit}
        if token:
            payload["page_token"] = token
        response = request(payload)
        require(isinstance(response, dict) and set(response) <= {"vulns", "next_page_token"},
                "unexpected OSV response schema")
        vulns = response.get("vulns", [])
        require(isinstance(vulns, list), "invalid OSV vulnerability list")
        for record in vulns:
            require(isinstance(record, dict) and isinstance(record.get("id"), str)
                    and bool(record["id"]) and isinstance(record.get("modified"), str),
                    "invalid OSV record")
            aliases = record.get("aliases", [])
            require(isinstance(aliases, list) and all(isinstance(a, str) for a in aliases),
                    "invalid aliases")
            entry = {"id": record["id"], "aliases": sorted(set(aliases)),
                     "modified": record["modified"], "withdrawn": record.get("withdrawn"),
                     "url": "https://osv.dev/vulnerability/" + record["id"]}
            if entry["id"] in found:
                require(found[entry["id"]] == entry, "inconsistent duplicate advisory")
            found[entry["id"]] = entry
        token = response.get("next_page_token")
        if not token:
            return sorted(found.values(), key=lambda x: x["id"])
        require(isinstance(token, str) and token not in seen, "invalid OSV pagination")
        seen.add(token)
    raise ValueError("OSV pagination exceeded limit")


def positive_control(control, request=post):
    results = query(control["commit"], request)
    expected = control["expected_alias"]
    require(any(not v["withdrawn"] and (expected == v["id"] or expected in v["aliases"])
                for v in results), "OSV known-vulnerable positive control not detected")
    return {"commit": control["commit"], "expected_alias": expected, "detected": True}


def main():
    folder, out = map(Path, sys.argv[1:3])
    out.mkdir(parents=True, exist_ok=True)
    bomfile, bom, ipkhash = validate(folder)
    lock = read(ROOT / "native-dependencies.lock.json")
    mappingfile = ROOT / "native-advisory-identities.json"
    mapping = read(mappingfile)
    rows = identities(lock["components"], mapping)
    control = positive_control(mapping["positive_control"])
    for row in rows:
        row["candidates"] = query(row["commit"])
        active = [v for v in row["candidates"] if not v["withdrawn"]]
        row["status"] = "REVIEW_REQUIRED" if active else "NO_DATABASE_MATCH"
        row["coverage"] = "PARTIAL"
        row["patch_applicability"] = "REVIEW_REQUIRED" if row["patch_commits"] else "NOT_EVALUATED"
        print(f'{row["name"]}: {row["status"]}, {len(active)} active candidate records')
        for v in active:
            print("  " + v["id"] + " aliases=" + ",".join(v["aliases"]))
    report = {"schema": 1, "endpoint": API,
              "queried_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "sbom_sha256": sha(bomfile), "ipk_sha256_metadata": ipkhash,
              "mapping_sha256": sha(mappingfile), "positive_control": control,
              "components": rows, "query_execution": "PASS",
              "coverage": "PARTIAL", "policy": "candidate triage required before release"}
    (out / "osv-native-advisories.json").write_text(json.dumps(report, indent=2) + "\n")
    candidates = sum(sum(not v["withdrawn"] for v in row["candidates"]) for row in rows)
    print(f"OSV_NATIVE_COMPONENTS_QUERIED={len(rows)}/{len(bom['components'])}")
    print(f"OSV_NATIVE_ACTIVE_CANDIDATE_RECORDS={candidates}")
    print("OSV_POSITIVE_CONTROL=PASS")
    print("OSV_NATIVE_QUERY_EXECUTION=PASS")
    print("OSV_NATIVE_COVERAGE=PARTIAL")


if __name__ == "__main__":
    main()
