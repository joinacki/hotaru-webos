# Hotaru Enhanced — combined LG C5 acceptance

The final CI artifact contains the IPK, checksum, webOS distribution manifest, source commit, actual build checkout, native SBOM/receipt, reproducibility evidence and advisory reports. Software PASS is not hardware PASS. Use the exact artifact from the successful candidate job; do not install intermediate builds. Keep original Hotaru installed and do not run two Remote Play clients concurrently.

## Install and identity

- [ ] Extract the archive. Run `sha256sum -c com.joinacki.hotaru.enhanced_*.ipk.sha256`. Compare CANDIDATE.json with the CI run and approved checksum.
- [ ] Install the Enhanced IPK through Glasshouse / Dev Manager only. Launch and check About version; original app remains present. Existing Enhanced config should persist; never copy original credentials.
- [ ] With existing PSN credentials reconnect to the PS5 over the internet; if necessary independently sign in. Test normal disconnect and reconnect, video/audio, buttons, sticks, analog triggers and stream menu.
- [ ] After a clean exit verify original Hotaru still launches and its existing config remains intact.

## DualSense

- [ ] Launch while holding a direction or button; release it. Ensure no navigation repeats remain in Hotaru or webOS. Repeat with launch via remote, controller disconnect, app exit and relaunch.
- [ ] Confirm L2/R2 distinct resistance, detent mid-travel during driving, stable resistance for several minutes, game-requested OFF and no resistance after session end. Verify dynamic effects are not distorted by refresh; compare both triggers independently.
- [ ] Test native haptics in a repeatable scene for at least 30 seconds; compare against TV sound/video. Toggle Rumble, verify silence and conventional rumble where available, no delayed burst after pause or disconnect.
- [ ] Test touchpad coordinates, independent click, two simultaneous contacts, gyro/accelerometer and recenter with a game supporting motion.
- [ ] Test lightbar, player indicators, battery reading and disconnect/reconnect; confirm no old effects survive controller handover.
- [ ] Verify ordinary gameplay and menu input even if haptics/LS2 fails. If a motor or trigger remains active unexpectedly, stop and power off the controller.

## Diagnostics and device security

Collect only redacted log lines, not PSN config, tokens, pairing keys, raw controller addresses or full logs:

```sh
grep -Ei 'LS2 registration=|triggers:|trigger transport|haptics:|native haptics|motion:|touchpad:|rumble:|battery:' /tmp/hotaru-enhanced.log
```

Record whether named or anonymous-compat LS2 registration was used; anonymous fallback still requires device authorization review. Enable diagnostic probes for individual trigger send/ACK timings. ACK is service acceptance, not proof of physical output. Compare skipped_intervals, max_ack_ms, max_send_gap_ms and max_pcm_age_ms. Do not send sensitive identifiers.

On the TV as an authorized owner, inspect only metadata (never config contents) for the actual installed app directories and jail HOME/config/log permissions. Archive directories emitted by ares are 0777; actual installed effective modes and ownership remain to be verified. No chmod, root/jail changes or permission expansion required for this test.

## Report

Mark each check PASS / FAIL / NOT_RUN with exact version, IPK SHA256, TV model/firmware and reproduction notes. LAN, USB, PS4 and other TV models are separate test scopes. Do not declare security clearance or release solely from CI. A public release requires owner acceptance of the exact final artifact; if a merge changes its source or bytes, verify the main build separately.
