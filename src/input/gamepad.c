/* input/gamepad.c - DualShock 4, DualSense and DualShock 3 via evdev.
 *
 * Three layouts feed one set of tables. On webOS 6 the pad is a uhid device with a NON-standard map
 * (HID button order shifted onto 0x130+, right stick on ABS_Z/ABS_RZ, triggers on ABS_RX/RY):
 * see docs/ds4-map-observed.txt. On webOS 11 hid-playstation reports the standard Linux order,
 * normalised to that map as events are read: docs/dualsense-map-linux-observed.txt. A DualShock 3
 * on the kernel's hid-sony driver is the Sixaxis layout, normalised the same way: its own button
 * order from 0x120, no hat switch and its triggers as pressures: docs/ds3-map-observed.txt.
 *
 * Hotplug: while offline, INPUT_DIR is rescanned every PAD_RESCAN_MS (the
 * node number changes across reconnects). While attached, a read error or EOF
 * drops the pad at once, and every PAD_HEALTH_MS the node is checked for
 * ENODEV or for having disappeared/been replaced, in case a drop is silent.
 */
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <linux/input.h>

#include "../log.h"
#include "input_internal.h"
#include "dualsense.h"
#include "touchpad_device.h"
#include "motion_device.h"
#include "evdev_open.h"

#define DS4_CROSS    0x131
#define DS4_CIRCLE   0x132
#define DS4_L1       0x134
#define DS4_R1       0x135
#define DS4_L2       0x136 /* the triggers' clicks; their travel is ABS_RX / ABS_RY */
#define DS4_R2       0x137
#define DS4_OPTIONS  0x139
#define DS4_RSTICK_X ABS_Z /* not ABS_RX: that is the L2 trigger here */
#define DS4_RSTICK_Y ABS_RZ

/* A DualShock 3 on the kernel's hid-sony driver reports the Sixaxis layout instead
 * (docs/ds3-map-observed.txt): 19 buttons from 0x120 in the pad's own bit order, no hat switch (the
 * D-pad is four of those buttons), the triggers' travel as 0..255 pressures on ABS 0x30/0x31, and on
 * LG's kernel no force feedback (hid-sony without CONFIG_SONY_FF). Its codes are normalised to LG's
 * uhid order as they are read, like the standard layout's, and the D-pad's buttons become hat
 * events, so the tables and everything after them stay as they are. */
#define DS3_SELECT   0x120 /* Select: Share on a DualShock 4 */
#define DS3_L3       0x121
#define DS3_R3       0x122
#define DS3_START    0x123 /* Start: Options */
#define DS3_UP       0x124
#define DS3_RIGHT    0x125
#define DS3_DOWN     0x126
#define DS3_LEFT     0x127
#define DS3_L2       0x128 /* the click; its travel is ABS 0x30 */
#define DS3_R2       0x129 /* ... and ABS 0x31 */
#define DS3_L1       0x12a
#define DS3_R1       0x12b
#define DS3_TRIANGLE 0x12c
#define DS3_CIRCLE   0x12d
#define DS3_CROSS    0x12e
#define DS3_SQUARE   0x12f
#define DS3_PS       0x2c0
#define DS3_L2_AXIS  0x30
#define DS3_R2_AXIS  0x31

#define STICK_DEADZONE    0.15f
#define DPAD_REPEAT_DELAY 350 /* ms before a held D-pad starts repeating */
#define DPAD_REPEAT_MS    180
#define STICK_NAV_ON      0.5f /* left stick as a D-pad: deflection (after the curve) that presses */
#define STICK_NAV_OFF     0.3f /* ... and that releases, so a stick resting near the edge does not chatter */

#ifndef INPUT_DIR
#define INPUT_DIR "/dev/input"
#endif
#ifndef SYS_INPUT_DIR
#define SYS_INPUT_DIR "/sys/class/input"
#endif
#define PAD_RESCAN_MS 1500
#define PAD_HEALTH_MS 2000

/* webOS maps a controller's HID button usages sequentially onto 0x130+ (see
 * docs/ds4-map-observed.txt): the map is a property of the webOS uhid stack, so each
 * controller kind has its own table, chosen by EVIOCGNAME. 0x136/0x137 (L2/R2 clicks) are
 * covered by the analog triggers. The DualSense has the DualShock 4's order and axes, as probed
 * on the TV (docs/dualsense-map-observed.txt); its Mute button is not reported. */
typedef struct {
    int code;
    uint32_t btn;
} pad_btn_map_t;
static const pad_btn_map_t g_ds4_buttons[] = {
    { 0x130, PAD_BTN_SQUARE }, { 0x131, PAD_BTN_CROSS }, { 0x132, PAD_BTN_CIRCLE }, { 0x133, PAD_BTN_TRIANGLE },
    { 0x134, PAD_BTN_L1 },     { 0x135, PAD_BTN_R1 },    { 0x138, PAD_BTN_SHARE },  { 0x139, PAD_BTN_OPTIONS },
    { 0x13a, PAD_BTN_L3 },     { 0x13b, PAD_BTN_R3 },    { 0x13c, PAD_BTN_PS },     { 0x13d, PAD_BTN_TOUCHPAD },
};
static const pad_btn_map_t g_dualsense_buttons[] = {
    { 0x130, PAD_BTN_SQUARE }, { 0x131, PAD_BTN_CROSS }, { 0x132, PAD_BTN_CIRCLE }, { 0x133, PAD_BTN_TRIANGLE },
    { 0x134, PAD_BTN_L1 },     { 0x135, PAD_BTN_R1 },    { 0x138, PAD_BTN_SHARE },  { 0x139, PAD_BTN_OPTIONS },
    { 0x13a, PAD_BTN_L3 },     { 0x13b, PAD_BTN_R3 },    { 0x13c, PAD_BTN_PS },     { 0x13d, PAD_BTN_TOUCHPAD },
};
static const pad_btn_map_t *g_btn_map = g_ds4_buttons;
static size_t g_btn_map_n = sizeof(g_ds4_buttons) / sizeof(g_ds4_buttons[0]);

/* The tables above are LG's uhid order (webOS 6, docs/ds4-map-observed.txt). Newer TVs bind
 * the stock hid-playstation driver instead (webOS 11, docs/dualsense-map-linux-observed.txt):
 * the standard Linux layout, BTN_SOUTH = Cross from 0x130 on, the right stick on ABS_RX/RY and
 * the triggers on ABS_Z/RZ. That node is told apart at grab by BTN_THUMBR (0x13e) without BTN_C
 * (0x132) or BTN_Z (0x135), the rule in docs/TV-CHECKS.md: the uhid order never sends 0x13e, and a
 * pad on the generic driver in raw HID order sends all of 0x130..0x13e (Mute on 0x13e) and stays
 * on the tables as they are. The standard layout's codes are normalised to the uhid ones as they
 * are read, so the tables and everything after them stay as they are. A DualShock 3 is the third
 * layout, told apart by name and normalised the same way (ds3_key(), ds3_abs()). */
