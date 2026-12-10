/* tests/host/shim/linux/input.h - minimal <linux/input.h> for macOS host tests.
 * Declares the evdev bits input/gamepad.c uses and fakes the ioctls: FIFOs in
 * the test's INPUT_DIR answer like a DualShock 4, so the real gamepad.c code
 * (scan, grab, hotplug) runs against events the test writes into the FIFO.
 * SHIM_PAD_LAYOUT=linux makes the node report BTN_THUMBR, as hid-playstation does on webOS 11;
 * SHIM_PAD_LAYOUT=hid reports all of 0x130..0x13e, a pad on the generic driver in raw HID order;
 * SHIM_PAD_LAYOUT=ds3 reports a DualShock 3 on hid-sony: the Sixaxis keys from 0x120, no hat,
 * the trigger pressures on 0x30/0x31 and no force feedback. */
#pragma once
#include <stdint.h>
#include <sys/time.h>
struct input_event {
    struct timeval time;
    uint16_t type;
    uint16_t code;
    int32_t value;
};
struct input_absinfo { int32_t value, minimum, maximum, fuzz, flat, resolution; };
struct input_id { uint16_t bustype, vendor, product, version; };
#define EV_SYN             0x00
#define SYN_REPORT         0x00
#define SYN_DROPPED        0x03
#define EV_KEY             0x01
#define EV_ABS             0x03
#define ABS_X              0x00
#define ABS_Y              0x01
#define ABS_HAT0X          0x10
#define ABS_HAT0Y          0x11
#define ABS_CNT            0x40
#define KEY_CNT            0x300
#define BTN_A              0x130
#define BTN_B              0x131
#define BTN_X              0x133
#define BTN_GAMEPAD        0x130
#define BTN_JOYSTICK       0x120
#define BTN_C              0x132
#define BTN_Z              0x135
#define BTN_THUMBR         0x13e
#define EVIOCGBIT(ev, len) (0x1000 + (ev))
#define EVIOCGNAME(len)    (0x2000 + (len))
#define EVIOCGKEY(len)     (0x7000 + (len))
#define EVIOCGRAB          0x3000
#define EVIOCGABS(abs)     (0x4000 + (abs))
#define ABS_Z              0x02
#define ABS_RZ             0x05
#define ABS_RX             0x03 /* L2 analog on this TV */
#define ABS_RY             0x04 /* R2 analog on this TV */
#define ABS_MT_POSITION_X  0x35
#define ABS_MT_POSITION_Y  0x36
#define ABS_MT_TRACKING_ID 0x39
#define EVIOCGVERSION      0x5000
#define EV_FF              0x15
#define FF_RUMBLE          0x50
#define FF_PERIODIC        0x51
#define FF_CONSTANT        0x52
#define FF_CNT             0x80
#define BTN_MISC           0x100
#define EVIOCGID           0x6000
#define EVIOCSFF           0x40204580
#define EVIOCRMFF          0x40044581
struct ff_rumble_effect { uint16_t strong_magnitude, weak_magnitude; };
struct ff_effect {
    uint16_t type;
    int16_t id;
    uint16_t direction;
    struct { uint16_t length, delay; } replay;
    union { struct ff_rumble_effect rumble; } u;
};
#include <stdarg.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <sys/stat.h>

