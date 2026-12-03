# M0 baseline acceptance

Baseline: upstream `49b976cad3d56ebfe568ff32046381ae7ea93217` (v0.3.0). libchiaki gitlink: `43728af2e639fecb8a7af1cd68c29820a40de973`. No application/runtime changes in M0 baseline CI.

The PR builds the original package using upstream's ARM webOS toolchain on Ubuntu 24.04 ARM64, requiring both real libchiaki and NDL flags. It checks package identity, ARM ELF and license-file presence. The Linux ares-cli-rs asset is SHA-256 pinned; the native toolchain release asset has no published API digest and remains version-pinned only; dependency/license audit and binary hardening inspection remain separate gates.

Do not install this package over the working original app; the experimental build requires a separate application ID, config and temporary paths. Do not publish a release or merge without owner approval. Hardware acceptance remains NOT_RUN.

LG C5 diagnostic: Linux 6.12.44-352 aarch64; Bluetooth Sony 054c:0ce6, evdev gamepad, motion and touchpad nodes visible in the jail. Host hidraw minor 1 and jail minor 0 differ; identity and permissions unverified. Luna Service 2 and GLib are present in jail. Plan native LS2 output transport, with no root or kernel changes; actual authorization and controller effects remain unverified. Do not hard-code event or hidraw indices.

CI uses Ubuntu 24.04 x86_64 for lint and host tests, and ubuntu-24.04-arm for TV builds. The baseline acceptance checks are folded into the TV job to avoid duplicate cross-builds. The separate macOS baseline workflow is removed. Release and prerelease jobs also target Linux ARM64, but publication is not approved by this change. Local macOS support remains optional for upstream compatibility.