typedef enum { LAYOUT_UHID, LAYOUT_STD, LAYOUT_DS3 } layout_t;
static layout_t g_layout = LAYOUT_UHID;

static int std_key(int code) {
    switch (code) {
        case 0x130: return 0x131; /* BTN_SOUTH  Cross    */
        case 0x131: return 0x132; /* BTN_EAST   Circle   */
        case 0x133: return 0x133; /* BTN_NORTH  Triangle */
        case 0x134: return 0x130; /* BTN_WEST   Square   */
        case 0x136: return 0x134; /* BTN_TL     L1       */
        case 0x137: return 0x135; /* BTN_TR     R1       */
        case 0x138: return 0x136; /* BTN_TL2    L2 click */
        case 0x139: return 0x137; /* BTN_TR2    R2 click */
        case 0x13a: return 0x138; /* BTN_SELECT Create   */
        case 0x13b: return 0x139; /* BTN_START  Options  */
        case 0x13c: return 0x13c; /* BTN_MODE   PS       */
        case 0x13d: return 0x13a; /* BTN_THUMBL L3       */
        case 0x13e: return 0x13b; /* BTN_THUMBR R3       */
        default: return -1;
    }
}

/* the right stick and the triggers trade axes; the swap is its own inverse */
static int std_abs(int code) {
    switch (code) {
        case ABS_Z: return ABS_RX;
        case ABS_RZ: return ABS_RY;
        case ABS_RX: return ABS_Z;
        case ABS_RY: return ABS_RZ;
        default: return code;
    }
}

/* the Sixaxis layout's own bit order, as LG's uhid order (docs/ds3-map-observed.txt) */
static int ds3_key(int code) {
    switch (code) {
        case DS3_SQUARE: return 0x130;
        case DS3_CROSS: return 0x131;
        case DS3_CIRCLE: return 0x132;
        case DS3_TRIANGLE: return 0x133;
        case DS3_L1: return 0x134;
        case DS3_R1: return 0x135;
        case DS3_L2: return 0x136;
        case DS3_R2: return 0x137;
        case DS3_SELECT: return 0x138;
        case DS3_START: return 0x139;
        case DS3_L3: return 0x13a;
        case DS3_R3: return 0x13b;
        case DS3_PS: return 0x13c;
        default: return -1;
    }
}

/* the DS3's trigger travel is a pressure on its own axis, where the uhid map has ABS_RX / ABS_RY */
static int ds3_abs(int code) {
    switch (code) {
        case DS3_L2_AXIS: return ABS_RX;
        case DS3_R2_AXIS: return ABS_RY;
        default: return code;
    }
}

/* the layout's own codes, normalised to the uhid ones as they are read; -1: no table knows it */
static int layout_key(int code) {
    if (g_layout == LAYOUT_STD) return std_key(code);
    if (g_layout == LAYOUT_DS3) return ds3_key(code);
    return code;
}

static int layout_abs(int code) {
    if (g_layout == LAYOUT_STD) return std_abs(code);
    if (g_layout == LAYOUT_DS3) return ds3_abs(code);
    return code;
}

/* the raw code behind a uhid one, for the ranges read at grab: layout_abs() is not its own inverse
 * for the DS3, whose triggers travel on axes of their own */
static int layout_raw_abs(int code) {
    if (g_layout == LAYOUT_DS3) {
        if (code == ABS_RX) return DS3_L2_AXIS;
        if (code == ABS_RY) return DS3_R2_AXIS;
    }
    return layout_abs(code);
}

static const char *btn_name(uint32_t b) {
    static const char *const n[] = { "Cross", "Circle", "Square", "Triangle", "Left",    "Right", "Up",       "Down",
                                     "L1",    "R1",     "L3",     "R3",       "Options", "Share", "Touchpad", "PS" };
    for (int i = 0; i < 16; i++)
        if (b == 1u << i) return n[i];
    return "?";
}

typedef struct { int value, min, max; } axis_t;
static int g_pad_fd = -1;
static axis_t g_lx = { 128, 0, 255 }, g_ly = { 128, 0, 255 }, g_rx = { 128, 0, 255 }, g_ry = { 128, 0, 255 };
static axis_t g_l2 = { 0, 0, 255 }, g_r2 = { 0, 0, 255 };

/* the raw state the session gets (see gamepad_get); the UI's own keys are driven
 * separately, from the same events */
static struct {
    uint32_t buttons; /* PAD_BTN_* */
    uint16_t touch_x, touch_y;
    bool touch_down;
} g_pad;

/* Share + Options = the stream menu. The session gets those two buttons PAD_CHORD_MS late (a
 * one-press delay line each), so a chord is taken out before the console sees either half.
 * `hidden` buttons stay away from the console until released: the chord, and whatever was
 * held when streaming started (the Circle that closed the menu). */
#define CHORD_BTNS (PAD_BTN_SHARE | PAD_BTN_OPTIONS)
static struct {
    Uint32 down_at[2], up_at[2]; /* [0] Share, [1] Options; down_at 0 = nothing to replay */
    uint32_t hidden;
} g_chord;

static int g_ff_id = -1;         /* uploaded FF_RUMBLE effect id, -1 when unavailable */
static uint8_t g_rum_l, g_rum_r; /* the magnitudes last applied */
static bool g_ff_warned;         /* log a failed rumble upload once */
static int g_hatx, g_haty;
static uint8_t g_ds3_dpad; /* the DS3's D-pad buttons held (no hat switch: they become hat events) */
static lv_key_t g_dpad_key;
static Uint32 g_dpad_next, g_last_tick;
static lv_key_t g_stick_key;
static Uint32 g_stick_next;
static bool g_input_desync, g_sync_boundary;
static char g_pad_path[300], g_pad_name[160];
static bool g_pad_seen; /* attached at least once: offline vs never found */
/* what the node offers: a DualSense on webOS 6 has neither (no EV_FF, no ABS_MT_*), a DualShock 4 both */
static bool g_can_rumble, g_can_touch;
static uint32_t g_legacy_touch_serial;
static bool g_touch_click_hidden;
/* probe mode: the travel of each axis, read at grab, so a stick at full range logs a few lines and not hundreds */
static int g_abs_span[ABS_CNT];
static Uint32 g_pad_next_scan, g_pad_next_health;

