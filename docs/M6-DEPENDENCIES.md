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

## Round 3 — json-c 0.19 with upstream memory fixes

Use the official 0.19 release archive and SHA256 from the json-c project. Do not ship the unpatched release: four upstream commits fix double destructor calls, release-build memory leaks, userdata lifetime and return semantics of json_object_put. Apply the exact vendored upstream diffs in the order used by PTXdist, with SHA256 checks and no fuzzy patch matching. The lock, receipt and SBOM carry the upstream commit IDs and patch hashes. Cross-build retains static library and no apps/tests. Host acceptance builds the actual patched 0.19 source in Release with ASan/LSan and tests nested container deallocation, single destructor calls and reference-count return semantics; system json-c is not the tested library. No claim of complete memory-safety or CVE coverage. Device acceptance remains pending.

Sources: https://github.com/json-c/json-c/wiki ; https://www.mail-archive.com/ptxdist@pengutronix.de/msg27663.html ; https://github.com/json-c/json-c/commit/69be99ef8e99d811d7810bdf75864ae800a67e50

## Round 4 — libevent 2.1.13-stable

Update only libevent 2.1.12 to 2.1.13-stable (2026-07-01), not the 2.2 alpha series. The upstream stable security release fixes eight CVEs across evbuffer/bufferevent, evtag/evrpc, evhttp and evdns; applicability to Hotaru's linked call paths is not established by this version bump. Pin the official release archive SHA256 (matches Buildroot and Debian security source metadata), with no independent signature verification. Preserve static archive, disabled TLS backends and disabled target tests/samples/benchmarks. Validate staged version header and source hash, and test the actual release static archive on host with loopback UDP read and timer event dispatch and header/runtime version equality. Hardware PSN hole-punching/Remote Play regression is still required. No merge or release.

Sources: https://github.com/libevent/libevent/releases/tag/release-2.1.13-stable ; https://lists.buildroot.org/pipermail/buildroot/2026-July/805974.html ; https://tracker.debian.org/news/1796726/accepted-libevent-2113-stable-1deb13u1-source-into-stable-security/

## Round 5 — Opus 1.6.1

Use the official Xiph release archive and published SHA256. Keep static/PIC build, explicitly disable optional DRED, deep PLC, OSCE and OSCE training data; preserve ordinary Opus codec and existing sample-rate/channel semantics. Check staged pkg-config version, source checksum, and static host codec round-trip (48 kHz stereo, 20 ms frames, packet loss concealment and recovery). No independent signature verification; TV audio performance and latency remain hardware gates. No merge or release.

Source: https://opus-codec.org/news/

## Round 6 — MiniUPnPc 2.3.5

Use the official 2026-11-16 release archive, SHA256 recorded by FreeBSD Ports. Preserve static-only build, no samples/tests installed. Pinned libchiaki already selects the seven-argument UPNP_GetValidIGD for API >=18; 2.3.5 advertises API 21. Keep existing acceptance of status 1 only: the previous 2.2.7 implementation also required a non-reserved WAN address for status 1. No modification of libchiaki or live router settings. Check staged software and API versions, source hashes and receipt. Host test uses actual static archive against a loopback-only fake IGD and exercises XML/SOAP plus public/private/disconnected status classification, not live discovery or port mapping. Hardware NAT/hole-punch and PSN regression still required. No independent signature verification. No merge or release.

Sources: https://miniupnp.tuxfamily.org/files/ ; https://cgit.freebsd.org/ports/commit/net?id=34cd89a10d4454ed47d6644384170ee8ec6f1b7f ; https://github.com/chiaki-ng/chiaki-ng/blob/43728af2e639fecb8a7af1cd68c29820a40de973/lib/src/remote/holepunch.c

## Round 7 — toolchain evidence and native scanner coverage

Collect official release API asset digests for existing SDK/ares tags and both ARM64 hosts, falling back to hashing bytes if GitHub has no published digest. This observation job never extracts or executes the archives and is not an independent signature check. Do not treat observed hashes as enforced until reviewed and committed to the installer. Record exact host Python resolver versions from ARM CI; pin reviewed versions in the next commit. Native SBOM scan consumes the actual same-run ARM build's CycloneDX and checks checkout/IPK checksum metadata and lock component identities before scanning. Report inventory recognition separately from advisory findings, with a known-vulnerable synthetic generic/Conan control; control is not part of the shipped inventory. Generic PURLs stay truthful. Findings and coverage gaps remain report-only; scanner execution and provenance mismatches fail. Zero findings does not establish CVE absence. No merge or release.

