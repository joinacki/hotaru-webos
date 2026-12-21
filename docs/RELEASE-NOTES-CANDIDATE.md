# Hotaru Enhanced — experimental candidate

Independent installation alongside upstream Hotaru; separate app identity, configuration and PSN state.

- Bluetooth DualSense adaptive triggers with latest-state refresh and safe reset, native stereo haptic PCM with a bounded asynchronous window, touchpad, motion sensors, battery, lightbar and player indicators.
- Input neutral-state acquisition, disconnect/shutdown cleanup and dropped-event quarantine.
- Modernized native libraries with locked inputs, actual linked SBOM, independent ARM reproducibility checks, TLS and credential/log/device/LS2 hardening.
- CI software acceptance and exact artifact provenance. CI does not establish physical compatibility, latency or controller feedback on the TV.

The owner tested v0.3.59 in GTA VI on an LG OLED C5 with a PS5 and a Bluetooth DualSense. That test does not certify the IPK in this bundle or other TV models.

No stable compatibility promise. Bluetooth sniff-mode changes are not included. Native advisory coverage and license review are partial; the software checks do not prove absence of vulnerabilities. Source is the exact checkout identified in SOURCE.txt and CANDIDATE.json; upstream AGPL-3.0 with OpenSSL exception and third-party notices retained.

Main reconciliation preserves upstream local re-pairing/PSN fallback improvements. The upstream avatar feature is intentionally disabled in production (account initials remain); the development lab is not shipped. The Enhanced multi-contact touchpad and private config paths take precedence over the upstream alternatives.