pad_state_t gamepad_state(void) { return g_pad_fd >= 0 ? PAD_ONLINE : g_pad_seen ? PAD_OFFLINE : PAD_NONE; }
const char *gamepad_name(void) { return g_pad_name; }

static void notify_state(void) {
    if (g_in.hooks.pad_changed) g_in.hooks.pad_changed(gamepad_state());
}

#define GETBIT(b, n) (((const unsigned char *)(b))[(n) / 8] >> ((n) % 8) & 1)
static int looks_like_gamepad(int fd) {
    unsigned char key[(KEY_CNT + 7) / 8] = { 0 }, abs[(ABS_CNT + 7) / 8] = { 0 };
    if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(key)), key) < 0) return 0;
    if (ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs)), abs) < 0) return 0;
    int btn = GETBIT(key, BTN_GAMEPAD) || GETBIT(key, BTN_B) || GETBIT(key, BTN_X) || GETBIT(key, BTN_JOYSTICK);
    int sticks = GETBIT(abs, ABS_X) && GETBIT(abs, ABS_Y);
    return btn && sticks;
}

/* The names linux/input-event-codes.h gives a raw code, independent of the map above: a probe log
 * then says which layout the node reports (BTN_SOUTH..BTN_THUMBR is the standard one, see
 * docs/TV-CHECKS.md) and, next to it, what Hotaru made of it. */
static const char *linux_key_name(int code) {
    switch (code) {
        case 0x130: return "BTN_SOUTH";
        case 0x131: return "BTN_EAST";
        case 0x132: return "BTN_C";
        case 0x133: return "BTN_NORTH";
        case 0x134: return "BTN_WEST";
        case 0x135: return "BTN_Z";
        case 0x136: return "BTN_TL";
        case 0x137: return "BTN_TR";
        case 0x138: return "BTN_TL2";
        case 0x139: return "BTN_TR2";
        case 0x13a: return "BTN_SELECT";
        case 0x13b: return "BTN_START";
        case 0x13c: return "BTN_MODE";
        case 0x13d: return "BTN_THUMBL";
        case 0x13e: return "BTN_THUMBR";
        default: return NULL;
    }
}

/* what the webOS map above makes of an axis, for the same log line: a TV whose codes are standard is
 * exactly where ABS_Z and ABS_RX mean something else. Only the axes gamepad_tick() reads are named. */
static const char *axis_role(int code) {
    switch (code) {
        case ABS_X: return "left stick X";
        case ABS_Y: return "left stick Y";
        case DS4_RSTICK_X: return "right stick X";
        case DS4_RSTICK_Y: return "right stick Y";
        case ABS_RX: return "L2";
        case ABS_RY: return "R2";
        case ABS_HAT0X: return "D-pad X";
        case ABS_HAT0Y: return "D-pad Y";
        case ABS_MT_TRACKING_ID:
        case ABS_MT_POSITION_X:
        case ABS_MT_POSITION_Y: return g_can_touch ? "touchpad" : NULL; /* a DS3's pressures */
        default: return NULL;
    }
}

static const char *linux_abs_name(int code) {
    switch (code) {
        case 0x00: return "ABS_X";
        case 0x01: return "ABS_Y";
        case 0x02: return "ABS_Z";
        case 0x03: return "ABS_RX";
        case 0x04: return "ABS_RY";
        case 0x05: return "ABS_RZ";
        case 0x10: return "ABS_HAT0X";
        case 0x11: return "ABS_HAT0Y";
        case 0x2f: return "ABS_MT_SLOT";
        case 0x35: return "ABS_MT_POSITION_X";
        case 0x36: return "ABS_MT_POSITION_Y";
        case 0x39: return "ABS_MT_TRACKING_ID";
        case 0x3a: return "ABS_MT_PRESSURE";
        default: return NULL;
    }
}

/* the DS3's D-pad is four buttons where the other layouts have a hat switch: no table knows them,
 * and they become hat events (see ds3_dpad_event) */
static bool ds3_dpad_button(int code) { return code >= DS3_UP && code <= DS3_LEFT; }
static const char *ds3_dpad_name(int code) {
    switch (code) {
        case DS3_UP: return "D-pad up";
        case DS3_RIGHT: return "D-pad right";
        case DS3_DOWN: return "D-pad down";
        case DS3_LEFT: return "D-pad left";
        default: return NULL;
    }
}

/* probe mode: what the node reports, so a new controller's map can be written from the log */
static void probe_device(int fd) {
    if (!log_probe_on()) return;
    struct input_id id = { 0 };
    ioctl(fd, EVIOCGID, &id);
    log_probe("pad: bus 0x%04x vendor 0x%04x product 0x%04x version 0x%04x", id.bustype, id.vendor, id.product,
              id.version);
    unsigned char key[(KEY_CNT + 7) / 8] = { 0 }, abs[(ABS_CNT + 7) / 8] = { 0 }, ff[(FF_CNT + 7) / 8] = { 0 };
    char line[512];
    size_t n = 0;
    if (ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(key)), key) >= 0)
        for (int c = BTN_MISC; c < KEY_CNT && n < sizeof(line) - 8; c++)
            if (GETBIT(key, c)) n += (size_t)snprintf(line + n, sizeof(line) - n, " 0x%x", c);
    line[n] = 0;
    log_probe("pad: keys%s", n ? line : " none");
    if (ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs)), abs) >= 0)
        for (int c = 0; c < ABS_CNT; c++) {
            struct input_absinfo ai;
            if (GETBIT(abs, c) && ioctl(fd, EVIOCGABS(c), &ai) == 0)
                log_probe("pad: abs 0x%02x %d..%d (flat %d, fuzz %d)", c, ai.minimum, ai.maximum, ai.flat, ai.fuzz);
        }
    if (ioctl(fd, EVIOCGBIT(EV_FF, sizeof(ff)), ff) >= 0)
        log_probe("pad: force feedback%s%s%s", GETBIT(ff, FF_RUMBLE) ? " rumble" : "",
                  GETBIT(ff, FF_PERIODIC) ? " periodic" : "", GETBIT(ff, FF_CONSTANT) ? " constant" : "");
}

/* probe mode: every button, and an axis whenever it moves an eighth of its range */
/* code: as the node sent it, named in Linux's terms; mapped: what the tables are asked about
 * after the layout's normalisation (the same code on LG's order, -1 for a key they never know) */
