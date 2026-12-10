# Hardware feedback corrections (LG C5)

Owner reported M5 on 2026-12-03: Bluetooth initial reset and PSN DualSense negotiation accepted, touchpad sibling found, battery displayed 15%, motion unavailable. /proc/4004/exe lacked the real motion reader marker while event12 existed inside the jail. Owner observed incomplete trigger release during game state changes and approximately 500 ms tactile feedback lag relative to TV video/audio. These are owner observations, not instrumented timing results.

- Compile stable Linux evdev UAPI compatibility names on TV builds where older SDK headers omit them. Refuse stub compilation on TV; actual ARM binary must contain the reader marker. Existing identity, property, six calibrated axes, timestamp and grab checks remain. No kernel changes.
- Preserve explicit 0x05 trigger off (zero parameters), including one-sided release and resets. Pinned chiaki-ng GUI uses this mode. This is a candidate fix, not physical proof.
- Age each queued PCM frame independently, discard frames older than 40 ms, maintain bounded buffer and one outstanding LS2 request. Add 5-second diagnostics: send/ack counts and max observed reply latency/PCM age, cumulative frames received/dropped. Ack latency includes main-loop polling delay, not physical coil response. No new services, threads, permissions or sniff-mode changes. The observed 500 ms lag could be upstream arrival, Bluetooth buffering, or legacy rumble; do not claim resolved without re-test.

After installation, run a repeatable scene for at least 20 seconds, then inspect:
```sh
grep -Ei 'motion:|triggers:|trigger transport|DualSense negotiation|haptics:|native haptics|rumble:' /tmp/hotaru-enhanced.log
```
Check motion node and real motion, free trigger travel after leaving vehicle without pressing again, and relative haptic timing. Distinguish LS2 acceptance from physical effects. Keep previous IPK for rollback; no merge or release.
