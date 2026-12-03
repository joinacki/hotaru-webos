# M5 — experimental DualSense indicators and battery

Base: M4 0.3.17, 2d39d6a3c053e0db5ca3f794f46471912889804a, CI 3/3 accepted. Stacked PR, no merge/release; physical M1–M4 still pending.

- Consume pinned libchiaki CHIAKI_EVENT_LED_COLOR (RGB) and CHIAKI_EVENT_PLAYER_INDEX independently, coalesce latest state by controller epoch and discard when session stops. Standard DualSense Bluetooth selected by existing identity and transport gate.
- 78-byte Bluetooth 0x31, flag1 RGB 0x04/player 0x10, payload offsets 46–49 and existing A2-seeded CRC. Zero-based player indexes 0–4 map to 0x04/0x0a/0x15/0x1b/0x1f plus instant update bit 0x20; 0xff explicitly off; reject other indexes. Layout cross-checked against Linux hid-playstation v6.12 and SDL PS5 driver release-2.32.0; no kernel code copied.
- One shared pending LS2 operation; resets, haptic stop and trigger updates ahead of active light updates. Active updates no faster than 10/s, deduplicated, no uncontrolled queue. LED-only failure disables LED lane, does not call trigger failure path. The shared bus can still experience latency during an LS2 timeout.
- Settings > Controller > Controller lights defaults on, independent of motion, touchpad and rumble. Disabling or ending a session requests bounded best-effort off for fields the app changed. Not a restoration of prior OS light state; no arbitrary LED reset/power/mic/speaker commands. No initialization override if console sends no event. New pad epoch discards previous LED state; fresh console events are needed after reconnect.
- Battery reads only the selected evdev node's HID parent power_supply; verify node health before/after. Require exactly one recognized Sony battery, strict capacity 0–100, status Charging/Discharging/Full/Not charging/Unknown. Missing/invalid/ambiguous readings hide battery; no invented levels or global power_supply enumeration. Home, Settings and stream menu show percentage and charging/full suffix, preserve low-level colors. Read-only; no charging or power management.
- No new privileges, dependencies, services, telemetry, writes to sysfs or hidraw. USB/Edge light support, physical lightbar ownership, charging display and real console player index semantics require hardware acceptance.

## Owner test
Install M5 over Enhanced only; verify M1–M4, console color/player LEDs, no unwanted motor or mic change, setting off/on and session end/reconnect. Compare charge percentage and charging/full state against the controller/console; check absence of stale battery after disconnect. LED acknowledgement is not proof of actual light output.

```sh
grep -Ei 'indicators:|battery|motion:|touchpad:|triggers:|trigger transport|DualSense negotiation|haptics:|native haptics' /tmp/hotaru-enhanced.log
```

Full security/licensing audit remains M7; physical acceptance remains NOT_RUN.