static void probe_event(int type, int code, int mapped, int value) {
    if (!log_probe_on()) return;
    if (type == EV_KEY) {
        const char *std = linux_key_name(code), *read = "nothing";
        const char *verb = value == 1 ? "down" : value == 0 ? "up" : "repeat";
        for (size_t i = 0; i < g_btn_map_n; i++)
            if (g_btn_map[i].code == mapped) read = btn_name(g_btn_map[i].btn);
        if (g_layout == LAYOUT_DS3 && ds3_dpad_name(code)) read = ds3_dpad_name(code);
        log_probe("pad: key 0x%x %s %s, Hotaru reads %s", code, verb, std ? std : "unlisted", read);
    } else if (type == EV_ABS && code >= 0 && code < 64) {
        static int last[64];
        static bool seen[64];
        int step = g_abs_span[code] / 8; /* ranges are read at grab: 31 on a 0..255 axis, 1 on the hat */
        if (step < 1) step = 1;
        if (seen[code] && abs(value - last[code]) < step) return;
        seen[code] = true;
        last[code] = value;
        const char *std = linux_abs_name(code), *read = axis_role(mapped);
        log_probe("pad: abs 0x%02x%s%s = %d, Hotaru reads %s", code, std ? " " : "", std ? std : "", value,
                  read ? read : "nothing");
    }
}

/* ---------- battery (the HID device's power_supply) ---------- */

/* On webOS 6 hid-sony publishes the DualShock 4's level on the pad's uhid node, in
 * <hid device>/power_supply/<name>/capacity; on webOS 11 hid-playstation publishes the DualSense's
 * battery (ps-controller-battery-<mac>) and the same lookup finds it. Rather than enumerate
 * /sys/class/power_supply, the pad's own input node leads there: /sys/class/input/eventN/device
 * resolves to inputN, which sits in the HID device's input/ directory, so the HID device that owns
 * the power_supply is two levels up. A DualSense on webOS 6 is only hid-generic, which registers no
 * battery: no node, no reading. See docs/pad-battery-observed.txt and
 * docs/dualsense-map-linux-observed.txt. */
static bool gamepad_healthy(void);

bool gamepad_battery_info(pad_battery_t *battery) {
    if (!battery) return false;
    *battery = (pad_battery_t){ 0 };
    if (g_pad_fd < 0 || !gamepad_healthy()) return false;
    const char *node = strrchr(g_pad_path, '/');
    if (!node || !node[1]) return false;
    char dir[400];
    int n = snprintf(dir, sizeof(dir), SYS_INPUT_DIR "/%s/device/../../power_supply", node + 1);
    pad_battery_t sample;
    if (n < 0 || (size_t)n >= sizeof(dir) || !pad_battery_read(dir, &sample) || !gamepad_healthy()) return false;
    *battery = sample;
    return true;
}

bool gamepad_battery(int *pct) {
    pad_battery_t battery;
    if (!pct || !gamepad_battery_info(&battery)) return false;
    *pct = battery.percent;
    return true;
}

/* The system may already have seen a press before we take exclusive ownership.
 * Refuse unknown or active input instead of hiding its release from webOS.
 * This reduces the handover race; EVIOCGRAB itself has no atomic neutral predicate. */
static bool gamepad_neutral(int fd) {
    unsigned char keys[(KEY_CNT + 7) / 8] = { 0 }, abs[(ABS_CNT + 7) / 8] = { 0 };
    if (ioctl(fd, EVIOCGKEY(sizeof(keys)), keys) < 0 || ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs)), abs) < 0)
        return false;
    for (size_t i = 0; i < sizeof(keys); i++)
        if (keys[i]) return false;
    const int codes[] = { ABS_X, ABS_Y, DS4_RSTICK_X, DS4_RSTICK_Y, ABS_RX, ABS_RY, ABS_HAT0X, ABS_HAT0Y };
    for (size_t i = 0; i < sizeof(codes) / sizeof(codes[0]); i++) {
        int raw = layout_raw_abs(codes[i]);
        if (!GETBIT(abs, raw)) continue;
        struct input_absinfo ai;
        if (ioctl(fd, EVIOCGABS(raw), &ai) < 0 || ai.maximum <= ai.minimum) return false;
        int64_t span = (int64_t)ai.maximum - ai.minimum;
        int64_t offset = (int64_t)ai.value - ai.minimum;
        if (offset < 0 || offset > span) return false;
        if (i >= 6) {
            if (ai.value != 0) return false;
        } else if (i >= 4) {
            if (offset * 10 > span) return false;
        } else {
            /* +/- 15% of full travel around the center (30% of half travel). */
            int64_t delta = 2 * offset - span;
            if (delta < 0) delta = -delta;
            if (delta * 10 > span * 3) return false;
        }
    }
    return GETBIT(abs, ABS_X) && GETBIT(abs, ABS_Y);
}

