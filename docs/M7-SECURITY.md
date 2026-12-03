# M7 — Security hardening

Stacked on M6 #20, baseline 0ce618f645e42339b9c2b1f03ee0ef2cb326564b. Tracking #21. No merge or release without owner approval.

## Round 1: native advisory matching

M6 established that Trivy's generic SBOM recognizes 0/11 source-built components. Preserve that truthful SBOM and its scanner diagnostic. Add OSV commit queries against the actual same-run native SBOM, validated against its checkout, IPK metadata and dependency lock. For five Git components, use the actual pinned commits. For six tarball releases, record upstream GitHub release-tag commits (resolved via GitHub commit API), bound to exact archive SHA256/version and any backport commit list. A release tag is a source identity proxy, not an attestation that archive bytes match the git tree. json-c backports require manual candidate applicability review. No claims of complete database coverage.

Use OSV /v1/query with pagination, bounded response size and retries; a known-vulnerable curl 8.3.0 commit must detect CVE-2023-38545 (synthetic control only, not shipped). API, provenance, mapping, pagination or control failures block the job. Empty results mean NO_DATABASE_MATCH, not secure. All active candidate advisories require review (including backports, enabled code paths and upstream advisories); do not suppress findings or treat CI execution as release clearance. Report candidate IDs/aliases and input hashes. Database updates may change results. This is native dependency scope only, not OS/SDK/dynamic libraries or runtime audit.

Sources: https://google.github.io/osv.dev/post-v1-query/ ; https://osv.dev/blog/posts/introducing-broad-c-c%2B%2B-support ; https://curl.se/docs/CVE-2023-38545.html . Release tag mappings are listed in native-advisory-identities.json.

## Subsequent work

- Review candidate advisories and upstream security pages, document disposition and coverage gaps.
- TLS verification/trust store and PSN token lifecycle, storage, redaction.
- Config and temporary path handling, device identity/access and package permissions (including ares-generated directory modes).
- CI supply chain and remaining license/security acceptance.
- Hardware acceptance on LG C5 remains NOT_RUN; no permission expansion or root requirement.