static int shim_ioctl(int fd, unsigned long req, ...) {
    va_list ap;
    va_start(ap, req);
    void *arg = va_arg(ap, void *);
    va_end(ap);
    struct stat st;
    if (fstat(fd, &st) < 0) {
        errno = EBADF;
        return -1;
    }
    if (!S_ISFIFO(st.st_mode)) {
        errno = ENOTTY;
        return -1;
    }
    const char *layout = getenv("SHIM_PAD_LAYOUT");
    const char *held = getenv("SHIM_PAD_HELD");
    if (req == EVIOCGKEY((KEY_CNT + 7) / 8)) {
        if (held && !strcmp(held, "unknown")) {
            errno = EIO;
            return -1;
        }
        memset(arg, 0, (KEY_CNT + 7) / 8);
        if (held && !strcmp(held, "button")) ((unsigned char *)arg)[BTN_A / 8] |= 1 << (BTN_A % 8);
        return 0;
    }
    if (req == 0x1000 + EV_KEY) {
        memset(arg, 0, (KEY_CNT + 7) / 8);
        if (layout && !strcmp(layout, "ds3")) {
            for (int k = 0x120; k <= 0x12f; k++) ((unsigned char *)arg)[k / 8] |= 1 << (k % 8);
            for (int k = 0x2c0; k <= 0x2c2; k++) ((unsigned char *)arg)[k / 8] |= 1 << (k % 8);
            return 0;
        }
        ((unsigned char *)arg)[0x130 / 8] |= 1 << (0x130 % 8);
        if (layout && !strcmp(layout, "linux")) ((unsigned char *)arg)[BTN_THUMBR / 8] |= 1 << (BTN_THUMBR % 8);
        if (layout && !strcmp(layout, "hid"))
            for (int k = 0x130; k <= BTN_THUMBR; k++) ((unsigned char *)arg)[k / 8] |= 1 << (k % 8);
        return 0;
    }
    /* SHIM_PAD_NAME picks the controller; a DualSense on webOS 6 has no touches and no rumble, while
     * SHIM_PAD_LAYOUT=linux gives it webOS 11's hid-playstation rumble */
    const char *name = getenv("SHIM_PAD_NAME") ? getenv("SHIM_PAD_NAME") : "Wireless Controller";
    bool dualsense = strstr(name, "DualSense") != NULL, ds3 = layout && !strcmp(layout, "ds3");
    if (req == 0x1000 + EV_ABS) {
        memset(arg, 0, (ABS_CNT + 7) / 8);
        ((unsigned char *)arg)[0] |= 3;
        if (!ds3) ((unsigned char *)arg)[ABS_HAT0Y / 8] |= 1 << (ABS_HAT0Y % 8);
        if (ds3) /* the sticks, then 19 button pressures from 0x28 and the motion axes from 0x3b */
            for (int k = 0x28; k <= 0x3e; k++) ((unsigned char *)arg)[k / 8] |= 1 << (k % 8);
        else if (!dualsense) ((unsigned char *)arg)[ABS_MT_POSITION_X / 8] |= 1 << (ABS_MT_POSITION_X % 8);
        return 0;
    }
    if (req == 0x1000 + EV_FF) {
        if (ds3) { /* LG's kernel builds hid-sony without CONFIG_SONY_FF: an empty bitmap */
            memset(arg, 0, (FF_CNT + 7) / 8);
            return 0;
        }
        if (dualsense && !(layout && !strcmp(layout, "linux"))) {
            errno = EINVAL;
            return -1;
        }
        memset(arg, 0, (FF_CNT + 7) / 8);
        ((unsigned char *)arg)[FF_RUMBLE / 8] |= 1 << (FF_RUMBLE % 8);
        return 0;
    }
    if (req > 0x2000 && req < 0x3000) {
        size_t len = req - 0x2000;
        size_t n = strlen(name);
        if (n >= len) n = len - 1;
        memcpy(arg, name, n);
        ((char *)arg)[n] = '\0';
        return 0;
    }
    if (req == 0x3000) {
        if (held && !strcmp(held, "grab-fail")) {
            errno = EBUSY;
            return -1;
        }
        return 0;
    }
    if (req >= 0x4000 && req < 0x4040) {
        struct input_absinfo *ai = arg;
        memset(ai, 0, sizeof(*ai));
        ai->maximum = 255;
        ai->value = 128;
        if (req == EVIOCGABS(ABS_Y) && held && !strcmp(held, "stick")) ai->value = 255;
        if (req == EVIOCGABS(ABS_HAT0Y)) {
            ai->minimum = -1;
            ai->maximum = 1;
            ai->value = held && !strcmp(held, "hat") ? 1 : 0;
        }
        /* the DS3's triggers travel on axes of their own: a range unlike the others tells a grab
         * that reads the right ones from one that asks for ABS_RX / ABS_RY */
        if (ds3 && (req == 0x4000 + 0x30 || req == 0x4000 + 0x31)) {
            ai->maximum = 100;
            ai->value = 0;
        }
        return 0;
    }
    if (req == EVIOCGVERSION) {
        *(int *)arg = 0x10001;
        return 0;
    }
    if (req == EVIOCGID) {
        struct input_id *id = arg;
        id->bustype = 5;
        id->vendor = 0x054c;
        id->product = 0x09cc;
        id->version = 0x8100;
        return 0;
    }
    errno = ENOTTY;
    return -1;
}
#define ioctl shim_ioctl
