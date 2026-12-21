# Hotaru Enhanced release promotion

This fork uses one verified CI candidate for installation, not the upstream automatic PR publication process. CI has read-only repository permissions. The retired prerelease and slash-command workflows no longer build or publish PR releases.

## Candidate

On same-repository PRs and pushes to main, the eight software jobs must succeed before the final candidate job runs. Download `hotaru-enhanced-candidate` from that run. It contains the isolated ARM IPK, checksum, webOS manifest, native receipt/SBOM, source and checkout identities, two-build reproducibility report, sanitized Trivy and native advisory reports, release notes and CANDIDATE.json. The latter records all file digests, the exact version and CI run ID. Keep the archive for 30-day artifact expiry. CI version is 0.3.<CI run number>.

Check on LG C5 that PSN sign-in survives a restart and that DualSense haptics and adaptive triggers work, including when the controller is connected after Remote Play starts. Record the TV model, game, exact candidate version and IPK SHA-256. Software PASS does not establish physical acceptance, legal compliance or full advisory coverage. If a merge creates different package bytes or a different checkout, validate the resulting main artifact separately before publication. No public release or tag from CI.

## Explicit publication (only after owner approval)

1. Complete hardware, security findings, effective installed permissions, licensing/source availability and release review. Preserve the AGPL-3.0 with OpenSSL exception and corresponding source, build scripts, pinned submodules/dependency sources, local patches and notices. No claim that presence checks alone establish compliance. Review UI screenshots and notes before distribution.
2. Select a successful main push CI run for the current main commit. Verify the exact IPK SHA256 against the owner-tested artifact. The release workflow rejects PR runs, old commits, failed CI, inconsistent evidence, active OSV candidates and untriaged Trivy findings.
3. An authorized owner may manually dispatch `release.yml` on main with the exact `ci_run_id`, `approved_commit`, `approved_ipk_sha256` and `hardware_accepted=true`. The latter attests completion of hardware AND release review, not an automated hardware test. Draft defaults to true.
4. The read-only verify job downloads and validates the existing bundle. The separate write-enabled publish job does not check out code or rebuild; it verifies the IPK digest and creates a tag v0.3.<CI run number> at the exact approved commit. Existing tags targeting anything else are rejected. The same validated artifact files are attached. A publish failure may leave a tag; retry only with the same verified commit and package. Never silently replace a published tag or IPK.
5. Review the draft, corresponding source and asset identities before public availability. Do not auto-dispatch a release based on a PR comment. The release workflow itself is not live-tested until owner-approved publication; CI tests its structural policy only.

## Coverage and limitations

Native OSV queries cover mapped commits and release-tag proxies with positive control, not all vulnerabilities. Trivy generic C/C++ SBOM recognition remains unproven; scan success does not mean secure. Ares directory modes, anonymous LS2 authorization, AIA trust recovery and complete licensing/source audit require further review. Keep those conditions visible in the acceptance record. No unsupported feature claims or changed root/TV permissions.

The upstream avatar network/cache and image-decoding feature is held outside production pending separate review; host synthetic avatar tests do not imply TV support. The upstream development lab is not in the distributed IPK. No credential export command is enabled. See the reconciliation record in docs/M7-SECURITY.md.