### Round 7 evidence and enforcement

CI 47125240684 observed both SDK tarball digests by downloading bytes without execution; ares asset digests were published by GitHub, with Linux matching the existing pin. Lock all four host/component archives in sdk-lock.json (asset ID, tag, digest, size, evidence method). Verify before extraction, record a local installed-tree consistency receipt after relocation, check before reuse and before sourcing or executing SDK tools, and invalidate staging/SDK cache keys on lock changes. Reject unverified existing installations without deleting them. Six offline SDK negative/positive tests; actual Linux ARM installation in CI. macOS archive identity pinned but execution not yet tested on macOS. No independent signatures or signed installed-tree attestation.

ARM build 47125240684 observed Python 3.12.3, grpcio/grpcio-tools 1.86.0, protobuf 7.36.2, typing_extensions 4.16.0, libprotoc 35.1. Pin exact Python package versions, use official PyPI binary wheels only, no dependency resolution, check the installed versions/dependency consistency and protoc version. Wheel hashes and host OS package/runner image versions are not yet fully pinned, so byte-for-byte reproducibility is not established.

Native Trivy scan 47125240684: actual generic inventory recognition 0/11, generic vulnerable OpenSSL control not detected, Conan control detected CVE-2022-0778. Scanner execution PASS is not coverage PASS; native advisory coverage UNPROVEN and remains an M7 gap. Do not misrepresent source-built libraries as Conan packages. Need verified upstream advisory matching per component before release. Report remains attached to every CI run.

## Round 8 — hash-locked generator wheels and clean-build comparison

Use CPython 3.12 as observed in the Linux ARM CI and pin seven official PyPI wheel SHA256 values (Linux glibc ARM64 and macOS universal2 for grpcio, grpcio-tools and protobuf; platform-independent typing_extensions). No sdists, dependency resolution, old version-only venv reuse or wheel cache. Verify pip's installation report against the lock. Python patch/interpreter and host OS packages are not fully content-pinned. No independent publisher-attestation verification. Source: https://pypi.org/project/grpcio/1.86.0/ ; https://pypi.org/project/grpcio-tools/1.86.0/ ; https://pypi.org/project/protobuf/7.36.2/ ; https://pypi.org/project/typing-extensions/4.16.0/ .

Two separate GitHub-hosted Linux ARM runners build the exact same checkout/app version with both SDK and staging caches disabled, SOURCE_DATE_EPOCH from the checkout commit, UTC and C locale. Compare actual raw ELF/IPK SHA256, packaged ELF, sorted payload/control member content/mode/ownership and archive inventory. Record runner image/tool metadata and input identities. Comparison failure due to input mismatch is blocking; observed output differences are reported explicitly (not yet a reproducibility gate) until investigated. This is repeatability across two runs of the current hosted runner class, not a hermetic or independently audited supply chain. No merge/release.

### Round 8A — measured baseline and deterministic archive envelopes

CI 47136800261 independent clean builds: identical ELF and packaged ELF SHA256 `8449d0c675ade9c758fb1564b07e2fe3c0470171a13d1e5441d7c21433cf29e5`, identical normalized payload and control, no observed runner metadata differences. Raw IPK, all eleven staged static ar archives and SBOM hashes differ. Upstream ares-cli-rs v0.7.0 uses SystemTime::now for ar and GNU tar metadata and file mtimes for app members; SOURCE_DATE_EPOCH alone does not control it. Normalize only archive envelope timestamps/ownership for static ar (member content, modes, offsets and symbol tables unchanged), and timestamps/gzip metadata for generated IPK (tar semantics and ar permissions/owners unchanged). Normalize LVGL archive before linking; static archives before link tests and receipt. Preserve existing ares package layout, including existing directory permissions; no application content changes. Validate original/normalized semantics and idempotence; test long GNU tar names and invalid inputs. CI now requires all clean-build output hashes to match, not only successful comparison. No byte-for-byte result until new CI completes. Upstream sources: https://github.com/webosbrew/ares-cli-rs/blob/v0.7.0/ares-package/src/main.rs and https://github.com/webosbrew/ares-cli-rs/blob/v0.7.0/ares-package/src/packaging/data.rs . No merge or release.
