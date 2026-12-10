# M3 — experimental DualSense touchpad

Base: M2 0.3.10, a2ad617f58011efff0f66f450f351203bf6b605b, CI accepted; M1/M2 hardware acceptance pending. M3 is a separate stacked PR; no merge or release.

- The LG C5 read-only inventory showed a separate Sony Bluetooth gamepad, motion node and touchpad. Event numbers are not stable; no path or address is hard-coded.
- Bind a read-only nonblocking evdev sibling only to the selected standard Linux DualSense Bluetooth 054c:0ce6, exact validated EVIOCGUNIQ address (case insensitive). Require two MT slots, tracking ID, X/Y and BTN_LEFT, valid ranges, a different inode, and successful EVIOCGRAB. Ambiguous candidates or denied access remain inactive. No arbitrary devices, root, new services or permission changes.
- Type-B multitouch: slot changes, tracking ID, positions, independent physical click, atomic SYN_REPORT frames. Normalize axis ranges to PS5 0..1919 / 0..1079; scale to PS4 target if selected. Per-contact 7-bit Remote Play IDs are allocated for fresh contacts, not for each frame; IDs remain stable during motion. Unknown slots ignored; coordinates clamped. No touch data is sent to LVGL.
- SYN_DROPPED releases both contacts and click, discards events until next SYN_REPORT, seeds current slot positions, requires new tracking IDs. Already-held touches at initial attach are deliberately not synthesized. Independent touchpad loss releases input, rescan supports changed event number. Main pad loss now explicitly sends idle state to avoid stale input.
- Settings > Controller > Touchpad gates finger coordinates only; click remains independent. Menu entry sends neutral state. Old main-node DualShock 4 single-contact handling retained. USB and DualSense Edge not covered by this sibling matcher; M4 motion untouched.
- Tests use actual production parser, identity matcher, reader with synthetic FIFO/ioctl, wire mapper, host regression and real ARM package. Real C5 evdev permissions, unique-address equivalence, slot ranges and PS5 physical gestures remain unverified. Snapshot polling can miss extremely short taps; no gesture synthesis or extra protocol queues.

## Owner testing

You can test M1 + M2 + M3 together using the M3 artifact. Keep 0.3.10 for isolation if a regression appears. Original Hotaru remains installed. Test one finger movement/swipes in a game or system that uses coordinates, simultaneous two fingers, independent release, physical click without a finger gesture, touch coordinates disabled with click retained, reconnect, opening/closing stream menu, and all prior controller/media functions. Do not copy config or modify input permissions.

Diagnostics (no addresses logged by M3):
```sh
grep -Ei 'touchpad:|triggers:|trigger transport|DualSense negotiation|haptics:|native haptics' /tmp/hotaru-enhanced.log
```

Expected messages: "touchpad: matched Bluetooth DualSense sibling; 2 slots ...", "touchpad: first contact frame received", "touchpad: physical click received". These indicate input receipt, not actual gesture recognition on PS5. Record hardware acceptance separately from CI. Full security/license audit remains open.
