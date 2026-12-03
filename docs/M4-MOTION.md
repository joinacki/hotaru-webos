# M4 — experimental DualSense motion sensors

Base: M3 0.3.13, b1cf25373d82dd8193bf6077999c612b24e3da90, CI 3/3 accepted. Hardware M1–M3 not yet confirmed. Separate stacked PR; no merge or release.

- The LG C5 inventory showed the Sony Bluetooth gamepad, its separate motion and touchpad nodes. Event numbers change. Match only the selected Bluetooth DualSense (054c:0ce6) by validated EVIOCGUNIQ, exclude main node, require INPUT_PROP_ACCELEROMETER, six ABS axes, MSC_TIMESTAMP and valid axis resolutions/ranges. Fail closed on ambiguous candidates, denied open/grab or missing capabilities. No hardcoded node, address, privilege or service.
- Per Linux hid-playstation (v6.12 drivers/hid/hid-playstation.c) and pinned chiaki-ng Setsu (setsu/src/setsu.c, 43728af2e639fecb8a7af1cd68c29820a40de973), use the advertised resolution: ABS_X/Y/Z counts per g, ABS_RX/RY/RZ counts per degree/sec, converted to radians/sec. Preserve axis order and signs. Actual C5 resolution/axis orientation must be verified. No copied GPL driver code; use the documented interface and existing libchiaki.
- Seed all six axes via EVIOCGABS, collect coherent frames at SYN_REPORT with unsigned 32-bit MSC_TIMESTAMP in microseconds, wrap-safe. Main loop reads at most 512 events/iteration, buffers at most 32 samples and hands them to session feedback without replay bursts after overflow. A timestamp gap >100 ms, backlog overflow, SYN_DROPPED or stale data >150 ms resets fusion rather than integrating old motion. Clamp raw values to reported bounds and reject invalid units/nonfinite values.
- Use the existing ChiakiOrientationTracker (Madgwick) for quaternion and raw gyro/accel feedback. Apply all accepted samples in order at the ~120 Hz controller handoff. Handle CHIAKI_EVENT_MOTION_RESET via atomic notification and recenter on the next fresh sample while forwarding. No independent filter, no new dependency. Invalid/missing/disabled motion is neutral (gyro 0, acceleration 0/1/0, identity orientation).
- Settings > Controller > Motion sensors defaults on, persists input.motion. Menu entry/resume flushes sensor state; disconnect or stale input returns neutral; new generation resets tracker. The setting is independent of rumble/haptics, touchpad and LS2. Previous old input.motion=0 config is respected. No TV permission changes.
- USB, DualShock motion and Edge are outside the initial sibling matcher. No hardware calibration correction beyond kernel calibration and the existing libchiaki recenter behavior.

## Tests

Linux mock evdev with real production acquisition/parser plus the exact pinned libchiaki orientation.c/controller.c, UBSan, capability/identity and ambiguity negatives, unit vectors, signed values, timestamp wrap/duplicate, genuine quaternion math, recenter, stale/overflow/dropped/reconnect/reset. Host config regression and M1–M3 tests remain. ARM real source/IPK required. No test establishes physical gestures or access from C5 jail.

## Owner acceptance

Install the M4 experimental IPK over Enhanced only; keep M3 for isolation. Check PS5 game motion/tilt/aim (Astro's Playroom motion-control sections if available), all three gyro axes and acceleration, directions, idle drift, console recenter, setting off/on, overlay/menu resume and reconnect. Verify M1–M3 and ordinary buttons/audio/video. Observe actual behavior independently of logs.

```sh
grep -Ei 'motion:|touchpad:|triggers:|trigger transport|DualSense negotiation|haptics:|native haptics' /tmp/hotaru-enhanced.log
```

Expected: "motion: matched Bluetooth DualSense sensor sibling; six calibrated axes" and "motion: first complete sensor frame received". This confirms input only; not PS5 acceptance. No MAC, sensor traces or account data logged by M4. Full security/license review remains open.
