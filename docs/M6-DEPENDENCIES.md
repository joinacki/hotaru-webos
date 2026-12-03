# M6 — dependency modernization, round 1

Base: integration PR #18, b071e1abe8c27ee69274e0cd38cfae6bd43918f6. This round updates only OpenSSL 3.2.1 -> 3.5.10 LTS (2026-12-01), supported through 2030-04-08. Archive SHA256 from the official GitHub release asset metadata; not independent signature verification. Preserve static/no-shared/no-module/no-async configuration, certificate paths, and target glibc ABI. All other runtime dependency versions unchanged.

Native lock records the actual five tarball inputs, five gitlinks (including libchiaki), and LVGL commit. Build checks source tarball hashes, actual submodule commits, staged OpenSSL headers, link list and static archive hashes; cache key covers lock and receipt tool. Cached receipt checked before packaging. The final linker command must match the locked archive set including LVGL. Generate CycloneDX 1.5 SBOM with component source identities, archive SHA256 properties, binary and IPK hashes. This is static-linked library inventory (not comprehensive SBOM for vendored C/fonts, host build tools or firmware). Generic purls may not be recognized by vulnerability databases. No claim of CVE coverage or complete license audit; add Trivy SBOM matching/coverage triage next. SDK digest remains unverified. Receipt is not signed provenance. The source tag for LVGL is fetched then checked against the exact locked commit; mismatch fails closed.

Next: curl, json-c, libevent, opus and miniupnpc independently; pin host toolchain/Python inputs; validate native vulnerability coverage. Actual PSN authentication, Remote Play, M1–M5, latency and TLS compatibility require owner testing on C5. No merge/release.

Sources:
- https://openssl-library.org/source/
- https://openssl-library.org/roadmap/
- https://github.com/openssl/openssl/releases/tag/openssl-3.5.10

## Round 2 — curl 8.23.0 candidate

Update curl 8.11.1 to 8.23.0 (2026-10-14). Use the official release tar.xz with SHA256 pinned from Buildroot's published PGP-verified release hash; this pipeline does not independently verify the PGP signature. The original chiaki-ng gitlink and nested curl checkout remain unchanged, but the nested checkout is not compiled: the build copy points to the verified release source. Preserve static OpenSSL, HTTP(S)/WS(S), CA bundle/path, original optional dependency policy and webOS ABI. Stage matching curl headers and license; verify source hash, header version and linked archive receipt. Rebuild chiaki CMake tree if curl source hash changes. Hardware PSN/TLS/WebSocket acceptance still required. No merge or release.

Sources: https://curl.se/docs/changes.html and https://lists.busybox.net/pipermail/buildroot/2026-October/814216.html
