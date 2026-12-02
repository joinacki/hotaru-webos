# M2 — experimental native DualSense haptics

Base: M1 candidate 0.3.8 (bf334a6dd817496ba83d41feea3aaf43f4ca3a0e), software CI accepted, hardware not yet tested. Keep PR #6 independently testable. No merge or release.

The pinned libchiaki exposes raw 3 kHz stereo signed 16-bit PCM through its haptics sink (GUI StreamSession::PushHapticsFrame and InitHaptics). M2 converts each sample to signed 8-bit, maintaining left and right channels, and uses the pinned punktfunk reference Bluetooth 0x32 report (142 bytes, 32 frames, 0x91 session and 0x92 coil subpackets, CRC seeded A2). This is a waveform transport, not derived FF_RUMBLE amplitude or controller speaker audio. Reference notices already bundled in M1.

- Bounded 192 stereo frames (64 ms capacity), stale-frame discard and oldest-first overflow eviction; no blocking on the media callback, no allocation or LS2 calls there.
- Main-loop scheduler targets 32 frames per 10.6667 ms (93.75 reports/s), one outstanding LS2 call shared with M1; no catch-up burst, trigger reset/commands ahead of coil playback.
- Existing Rumble setting enables haptics while streaming and controlling the console. Disable/mute, session end, reconnect and errors clear the ring; best-effort silence and trigger reset; no indefinite retry. Legacy FF_RUMBLE events still handled when native coils aren't active, prior legacy motor stopped on coil takeover.
- 0x32 refusal/timeout disables only the coil lane for the session, not M1 trigger commands. No automatic intensity-derived rumble fallback. Haptic intensity metadata and speaker audio are not implemented. No new privileges, processes, kernel patches or root; no stopSniff/startSniff commands in this candidate.
- Timing, Bluetooth sniff-mode gaps, actual LS2 142-byte acceptance, coil rendering, reset and coexistence must be measured on the LG C5. Main loop cadence and one outstanding request may limit achieved rate. No claim of physical feature parity from mock CI.
- The diagnostic log reports first acknowledged nonzero coil report and periodic cumulative acknowledgements, never PCM or MAC. Acknowledgement is not proof of tactile output.

## Owner testing sequence

First test installed M1 0.3.8 and record independent results. Close it before updating Enhanced with the M2 artifact (same experimental app ID; original stays installed). Repeat M1 checks plus true haptics (e.g. Astro's Playroom differing surface textures), distinct left/right effects, mute via Rumble/haptics setting, silence after disconnect and reconnect, and sustained streaming without video/audio/input regression. If a motor or trigger stays active unexpectedly, stop and power off the pad. Record physical observations separately from LS2 acknowledgement.

grep -Ei 'triggers:|trigger transport|DualSense negotiation|haptics:|native haptics' /tmp/hotaru-enhanced.log

CI checks serialization, PCM conversion, bounded queue, mock LS2 arbitration/timeout and teardown; real hardware acceptance remains NOT_RUN until owner testing. USB haptics and actual LAN remain out of scope.