bool gamepad_try_acquire(void) {
    DIR *d = opendir(INPUT_DIR);
    if (!d) return false;
    struct dirent *e;
    while (g_pad_fd < 0 && (e = readdir(d))) {
        if (!evdev_event_name(e->d_name)) continue;
        char path[300]; /* INPUT_DIR + d_name (up to 255) */
        int n = snprintf(path, sizeof(path), "%s/%s", INPUT_DIR, e->d_name);
        if (n < 0 || (size_t)n >= sizeof(path)) continue;
        int fd = evdev_open_node(path, O_RDONLY);
        if (fd < 0) continue;
        char name[160] = { 0 };
        ioctl(fd, EVIOCGNAME(sizeof(name) - 1), name);
        /* the TV's own nodes: "LGE ..." / "LG ..." and, on webOS 11, the virtual "Smart Remote RCU Input"
         * (keys 0x100..0x153 and ABS_X/Y, so it passes looks_like_gamepad) */
        bool lg = strncmp(name, "LGE", 3) == 0 || strncmp(name, "LG ", 3) == 0 ||
                  strcmp(name, "Smart Remote RCU Input") == 0,
             pad = !lg && looks_like_gamepad(fd);
        log_probe("pad: %s \"%s\": %s", path, name, lg ? "the TV's own, skipped" : pad ? "a gamepad" : "not a gamepad");
        if (!pad) {
            close(fd);
            continue;
        }
        /* Request writable access only after classifying the pad, and only for
         * devices advertising rumble. Never adopt a different node on reopen. */
        unsigned char writable_ff[(FF_CNT + 7) / 8] = { 0 };
        bool writable = false;
        if (ioctl(fd, EVIOCGBIT(EV_FF, sizeof(writable_ff)), writable_ff) >= 0 && GETBIT(writable_ff, FF_RUMBLE)) {
            int rw = evdev_reopen_writable(path, fd);
            if (rw >= 0) {
                close(fd);
                fd = rw;
                writable = true;
            }
#ifdef HOTARU_TEST_EVDEV_FIFO
            /* The harness emulates FF ioctls on a read-only FIFO. Never open
             * a writer here: doing so would hide the simulated unplug EOF. */
            struct stat mock;
            if (fstat(fd, &mock) == 0 && S_ISFIFO(mock.st_mode)) writable = true;
#endif
        }
        unsigned char keys[(KEY_CNT + 7) / 8] = { 0 };
        bool std = ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(keys)), keys) >= 0 && GETBIT(keys, BTN_THUMBR) &&
                   !GETBIT(keys, BTN_Z) && !GETBIT(keys, BTN_C);
        g_layout = LAYOUT_UHID;
        if (std) g_layout = LAYOUT_STD;
        else if (strstr(name, "PLAYSTATION(R)3")) g_layout = LAYOUT_DS3;
        log_msg("gamepad %s: %s layout", path,
                g_layout == LAYOUT_STD   ? "standard Linux (BTN_THUMBR, no BTN_C/Z)"
                : g_layout == LAYOUT_DS3 ? "hid-sony Sixaxis (DualShock 3)"
                                         : "LG uhid");
        if (!gamepad_neutral(fd)) {
            log_probe("gamepad: grab deferred until neutral state");
            close(fd);
            continue;
        }
        if (ioctl(fd, EVIOCGRAB, 1) < 0) {
            log_msg("gamepad %s grab FAILED: %s", path, strerror(errno));
            close(fd);
            continue;
        }
        log_msg("gamepad %s \"%s\" grabbed", path, name);
        struct {
            int code;
            axis_t *axis;
        } axes[] = { { ABS_X, &g_lx },        { ABS_Y, &g_ly },  { DS4_RSTICK_X, &g_rx },
                     { DS4_RSTICK_Y, &g_ry }, { ABS_RX, &g_l2 }, { ABS_RY, &g_r2 } };
        for (size_t i = 0; i < sizeof(axes) / sizeof(axes[0]); i++) {
            struct input_absinfo ai;
            int code = layout_raw_abs(axes[i].code);
            if (ioctl(fd, EVIOCGABS(code), &ai) == 0 && ai.maximum > ai.minimum) {
                axes[i].axis->min = ai.minimum;
                axes[i].axis->max = ai.maximum;
                axes[i].axis->value = (ai.minimum + ai.maximum) / 2;
            }
        }
        g_l2.value = g_l2.min; /* a released trigger is at the axis minimum, not the middle */
        g_r2.value = g_r2.min;
        /* named by the code each range came from: on the standard layout the right stick is RX/RY
         * and the triggers Z/RZ; a DualShock 3's triggers are pressures on 0x30/0x31 */
        const char *rsx = g_layout == LAYOUT_STD ? "RX" : "Z", *rsy = g_layout == LAYOUT_STD ? "RY" : "RZ";
        const char *l2 = g_layout == LAYOUT_STD ? "Z" : g_layout == LAYOUT_DS3 ? "0x30" : "RX";
        const char *r2 = g_layout == LAYOUT_STD ? "RZ" : g_layout == LAYOUT_DS3 ? "0x31" : "RY";
        log_msg("pad abs X %d..%d Y %d..%d %s %d..%d %s %d..%d %s %d..%d %s %d..%d", g_lx.min, g_lx.max, g_ly.min,
                g_ly.max, rsx, g_rx.min, g_rx.max, rsy, g_ry.min, g_ry.max, l2, g_l2.min, g_l2.max, r2, g_r2.min,
                g_r2.max);
        snprintf(g_pad_path, sizeof(g_pad_path), "%s", path);
        snprintf(g_pad_name, sizeof(g_pad_name), "%s", name);
        if (strstr(name, "DualSense")) {
            g_btn_map = g_dualsense_buttons;
            g_btn_map_n = sizeof(g_dualsense_buttons) / sizeof(g_dualsense_buttons[0]);
        } else {
            g_btn_map = g_ds4_buttons;
            g_btn_map_n = sizeof(g_ds4_buttons) / sizeof(g_ds4_buttons[0]);
        }
        unsigned char ff[(FF_CNT + 7) / 8] = { 0 }, abs_bits[(ABS_CNT + 7) / 8] = { 0 };
        g_can_rumble = writable && ioctl(fd, EVIOCGBIT(EV_FF, sizeof(ff)), ff) >= 0 && GETBIT(ff, FF_RUMBLE);
        /* A DualShock 3 has no touchpad, but it sends its button pressures on axes named ABS_MT_*
         * too (0x35 among them), so its kind decides, not the bitmap (docs/ds3-map-observed.txt) */
        bool has_mt =
            ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs_bits)), abs_bits) >= 0 && GETBIT(abs_bits, ABS_MT_POSITION_X);
        g_can_touch = has_mt && g_layout != LAYOUT_DS3;
        memset(g_abs_span, 0, sizeof(g_abs_span));
        for (int c = 0; c < ABS_CNT; c++) {
            struct input_absinfo ai;
            if (GETBIT(abs_bits, c) && ioctl(fd, EVIOCGABS(c), &ai) == 0 && ai.maximum > ai.minimum)
                g_abs_span[c] = ai.maximum - ai.minimum;
        }
        log_msg("gamepad: rumble %s, touchpad %s", g_can_rumble ? "yes" : "no",
                g_can_touch              ? "touches and click"
                : g_layout == LAYOUT_STD ? "checking sibling"
                : g_layout == LAYOUT_DS3 ? "none"
                                         : "click only");
        probe_device(fd);
        memset(&g_pad, 0, sizeof(g_pad));
        g_ds3_dpad = 0;
        g_ff_id = -1;
        g_rum_l = g_rum_r = 0;
        g_pad_fd = fd;
        g_input_desync = g_sync_boundary = false;
        g_pad_seen = true;
        g_touch_click_hidden = false;
        if (g_layout == LAYOUT_STD && !g_can_touch) touchpad_device_select(fd, INPUT_DIR);
        if (g_layout == LAYOUT_STD) motion_device_select(fd, INPUT_DIR);
#ifdef EVIOCGUNIQ
        struct input_id trigger_id = { 0 };
        char address[19] = { 0 };
        if (ioctl(fd, EVIOCGID, &trigger_id) >= 0 && trigger_id.bustype == 0x0005 && trigger_id.vendor == 0x054c &&
            trigger_id.product == 0x0ce6) {
            if (ioctl(fd, EVIOCGUNIQ(sizeof(address) - 1), address) > 0 && trigger_address_valid(address)) {
                log_msg("triggers: selected Bluetooth DualSense identity verified");
                dualsense_attach(address);
            } else log_msg("triggers: selected Bluetooth DualSense has no usable evdev address");
        }
