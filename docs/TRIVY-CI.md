# Trivy CI baseline

A separate Linux x64 GitHub-hosted CI job scans the checked-out project and initialized chiaki-ng submodule on existing PR and main-push triggers. No self-hosted runner, secrets, write permissions, or new GitHub release. The scanner is Trivy v0.77.0, pinned to the official release archive SHA256 c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6 (GitHub release asset metadata, 2026-12-03). Install directly, verify before extraction, pin checkout and upload actions to commit SHAs, disable telemetry and version checks. DB/checks updates remain enabled. A checksum pinned from release metadata is not an independent signature verification.

Policy:
- Vulnerability and misconfiguration HIGH/CRITICAL findings are report-only for the first baseline, including unfixed findings. Scanner execution failures still fail CI. Review baseline before enabling a vulnerability gate; no blanket CVE suppressions.
- Secrets are blocking at all severities. Never publish raw secret JSON or matching lines; remove the private temporary report. Review any positives privately. The public artifact contains only vulnerability/configuration identifiers and remediation metadata.
- Report retention 7 days. No SARIF upload, token escalation, release or change to runtime code.

Coverage limitations: filesystem scanning is not a full C/C++ SAST or a complete native binary inventory. Direct tarball/static dependencies (OpenSSL, curl, miniupnpc, LVGL, etc.) may be invisible to Trivy without a supported manifest/SBOM. It does not scan the final ARM IPK or installed webOS firmware, nor Git history. Build-derived SBOM and native CVE triage belong to M6/M7. Existing clang-tidy and test gates remain independent. Do not equate a successful scanner run or zero findings with a secure package.

References:
- https://github.com/aquasecurity/trivy/releases/tag/v0.77.0
- https://github.com/aquasecurity/trivy/discussions/10425
- https://trivy.dev/docs/latest/references/configuration/cli/trivy_filesystem/
