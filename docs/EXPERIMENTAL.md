# Experimental installation and acceptance

**Status:** combined experimental candidate; not a public release. Includes DualSense extensions, native dependency modernization and security hardening. Hardware acceptance remains pending.

- Upstream: renjfk/hotaru-webos v0.3.0; original AGPL-3.0 with OpenSSL exception and third-party notices retained.
- Source: this fork, exact candidate commit recorded in CI artifact SOURCE.txt. Only owner-authorized distribution.
- Application: `com.joinacki.hotaru.enhanced`, title Hotaru Enhanced, executable `hotaru-enhanced`.
- Config: `$HOME/conf-enhanced/hotaru-enhanced.conf`; fallback `/tmp/hotaru-enhanced/hotaru-enhanced.conf`. Separate PSN tokens, registration keys and device UID. No import or migration from original.
- Log: `/tmp/hotaru-enhanced.log`; probe: `/tmp/hotaru-enhanced-probe`.
- NDL: validates APPID against the experimental ID; fallback is the experimental ID. Update checks and About source point at this fork.
- No new privileges, service, root requirement or device permissions.

## Install on the LG C5

1. Download the `hotaru-enhanced-candidate` artifact from the successful CI run for the reviewed candidate. Extract the archive and check `sha256sum -c com.joinacki.hotaru.enhanced_*.ipk.sha256`. Check SOURCE.txt.
2. Keep the existing original Hotaru installed. Close it before launching Enhanced. Install ONLY the Enhanced IPK via webOS Dev Manager / Homebrew tooling; alternatively use the candidate branch's `scripts/tv.sh install <ipk>` with your existing Developer Mode SSH setup. The script validates package identity before SSH.
3. Launch Hotaru Enhanced. Confirm it appears separately in the app launcher, Settings > About shows the fork and the original's settings are not preloaded.
4. Sign in to PSN independently. Never copy or share the original config or access/refresh tokens. This may involve PSN-side device/account state; use only your own account. Connect to the same PS5 through PSN, test video, audio, buttons, sticks, analog triggers, standard rumble if supported. Disconnect cleanly.
5. Close Enhanced and launch original Hotaru; verify its existing settings and PSN Remote Play are intact. Do not stream simultaneously or select any sleep-on-disconnect option during comparison.
6. If needed, uninstall only `com.joinacki.hotaru.enhanced` using the regular app manager. Do not remove the original or change jail permissions. Share only redacted diagnostics, not configuration contents.

Record separate outcomes: SIDE_BY_SIDE_INSTALL, CONFIG_ISOLATION_ON_TV, ENHANCED_LAUNCH, PSN_REMOTE_PLAY, VIDEO_AUDIO, CONTROLLER_INPUT, ORIGINAL_REGRESSION, ROOT_NOT_REQUIRED. Hardware acceptance remains NOT_RUN until the owner confirms. Full license/security audit remains separate; CI checks license file presence, not full compliance. The verified installation candidate is retained for 30 days. No release or tag is created by CI. Use the complete [hardware acceptance checklist](HARDWARE-ACCEPTANCE.md); earlier milestone-specific checks are supplementary.