#endif
        int pct;
        if (gamepad_battery(&pct)) log_msg("gamepad: battery %d%%", pct);
        g_pad_next_health = SDL_GetTicks() + PAD_HEALTH_MS;
        g_last_tick = 0;
    }
    closedir(d);
    if (g_pad_fd >= 0) notify_state();
    return g_pad_fd >= 0;
}

/* Reset input state without closing the descriptor (also used after SYN_DROPPED). */
static void gamepad_reset_input(void) {
    scroll_reset();
    g_hatx = g_haty = 0;
    g_ds3_dpad = 0;
    g_dpad_key = g_stick_key = 0;
    g_dpad_next = g_stick_next = g_last_tick = 0;
    memset(&g_pad, 0, sizeof(g_pad));
    memset(&g_chord, 0, sizeof(g_chord));
    g_lx.value = (g_lx.min + g_lx.max) / 2;
    g_ly.value = (g_ly.min + g_ly.max) / 2;
    g_rx.value = (g_rx.min + g_rx.max) / 2;
    g_ry.value = (g_ry.min + g_ry.max) / 2;
    g_l2.value = g_l2.min;
    g_r2.value = g_r2.min;
}

/* Drop the pad and reset transient input so nothing stays held. */
static void gamepad_lost(const char *why) {
    if (g_pad_fd < 0) return;
    dualsense_detach();
    touchpad_device_close();
    motion_device_close();
    g_touch_click_hidden = false;
    ioctl(g_pad_fd, EVIOCGRAB, 0);
    close(g_pad_fd);
    g_pad_fd = -1;
    gamepad_reset_input();
    g_input_desync = g_sync_boundary = false;
    g_ff_id = -1; /* the effect dies with the fd */
    g_rum_l = g_rum_r = 0;
    g_can_rumble = g_can_touch = false;
    g_pad_next_scan = SDL_GetTicks() + PAD_RESCAN_MS;
    log_msg("gamepad %s lost: %s", g_pad_path, why);
    log_event(LOG_ERR, "INPUT", "gamepad offline");
    notify_state();
}

void gamepad_shutdown(void) { gamepad_lost("shutdown"); }

static bool gamepad_healthy(void) {
    int ver;
    if (ioctl(g_pad_fd, EVIOCGVERSION, &ver) < 0 && (errno == ENODEV || errno == EBADF)) return false;
    return evdev_path_matches(g_pad_path, g_pad_fd);
}

/* D-pad -> the raw bits, and (unless streaming) the same keypad queue as the TV remote */
static void pad_dpad_bits(void) {
    g_pad.buttons &= ~(PAD_BTN_DPAD_UP | PAD_BTN_DPAD_DOWN | PAD_BTN_DPAD_LEFT | PAD_BTN_DPAD_RIGHT);
    if (g_haty < 0) g_pad.buttons |= PAD_BTN_DPAD_UP;
    else if (g_haty > 0) g_pad.buttons |= PAD_BTN_DPAD_DOWN;
    if (g_hatx < 0) g_pad.buttons |= PAD_BTN_DPAD_LEFT;
    else if (g_hatx > 0) g_pad.buttons |= PAD_BTN_DPAD_RIGHT;
    g_chord.hidden &= g_pad.buttons;
}

static void dpad_event(int code, int value) {
    int *axis = code == ABS_HAT0X ? &g_hatx : &g_haty;
    if (*axis == value) return;
    *axis = value;
    pad_dpad_bits();
    if (g_in.streaming) return; /* the D-pad drives the console, not the UI */
    lv_key_t k = 0;
    if (value)
        k = code == ABS_HAT0X ? (value < 0 ? LV_KEY_LEFT : LV_KEY_RIGHT) : (value < 0 ? LV_KEY_PREV : LV_KEY_NEXT);
    else if (g_haty) k = g_haty < 0 ? LV_KEY_PREV : LV_KEY_NEXT; /* other axis still held */
    else if (g_hatx) k = g_hatx < 0 ? LV_KEY_LEFT : LV_KEY_RIGHT;
    if (value) keypad_push(k);
    g_dpad_key = k;
    g_dpad_next = SDL_GetTicks() + DPAD_REPEAT_DELAY;
}

/* The DS3's D-pad: four buttons where the other layouts have a hat switch. They are turned into
 * hat events, so the bits, the UI keys and their repeat stay in one place (dpad_event()). */
#define DS3_DPAD_UP    1
#define DS3_DPAD_RIGHT 2
#define DS3_DPAD_DOWN  4
#define DS3_DPAD_LEFT  8

static void ds3_dpad_event(int code, int value) {
    static const struct {
        int code;
        uint8_t bit;
    } pad[] = {
        { DS3_UP, DS3_DPAD_UP }, { DS3_RIGHT, DS3_DPAD_RIGHT }, { DS3_DOWN, DS3_DPAD_DOWN }, { DS3_LEFT, DS3_DPAD_LEFT }
    };
    for (size_t i = 0; i < sizeof(pad) / sizeof(pad[0]); i++) {
        if (pad[i].code != code) continue;
        if (value) g_ds3_dpad |= pad[i].bit;
        else g_ds3_dpad = (uint8_t)(g_ds3_dpad & ~pad[i].bit);
        break;
    }
    dpad_event(ABS_HAT0X, (g_ds3_dpad & DS3_DPAD_RIGHT ? 1 : 0) - (g_ds3_dpad & DS3_DPAD_LEFT ? 1 : 0));
    dpad_event(ABS_HAT0Y, (g_ds3_dpad & DS3_DPAD_DOWN ? 1 : 0) - (g_ds3_dpad & DS3_DPAD_UP ? 1 : 0));
}

/* normalised stick axis in -1..1 with deadzone and a soft response curve */
static float stick_axis(const axis_t *a) {
    int c = (a->min + a->max) / 2, h = (a->max - a->min) / 2;
    float v = (float)(a->value - c) / (float)(h < 1 ? 1 : h);
    if (v > -STICK_DEADZONE && v < STICK_DEADZONE) return 0;
    if (v > 1) v = 1;
    if (v < -1) v = -1;
    return v * (0.4f + 0.6f * (v < 0 ? -v : v));
}

