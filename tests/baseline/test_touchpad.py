"""Exercise production M3 parser, wire mapping and actual Linux device reader with fake ioctl/FIFOs.
No real input devices, MAC addresses, root, or TV needed."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]

DRIVER = r'''
#include "input/touchpad.h"
#include "input/touchpad_device.h"
#include "log.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

static const char *selected = "AA:BB:CC:DD:EE:01";
static const char *foreign = "AA:BB:CC:DD:EE:02";
static struct {
    ino_t ino;
    uint16_t bus, vendor, product;
    const char *address;
    bool mt, grab;
    unsigned grabbed, released;
} nodes[8];
static char paths[8][512];
static unsigned node_count;

void log_msg(const char *fmt, ...) { (void)fmt; }
void log_probe(const char *fmt, ...) { (void)fmt; }

static unsigned node_for_fd(int fd) {
    struct stat st;
    assert(fstat(fd, &st) == 0);
    for (unsigned i = 0; i < node_count; i++)
        if (nodes[i].ino && st.st_ino == nodes[i].ino) return i;
    return node_count;
}

static void bit(unsigned char *a, unsigned i) { a[i/8] |= 1u << (i%8); }

int touch_test_ioctl(int fd, unsigned long req, ...) {
    unsigned i = node_for_fd(fd);
    if (i == node_count) { errno = ENOTTY; return -1; }
    va_list ap;
    va_start(ap, req);
    if (req == EVIOCGRAB) {
        int value = va_arg(ap, int);
        va_end(ap);
        if (!nodes[i].grab && value) { errno = EPERM; return -1; }
        if (value) nodes[i].grabbed++; else nodes[i].released++;
        return 0;
    }
    void *arg = va_arg(ap, void *);
    va_end(ap);
    if (req == EVIOCGID) {
        struct input_id *id = arg;
        *id = (struct input_id){ .bustype = nodes[i].bus, .vendor = nodes[i].vendor, .product = nodes[i].product };
        return 0;
    }
    if (req == EVIOCGUNIQ(18)) {
        size_t n = strlen(nodes[i].address) + 1;
        assert(n <= 18);
        memcpy(arg, nodes[i].address, n);
        return (int)n;
    }
    if (req == EVIOCGBIT(EV_ABS, (ABS_CNT+7)/8)) {
        memset(arg, 0, (ABS_CNT+7)/8);
        if (nodes[i].mt) {
            bit(arg, ABS_MT_SLOT); bit(arg, ABS_MT_TRACKING_ID);
            bit(arg, ABS_MT_POSITION_X); bit(arg, ABS_MT_POSITION_Y);
        } else { bit(arg, ABS_X); bit(arg, ABS_Y); }
        return 0;
    }
    if (req == EVIOCGBIT(EV_KEY, (KEY_CNT+7)/8)) {
        memset(arg, 0, (KEY_CNT+7)/8);
        bit(arg, nodes[i].mt ? BTN_LEFT : BTN_GAMEPAD);
        return 0;
    }
    struct input_absinfo *a = arg;
    if (req == EVIOCGABS(ABS_MT_SLOT)) {
        *a = (struct input_absinfo){ .maximum = 1, .value = 0 };
        return 0;
    }
    if (req == EVIOCGABS(ABS_MT_POSITION_X)) {
        *a = (struct input_absinfo){ .minimum = 10, .maximum = 1930 };
        return 0;
    }
    if (req == EVIOCGABS(ABS_MT_POSITION_Y)) {
        *a = (struct input_absinfo){ .minimum = -20, .maximum = 1060 };
        return 0;
    }
    if (req == EVIOCGMTSLOTS(3*sizeof(int32_t))) {
        int32_t *p = arg;
        assert(p[0] == ABS_MT_POSITION_X || p[0] == ABS_MT_POSITION_Y);
        p[1] = p[2] = p[0] == ABS_MT_POSITION_X ? 10 : -20;
        return 0;
    }
    errno = ENOTTY;
    return -1;
}

static int node(const char *dir, const char *name, const char *address, bool mt, bool grab) {
    unsigned i = node_count++;
    assert(i < 8);
    int n = snprintf(paths[i], sizeof(paths[i]), "%s/%s", dir, name);
    assert(n > 0 && (size_t)n < sizeof(paths[i]));
    assert(mkfifo(paths[i], 0600) == 0);
    int fd = open(paths[i], O_RDWR | O_NONBLOCK);
    assert(fd >= 0);
    struct stat st;
    assert(fstat(fd, &st) == 0);
    nodes[i].ino = st.st_ino;
    nodes[i].bus = 5; nodes[i].vendor = 0x054c; nodes[i].product = 0x0ce6;
    nodes[i].address = address; nodes[i].mt = mt; nodes[i].grab = grab;
    return fd;
}

static void ev(int fd, unsigned type, unsigned code, int value) {
    struct input_event e = { .type = (uint16_t)type, .code = (uint16_t)code, .value = value };
    assert(write(fd, &e, sizeof(e)) == sizeof(e));
}
static void report(int fd) { ev(fd, EV_SYN, SYN_REPORT, 0); }
static void finger(int fd, int slot, int id, int x, int y) {
    ev(fd, EV_ABS, ABS_MT_SLOT, slot);
    ev(fd, EV_ABS, ABS_MT_TRACKING_ID, id);
    ev(fd, EV_ABS, ABS_MT_POSITION_X, x);
    ev(fd, EV_ABS, ABS_MT_POSITION_Y, y);
}

int main(int argc, char **argv) {
    assert(argc == 2);
    assert(touchpad_identity_match(5, 0x054c, 0x0ce6, selected, "aa:bb:cc:dd:ee:01"));
    assert(!touchpad_identity_match(5, 0x054c, 0x0ce6, selected, foreign));
    assert(!touchpad_identity_match(3, 0x054c, 0x0ce6, selected, selected));
    assert(!touchpad_identity_match(5, 0x054c, 0x0ce6, selected, ""));
    assert(!touchpad_identity_match(5, 0x054c, 0x09cc, selected, selected));

    int primary = node(argv[1], "event10", selected, false, true);
    int alien = node(argv[1], "event11", foreign, true, true);
    int motion = node(argv[1], "event12", selected, false, true);
    int pad = node(argv[1], "event13", selected, true, true);
    int ambiguous = node(argv[1], "event14", selected, true, true);
    touchpad_device_select(primary, argv[1]);
    touchpad_device_tick(0);
    assert(!touchpad_device_ready());
    assert(!nodes[3].grabbed && !nodes[4].grabbed);
    assert(unlink(paths[4]) == 0); close(ambiguous); nodes[4].ino = 0;
    touchpad_device_tick(1500);
    assert(touchpad_device_ready() && nodes[3].grabbed == 1);
    assert(!nodes[0].grabbed && !nodes[1].grabbed && !nodes[2].grabbed);
    puts("TOUCHPAD_SIBLING_IDENTITY_AND_AMBIGUITY=PASS");

    const touchpad_state_t *s = touchpad_device_state();
    assert(!s->contacts[0].active && !s->contacts[1].active && !s->click);
    /* a complete frame only; first slot clamps to bounds, second independent */
    finger(pad, 0, 40, -100, 99999);
    touchpad_device_tick(1505);
    assert(!s->contacts[0].active);
    finger(pad, 1, 41, 1930, -20);
    report(pad);
    touchpad_device_tick(1510);
    assert(s->contacts[0].active && s->contacts[1].active);
    assert(s->contacts[0].x == 0 && s->contacts[0].y == 1079);
    assert(s->contacts[1].x == 1919 && s->contacts[1].y == 0);
    assert(s->contacts[0].serial != s->contacts[1].serial);
    uint32_t first = s->contacts[0].serial, second = s->contacts[1].serial;

    touch_wire_t w = {0};
    touch_wire_update(&w, s->contacts, true, true);
    uint8_t id0 = w.contacts[0].id, id1 = w.contacts[1].id;
    assert(id0 != id1 && w.contacts[0].y == 1079 && w.contacts[1].x == 1919);
    ev(pad, EV_ABS, ABS_MT_SLOT, 0);
    ev(pad, EV_ABS, ABS_MT_POSITION_X, 970);
    ev(pad, EV_KEY, BTN_LEFT, 1);
    report(pad); touchpad_device_tick(1515);
    assert(s->click && s->contacts[0].serial == first && s->contacts[1].serial == second);
    assert(s->contacts[0].x == 959);
    touch_wire_update(&w, s->contacts, true, false);
    assert(w.contacts[0].id == id0 && w.contacts[1].id == id1);
    assert(w.contacts[0].y == 942 && w.contacts[1].x == 1920);
    ev(pad, EV_ABS, ABS_MT_TRACKING_ID, -1);
    report(pad); touchpad_device_tick(1520);
    assert(!s->contacts[0].active && s->contacts[1].active && s->click);
    touch_wire_update(&w, s->contacts, true, true);
    assert(!w.contacts[0].active && w.contacts[1].id == id1);
    finger(pad, 0, 42, 10, -20);
    ev(pad, EV_KEY, BTN_LEFT, 0);
    report(pad); touchpad_device_tick(1525);
    assert(s->contacts[0].active && s->contacts[0].serial != first && !s->click);
    w.next_id = id1; /* wrap/collision guard with still-held second finger */
    touch_wire_update(&w, s->contacts, true, true);
    assert(w.contacts[0].id != id1 && w.contacts[1].id == id1);
    puts("TOUCHPAD_MULTITOUCH_COORDINATES_CLICK_IDS=PASS");

    /* Ignore events in an invalid slot; SYN_DROPPED releases immediately,
       ignores partial frame, then accepts fresh touches only. */
    finger(pad, 7, 99, 0, 0); report(pad); touchpad_device_tick(1530);
    assert(s->contacts[0].active && s->contacts[1].active);
    ev(pad, EV_SYN, SYN_DROPPED, 0);
    touchpad_device_tick(1535);
    assert(!s->contacts[0].active && !s->contacts[1].active && !s->click);
    finger(pad, 0, 55, 10, 1060);
    report(pad); touchpad_device_tick(1540);
    assert(!s->contacts[0].active);
    finger(pad, 0, 56, 1930, 1060);
    report(pad); touchpad_device_tick(1545);
    assert(s->contacts[0].active && s->contacts[0].x == 1919);
    touch_wire_update(&w, s->contacts, true, true);
    touch_contact_t empty[2] = {0};
    touch_wire_update(&w, empty, false, true);
    assert(!w.contacts[0].active && !w.contacts[1].active);
    touch_wire_update(&w, s->contacts, true, true);
    assert(w.contacts[0].active);
    puts("TOUCHPAD_SYN_DROPPED_AND_REMOTE_RELEASE=PASS");

    /* Sibling lost independently, then reappears with a new event number. */
    uint32_t old_serial = s->contacts[0].serial;
    assert(unlink(paths[3]) == 0); close(pad);
    touchpad_device_tick(3500);
    assert(!touchpad_device_ready() && !s->contacts[0].active && !s->click);
    nodes[3].ino = 0;
    int refused = node(argv[1], "event21", selected, true, false);
    touchpad_device_tick(5000);
    assert(!touchpad_device_ready());
    assert(unlink(paths[5]) == 0); close(refused); nodes[5].ino = 0;
    int replacement = node(argv[1], "event27", "aa:bb:cc:dd:ee:01", true, true);
    touchpad_device_tick(6500);
    assert(touchpad_device_ready());
    finger(replacement, 0, 56, 10, -20); report(replacement); touchpad_device_tick(6505);
    assert(s->contacts[0].active && s->contacts[0].serial != old_serial);
    touchpad_device_close();
    assert(!touchpad_device_ready() && !s->contacts[0].active && !s->click);
    assert(nodes[6].released == 1);
    close(primary); close(alien); close(motion); close(replacement);
    puts("TOUCHPAD_RECONNECT_AND_GRAB_REFUSAL=PASS");
    puts("TOUCHPAD_MOCK_EVDEV=PASS");
    return 0;
}
'''

def main():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        driver = base / "driver.c"
        driver.write_text(DRIVER)
        exe = base / "test-touchpad"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-fno-sanitize-recover=all",
                        "-Dioctl=touch_test_ioctl", "-DHOTARU_TEST_EVDEV_FIFO=1", "-I", str(ROOT / "src"), str(driver),
                        str(ROOT / "src/input/touchpad.c"), str(ROOT / "src/input/touchpad_device.c"),
                        str(ROOT / "src/input/trigger_report.c"), "-o", str(exe)], check=True)
        subprocess.run([str(exe), str(base)], check=True)

if __name__ == "__main__":
    main()
