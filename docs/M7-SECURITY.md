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


## Round 2 — initial upstream cross-check and application PSN HTTPS

2026-12-03: upstream curl 8.23.0 version advisory lists zero published issues; OpenSSL 3.5.10 is the 1 Dec 2026 security release; nanopb 0.4.9.2 release explicitly includes GHSA-p24j-vqcp-x988 and GHSA-9w99-4pfq-6396 fixes; libevent 2.1.13 contains stable security fixes; MiniUPnPc 2.3.5 is the latest listed client source release, supported 2.3.x; Opus 1.6.1 and json-c 0.19 upstream release notes reviewed. These are point-in-time release/advisory checks, not complete per-CVE applicability audits. No additional upgrade selected on this evidence. LVGL, chiaki-ng, jerasure and gf-complete remain for deeper source/advisory review; patched json-c remains manually reviewed per finding. Preserve OSV/Trivy partial coverage status.

Sources: https://curl.se/docs/vuln-8.23.0.html ; https://www.openssl-library.org/news/openssl-3.5-notes/index.html ; https://github.com/nanopb/nanopb/releases ; https://github.com/libevent/libevent/releases ; https://miniupnp.tuxfamily.org/files/ ; https://github.com/miniupnp/miniupnp/security ; https://opus-codec.org/news/ ; https://github.com/json-c/json-c/releases .

Application OAuth token and account requests now share a fail-closed TLS policy: HTTPS only, TLS >=1.2, peer and hostname verification, no partial-chain trust, no redirects, no verbose output, bounded connect/total time and response size (64 KiB), check all transfer setup results. Preserve existing SDK trust store (no custom CA injection in production). Encode account token as a single URL path segment; do not log URL or body. Reject oversized/embedded-NUL/non-string JSON token strings instead of silently truncating. Clear HTTP buffers and temporary escaped URL. Test trusted, untrusted, wrong hostname, redirect, cleartext protocol and oversized response against loopback-only HTTPS on host libcurl; actual pinned ARM libcurl compilation and reproducibility CI separate. No live Sony calls in tests. Pinned libchiaki websocket source explicitly verifies peer/host and uses NO_PARTIALCHAIN on AIA recovery, but all libchiaki HTTP/AIA code and external logs still need deeper audit. No claims of complete runtime TLS or credential clearance. Config file predictable temp name and symlink handling identified for next round. No change to on-disk credential format or controller privileges. Hardware PSN sign-in and streaming NOT_RUN.

## Round 3 — private config and diagnostic safety

Pin the final app config directory by descriptor, require owner and no group/other write permissions, normalize mode to 0700. Use openat/fstatat/renameat, no final symlink traversal, reject hardlinks/nonregular/foreign-owner/group-writable files, cap config read size at 128 KiB, migrate existing owner-owned readable 0644 files to 0600 before reading, exclusive temp creation and fsync/atomic rename/directory sync. Unsafe explicit/default directory fails closed without silent fallback; fallback only when neither HOME nor explicit path exists. Parent path trust remains launcher-provided; does not defend against the same UID/root or provide encryption at rest. Existing file format and application identity unchanged. Existing legacy .tmp not deleted or opened. Log open checks regular owner single-link file before truncating, 0600; no raw launch arguments or SDL keyboard/text payloads; suppress known secret markers, multiline and libchiaki raw protocol dumps at every level, including probe. Suppression is defense-in-depth, not guaranteed redaction of arbitrary encodings. Tests use synthetic data only. Real LG jail paths/permissions, PSN persistence and prior log cleanup require device acceptance; no controller privilege change or release.

## Round 4 — evdev access and IPK permission inventory

Use exact event[0-9]+ basenames, bounded path construction, lstat + O_NOFOLLOW + fstat identity checks (device, inode, rdev and type) for primary/touch/motion opens and health checks. Production accepts character nodes only; FIFO support explicitly compiled in standalone/mock host tests and forbidden with HOTARU_HAVE_NDL. Open primary read-only until classified as a gamepad and advertising FF_RUMBLE; only then reopen the same node writable, falling back to input-only if denied. Existing Bluetooth DualSense identity checks, LS2 fixed endpoint and sibling matching unchanged; no additional permissions, root, chmod or jail escape. LS2 anonymous fallback and device-side policy still require real hardware audit. Sysfs battery read handling remains separate.

IPK policy validates exact owner (data root:5000, control root:root), exact file modes (main 0755, other files 0644), no special bits/links/scripts, exact manifest permission list and allowed paths including directories. ares-cli-rs v0.7.0 intentionally emits 0777 for all directories (including shared ancestors): report every such directory, never imply installed permissions are safe. Do not blindly change these modes because jail HOME is used for persistent config and installed UID/GID/permission behavior has not been measured. Hardware acceptance must inspect effective installed modes and ability to persist credentials, then choose a narrower package directory policy. Source: https://github.com/webosbrew/ares-cli-rs/blob/v0.7.0/ares-package/src/packaging/data.rs . No merge or release.