/* Share/Options press or release: feed the delay line, and fire the menu once both are down */
static void chord_button(uint32_t btn, int value) {
    int i = btn == PAD_BTN_SHARE ? 0 : btn == PAD_BTN_OPTIONS ? 1 : -1;
    if (i < 0 || value == 2) return; /* 2: evdev auto-repeat */
    Uint32 now = SDL_GetTicks();
    if (!value) {
        g_chord.up_at[i] = now ? now : 1;
        return;
    }
    g_chord.down_at[i] = now ? now : 1;
    g_chord.up_at[i] = 0;
    if ((g_pad.buttons & CHORD_BTNS) != CHORD_BTNS) return;
    g_chord.hidden |= CHORD_BTNS;
    g_chord.down_at[0] = g_chord.down_at[1] = 0; /* neither half is replayed to the console */
    log_msg("gamepad: Share + Options -> menu");
    if (g_in.hooks.menu) g_in.hooks.menu();
}

/* the delay line: the button's state PAD_CHORD_MS ago (its last press only) */
static bool chord_delayed(int i, Uint32 now) {
    Uint32 down = g_chord.down_at[i], up = g_chord.up_at[i];
    if (!down || now - down < PAD_CHORD_MS) return false;
    return !up || now - up < PAD_CHORD_MS;
}

void gamepad_streaming(bool on) {
    motion_device_flush();
    if (!on) return;
    g_chord.hidden = g_pad.buttons;
    g_touch_click_hidden = touchpad_device_ready() && touchpad_device_state()->click;
    g_chord.down_at[0] = g_chord.down_at[1] = 0;
}

/* keep the raw button bits in step with the evdev stream, whatever the mode */
static void pad_button_bits(int code, int value) {
    for (size_t i = 0; i < g_btn_map_n; i++)
        if (g_btn_map[i].code == code) {
            if (value) g_pad.buttons |= g_btn_map[i].btn;
            else g_pad.buttons &= ~g_btn_map[i].btn;
            g_chord.hidden &= g_pad.buttons;
            chord_button(g_btn_map[i].btn, value);
            return;
        }
}

static void gamepad_button(int code, int value) {
    pad_button_bits(code, value);
    if (g_in.streaming || value != 1) return; /* streaming: the pad drives the console, not the UI */
    if (code == DS4_CROSS) {
        keypad_push(LV_KEY_ENTER);
    } else if (code == DS4_L1) {
        if (g_in.hooks.tab_step) g_in.hooks.tab_step(-1, "L1");
    } else if (code == DS4_R1) {
        if (g_in.hooks.tab_step) g_in.hooks.tab_step(+1, "R1");
    } else if (code == DS4_CIRCLE) {
        if (g_in.hooks.back) g_in.hooks.back();
    } else if (code == DS4_L2 || code == DS4_R2) {
        if (g_in.hooks.shift) g_in.hooks.shift();
    }
}

/* Left stick as a second D-pad: the dominant axis past STICK_NAV_ON presses that
 * direction, with the D-pad's auto-repeat; back under STICK_NAV_OFF releases it. */
static void stick_nav(float x, float y, Uint32 now) {
    float ax = x < 0 ? -x : x, ay = y < 0 ? -y : y;
    lv_key_t k = 0;
    if (ax >= STICK_NAV_ON || ay >= STICK_NAV_ON) {
        if (ax > ay) k = x < 0 ? LV_KEY_LEFT : LV_KEY_RIGHT;
        else k = y < 0 ? LV_KEY_PREV : LV_KEY_NEXT;
    } else if (g_stick_key && (ax >= STICK_NAV_OFF || ay >= STICK_NAV_OFF)) {
        k = g_stick_key; /* still held in the hysteresis band */
    }
    if (k != g_stick_key) {
        g_stick_key = k;
        if (!k) return;
        keypad_push(k);
        g_stick_next = now + DPAD_REPEAT_DELAY;
    } else if (k && (Sint32)(now - g_stick_next) >= 0) {
        keypad_push(k);
        g_stick_next = now + DPAD_REPEAT_MS;
    }
}

void gamepad_tick(void) {
    Uint32 now = SDL_GetTicks();
    if (g_pad_fd < 0) {
        if ((Sint32)(now - g_pad_next_scan) < 0) return;
        g_pad_next_scan = now + PAD_RESCAN_MS;
        bool again = g_pad_seen;
        if (!gamepad_try_acquire()) return;
        log_event(LOG_OK, "INPUT", "gamepad %s: %s \"%s\"", again ? "reconnected" : "connected", g_pad_path,
                  g_pad_name);
    }
    if ((Sint32)(now - g_pad_next_health) >= 0) {
        g_pad_next_health = now + PAD_HEALTH_MS;
        if (!gamepad_healthy()) {
            gamepad_lost("node gone");
            return;
        }
    }
    struct input_event ev;
    ssize_t n;
    while ((n = read(g_pad_fd, &ev, sizeof(ev))) == (ssize_t)sizeof(ev)) {
        if (ev.type == EV_SYN && ev.code == SYN_DROPPED) {
            gamepad_reset_input();
            g_input_desync = true;
            g_sync_boundary = false;
            log_msg("gamepad: input desynchronized; waiting for neutral state");
            continue;
        }
        if (g_input_desync) {
            if (ev.type == EV_SYN && ev.code == SYN_REPORT) g_sync_boundary = true;
            continue;
        }
        int raw = ev.code;
        /* the DS3's D-pad: four buttons where a hat switch would be (no table knows them) */
        if (ev.type == EV_KEY && g_layout == LAYOUT_DS3 && ds3_dpad_button(raw)) {
            probe_event(ev.type, raw, -1, ev.value);
            ds3_dpad_event(raw, ev.value);
            continue;
        }
        if (ev.type == EV_KEY && g_layout != LAYOUT_UHID) {
            int code = layout_key(ev.code);
            probe_event(ev.type, raw, code, ev.value);
            if (code < 0) continue; /* no button the tables know */
            ev.code = (uint16_t)code;
        } else {
            if (ev.type == EV_ABS) ev.code = (uint16_t)layout_abs(ev.code);
            probe_event(ev.type, raw, ev.code, ev.value);
        }
        if (ev.type == EV_KEY) gamepad_button(ev.code, ev.value);
        else if (ev.type == EV_ABS) {
            if (ev.code == ABS_X) g_lx.value = ev.value;
            else if (ev.code == ABS_Y) g_ly.value = ev.value;
            else if (ev.code == DS4_RSTICK_X) g_rx.value = ev.value;
            else if (ev.code == DS4_RSTICK_Y) g_ry.value = ev.value;
            else if (ev.code == ABS_RX) g_l2.value = ev.value; /* L2 analog is ABS_RX here */
            else if (ev.code == ABS_RY) g_r2.value = ev.value; /* R2 analog is ABS_RY here */
            else if (ev.code == ABS_HAT0X || ev.code == ABS_HAT0Y) dpad_event(ev.code, ev.value);
            /* a DS3 sends button pressures on axes named like these: g_can_touch is off for it */
            else if (g_can_touch && ev.code == ABS_MT_TRACKING_ID) {
                if (ev.value >= 0 && !g_pad.touch_down) ++g_legacy_touch_serial;
                g_pad.touch_down = ev.value >= 0;
            } else if (g_can_touch && ev.code == ABS_MT_POSITION_X) g_pad.touch_x = (uint16_t)ev.value;
            else if (g_can_touch && ev.code == ABS_MT_POSITION_Y) g_pad.touch_y = (uint16_t)ev.value;
        }
    }
    if (n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK)) {
        gamepad_lost(n == 0 ? "end of stream" : strerror(errno));
        return;
    }
    if (g_input_desync) {
        if (g_sync_boundary && gamepad_neutral(g_pad_fd)) {
            g_input_desync = g_sync_boundary = false;
            log_msg("gamepad: neutral input synchronization restored");
        }
        return;
    }
    bool motion_before = motion_device_ready();
    motion_device_tick(now);
    bool touch_before = touchpad_device_ready();
    touchpad_device_tick(now);
    if (!touchpad_device_state()->click) g_touch_click_hidden = false;
    if (touch_before != touchpad_device_ready() || motion_before != motion_device_ready()) notify_state();
    if (g_in.streaming) return; /* no scrolling or key repeat: the pad is the console's */
    float dt = g_last_tick ? (float)(now - g_last_tick) / 1000.0f : 0.0f;
    g_last_tick = now;
    if (dt > 0.1f) dt = 0.1f;

    if (g_dpad_key && now >= g_dpad_next) {
        keypad_push(g_dpad_key);
        g_dpad_next = now + DPAD_REPEAT_MS;
    }
    scroll_tick(stick_axis(&g_rx), stick_axis(&g_ry), dt);
    stick_nav(stick_axis(&g_lx), stick_axis(&g_ly), now);
}

/* ---------- raw state for the session ---------- */

static int16_t axis_i16(const axis_t *a) {
    int c = (a->min + a->max) / 2, h = (a->max - a->min) / 2;
    if (h < 1) return 0;
    int32_t v = (int32_t)(a->value - c) * 32767 / h;
    if (v > 32767) v = 32767;
    if (v < -32768) v = -32768;
    return (int16_t)v;
}

static uint8_t axis_u8(const axis_t *a, uint8_t dflt) {
    int span = a->max - a->min;
    if (span < 1) return dflt;
    int32_t v = (int32_t)(a->value - a->min) * 255 / span;
    if (v < 0) v = 0;
    if (v > 255) v = 255;
    return (uint8_t)v;
}

bool gamepad_get(input_pad_t *out) {
    if (g_pad_fd < 0 || g_input_desync || !out) return false;
    Uint32 now = SDL_GetTicks();
    out->buttons = g_pad.buttons & ~g_chord.hidden & ~CHORD_BTNS;
    if (chord_delayed(0, now)) out->buttons |= PAD_BTN_SHARE;
    if (chord_delayed(1, now)) out->buttons |= PAD_BTN_OPTIONS;
    out->l2 = axis_u8(&g_l2, 0);
    out->r2 = axis_u8(&g_r2, 0);
    out->left_x = axis_i16(&g_lx);
    out->left_y = axis_i16(&g_ly);
    out->right_x = axis_i16(&g_rx);
    out->right_y = axis_i16(&g_ry);
    memset(out->touches, 0, sizeof(out->touches));
    motion_device_take(SDL_GetTicks(), &out->motion);
    out->touch_normalized = touchpad_device_ready();
    out->touch_down = false;
    out->touch_x = out->touch_y = 0;
    if (out->touch_normalized) {
        const touchpad_state_t *touch = touchpad_device_state();
        memcpy(out->touches, touch->contacts, sizeof(out->touches));
        if (touch->click && !g_touch_click_hidden) out->buttons |= PAD_BTN_TOUCHPAD;
    } else if (g_pad.touch_down) {
        out->touches[0] = (touch_contact_t){
            .active = true, .x = g_pad.touch_x, .y = g_pad.touch_y, .serial = g_legacy_touch_serial
        };
    }
    for (unsigned i = 0; i < TOUCH_CONTACTS; i++) {
        if (!out->touches[i].active) continue;
        out->touch_down = true;
        out->touch_x = out->touches[i].x;
        out->touch_y = out->touches[i].y;
        break;
    }
    return true;
}

/* ---------- rumble (FF_RUMBLE over evdev) ---------- */

/* The motor strength is part of the effect, so a magnitude change needs a fresh
 * upload (remove the old effect, add the new one). A node without FF fails once. */
static void ff_upload(uint8_t left, uint8_t right) {
    if (g_pad_fd < 0) return;
    if (g_ff_id >= 0) {
        ioctl(g_pad_fd, EVIOCRMFF, g_ff_id);
        g_ff_id = -1;
    }
    struct ff_effect e;
    memset(&e, 0, sizeof(e));
    e.type = FF_RUMBLE;
    e.id = -1;
    e.replay.length = 0; /* infinite; play/stop with an EV_FF value of 1/0 */
    e.u.rumble.strong_magnitude = (uint16_t)(left * 257);
    e.u.rumble.weak_magnitude = (uint16_t)(right * 257);
    if (ioctl(g_pad_fd, EVIOCSFF, &e) < 0) {
        if (!g_ff_warned) {
            g_ff_warned = true;
            log_msg("gamepad: node has no force feedback");
        }
        return;
    }
    g_ff_id = e.id;
}

bool gamepad_can_rumble(void) { return g_pad_fd >= 0 && g_can_rumble; }
bool gamepad_can_motion(void) { return g_pad_fd >= 0 && motion_device_ready(); }
bool gamepad_can_touch(void) { return g_pad_fd >= 0 && (g_can_touch || touchpad_device_ready()); }

void gamepad_rumble(uint8_t left, uint8_t right) {
    if (g_pad_fd < 0 || !g_can_rumble) return;
    if (left != g_rum_l || right != g_rum_r) {
        g_rum_l = left;
        g_rum_r = right;
        ff_upload(left, right);
    }
    if (g_ff_id < 0) return;
    struct input_event ev;
    memset(&ev, 0, sizeof(ev));
    ev.type = EV_FF;
    ev.code = (uint16_t)g_ff_id;
    ev.value = (left || right) ? 1 : 0;
    if (write(g_pad_fd, &ev, sizeof(ev)) < 0) return; /* best effort */
}
