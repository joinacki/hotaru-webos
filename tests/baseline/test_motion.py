"""M4 acceptance: actual evdev reader with FIFO/ioctl doubles and real pinned libchiaki fusion."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]

DRIVER = r'''
#include "input/motion_device.h"
#include "chiaki/motion_fusion.h"
#include "log.h"
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

static const char *selected = "AA:BB:CC:DD:EE:01";
static const char *foreign = "AA:BB:CC:DD:EE:02";
static const unsigned axes[6] = { ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ };
static struct {
    ino_t ino;
    const char *address;
    bool prop, grab, bad_resolution;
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

int motion_test_ioctl(int fd, unsigned long req, ...) {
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
        *(struct input_id *)arg = (struct input_id){ .bustype = 5, .vendor = 0x054c, .product = 0x0ce6 };
        return 0;
    }
    if (req == EVIOCGUNIQ(18)) {
        size_t n = strlen(nodes[i].address) + 1;
        assert(n <= 18);
        memcpy(arg, nodes[i].address, n);
        return (int)n;
    }
    if (req == EVIOCGPROP((INPUT_PROP_CNT+7)/8)) {
        memset(arg, 0, (INPUT_PROP_CNT+7)/8);
        if (nodes[i].prop) bit(arg, INPUT_PROP_ACCELEROMETER);
        return 0;
    }
    if (req == EVIOCGBIT(EV_ABS, (ABS_CNT+7)/8)) {
        memset(arg, 0, (ABS_CNT+7)/8);
        for (unsigned j = 0; j < 6; j++) bit(arg, axes[j]);
        return 0;
    }
    if (req == EVIOCGBIT(EV_MSC, (MSC_CNT+7)/8)) {
        memset(arg, 0, (MSC_CNT+7)/8);
        bit(arg, MSC_TIMESTAMP);
        return 0;
    }
    for (unsigned j = 0; j < 6; j++) {
        if (req == EVIOCGABS(axes[j])) {
            int r = j < 3 ? 8192 : 1024;
            int range = r * (j < 3 ? 4 : 2048);
            *(struct input_absinfo *)arg = (struct input_absinfo){
                .minimum = -range, .maximum = range, .resolution = nodes[i].bad_resolution ? 0 : r,
                .value = j == 1 ? 8192 : 0 };
            return 0;
        }
    }
    errno = ENOTTY;
    return -1;
}

static int node(const char *dir, const char *name, const char *address, bool prop, bool grab, bool bad) {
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
    nodes[i].address = address;
    nodes[i].prop = prop; nodes[i].grab = grab; nodes[i].bad_resolution = bad;
    return fd;
}

static void ev(int fd, unsigned type, unsigned code, int value) {
    struct input_event e = { .type = (uint16_t)type, .code = (uint16_t)code, .value = value };
    assert(write(fd, &e, sizeof(e)) == sizeof(e));
}
static void report(int fd, uint32_t t) {
    ev(fd, EV_MSC, MSC_TIMESTAMP, (int32_t)t);
    ev(fd, EV_SYN, SYN_REPORT, 0);
}
static bool near(float a, float b) { return fabsf(a-b) < 0.0001f; }
static void idle(const ChiakiControllerState *s) {
    assert(s->gyro_x == 0 && s->gyro_y == 0 && s->gyro_z == 0);
    assert(s->accel_x == 0 && s->accel_y == 1 && s->accel_z == 0);
    assert(s->orient_x == 0 && s->orient_y == 0 && s->orient_z == 0 && s->orient_w == 1);
}
static void take(uint32_t now, motion_batch_t *b) { motion_device_tick(now); motion_device_take(now, b); }

int main(int argc, char **argv) {
    assert(argc == 2);
    int primary = node(argv[1], "event10", selected, false, true, false);
    int alien = node(argv[1], "event11", foreign, true, true, false);
    int touch = node(argv[1], "event12", selected, false, true, false);
    int bad = node(argv[1], "event13", selected, true, true, true);
    int pad = node(argv[1], "event14", selected, true, true, false);
    int duplicate = node(argv[1], "event15", selected, true, true, false);
    motion_device_select(primary, argv[1]);
    motion_device_tick(0);
    assert(!motion_device_ready());
    assert(unlink(paths[5]) == 0); close(duplicate); nodes[5].ino = 0;
    motion_device_tick(1500);
    assert(motion_device_ready() && nodes[4].grabbed == 1);
    for (unsigned i = 0; i < 4; i++) assert(!nodes[i].grabbed);
    puts("MOTION_SIBLING_IDENTITY_CAPABILITIES=PASS");

    motion_batch_t b;
    motion_device_take(1501, &b);
    assert(!b.valid && b.count == 0);
    ev(pad, EV_ABS, ABS_X, 4096);
    ev(pad, EV_ABS, ABS_Z, -8192);
    ev(pad, EV_ABS, ABS_RX, 90*1024);
    ev(pad, EV_ABS, ABS_RY, -180*1024);
    ev(pad, EV_ABS, ABS_RZ, 45*1024);
    take(1502, &b);
    assert(!b.valid); /* no SYN_REPORT/timestamp: never expose partial axes */
    report(pad, UINT32_MAX-3999u);
    take(1503, &b);
    assert(b.valid && b.count == 1);
    motion_sample_t s = b.samples[0];
    assert(near(s.accel[0], .5f) && near(s.accel[1], 1.f) && near(s.accel[2], -1.f));
    assert(near(s.gyro[0], 1.570796327f) && near(s.gyro[1], -3.141592654f) && near(s.gyro[2], .785398163f));
    uint32_t generation = b.generation;
    motion_fusion_t f;
    ChiakiControllerState st;
    chiaki_controller_state_set_idle(&st);
    motion_fusion_reset(&f);
    motion_fusion_apply(&f, &b, false, &st);
    assert(near(st.gyro_x, s.gyro[0]) && near(st.accel_z, -1.f));
    report(pad, 4000);
    report(pad, 8000);
    report(pad, 8000);
    take(1510, &b);
    assert(b.valid && b.count == 2 && b.generation == generation);
    motion_fusion_apply(&f, &b, false, &st);
    assert(f.tracker.sample_index == 3 && f.tracker.timestamp == 8000);
    assert(isfinite(st.orient_x) && isfinite(st.orient_y) && isfinite(st.orient_z) && isfinite(st.orient_w));
    float norm = st.orient_x*st.orient_x + st.orient_y*st.orient_y + st.orient_z*st.orient_z + st.orient_w*st.orient_w;
    assert(fabsf(norm - 1.f) < .02f);
    assert(fabsf(st.orient_x)+fabsf(st.orient_y)+fabsf(st.orient_z) > .001f);
    puts("MOTION_UNITS_TIMESTAMP_WRAP_REAL_FUSION=PASS");

    take(1511, &b);
    assert(b.valid && b.count == 0);
    motion_fusion_apply(&f, &b, true, &st); /* wait for next fresh sample */
    assert(f.recenter);
    report(pad, 12000);
    take(1515, &b);
    motion_fusion_apply(&f, &b, false, &st);
    assert(!f.recenter && f.tracker.sample_index == 1);
    assert(near(st.accel_x, 0.f) && near(st.accel_y, 1.f) && near(st.accel_z, 0.f));
    assert(near(st.orient_w, 1.f) && near(st.orient_x, 0.f));
    puts("MOTION_CONSOLE_RECENTER=PASS");

    /* Timestamp gap, invalid measurement and stale state are fail-closed. */
    report(pad, 200000);
    take(1520, &b);
    assert(b.count == 1 && b.generation != generation);
    motion_fusion_apply(&f, &b, false, &st);
    assert(f.tracker.sample_index == 1);
    b.samples[0].gyro[0] = NAN;
    motion_fusion_apply(&f, &b, false, &st);
    idle(&st);
    motion_device_take(1700, &b);
    assert(!b.valid);
    motion_fusion_apply(&f, &b, false, &st);
    idle(&st);
    puts("MOTION_GAP_STALE_AND_NONFINITE_NEUTRAL=PASS");

    ev(pad, EV_SYN, SYN_DROPPED, 0);
    ev(pad, EV_ABS, ABS_X, 12345);
    report(pad, 220000);
    take(1710, &b);
    assert(!b.valid);
    ev(pad, EV_ABS, ABS_X, 999999);
    report(pad, 224000);
    take(1715, &b);
    assert(b.valid && b.count == 1 && near(b.samples[0].accel[0], 4.f));
    motion_device_flush();
    motion_device_take(1716, &b);
    assert(!b.valid);
    motion_fusion_apply(&f, &b, false, &st);
    idle(&st);
    puts("MOTION_DROPPED_CLAMP_AND_FLUSH=PASS");

    report(pad, 228000);
    take(1720, &b);
    generation = b.generation;
    for (unsigned i = 1; i <= MOTION_BATCH_MAX+2; i++) report(pad, 228000 + 4000*i);
    take(1725, &b);
    assert(b.valid && b.count == 2 && b.generation != generation);
    motion_fusion_apply(&f, &b, false, &st);
    assert(f.tracker.sample_index == 2);
    puts("MOTION_BOUNDED_BATCH_OVERFLOW=PASS");

    assert(unlink(paths[4]) == 0); close(pad);
    take(3500, &b);
    assert(!motion_device_ready() && !b.valid);
    nodes[4].ino = 0;
    int refused = node(argv[1], "event21", selected, true, false, false);
    motion_device_tick(5000);
    assert(!motion_device_ready());
    assert(unlink(paths[6]) == 0); close(refused); nodes[6].ino = 0;
    int replacement = node(argv[1], "event27", "aa:bb:cc:dd:ee:01", true, true, false);
    motion_device_tick(6500);
    assert(motion_device_ready() && nodes[7].grabbed == 1);
    report(replacement, 0);
    take(6505, &b);
    assert(b.valid && b.count == 1 && b.samples[0].timestamp_us == 0);
    motion_device_close();
    motion_device_take(6510, &b);
    assert(!motion_device_ready() && !b.valid && nodes[7].released == 1);
    motion_fusion_apply(&f, &b, false, &st);
    idle(&st);
    close(primary); close(alien); close(touch); close(bad); close(replacement);
    puts("MOTION_RECONNECT_AND_GRAB_REFUSAL=PASS");
    puts("MOTION_MOCK_EVDEV_AND_REAL_CHIAKI=PASS");
    return 0;
}
'''

def main():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        driver = base / "driver.c"
        driver.write_text(DRIVER)
        exe = base / "test-motion"
        lib = ROOT / "chiaki-ng/lib"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-fno-sanitize-recover=all",
                        "-DHOTARU_HAVE_LIBCHIAKI=1", "-Dioctl=motion_test_ioctl", "-DHOTARU_TEST_EVDEV_FIFO=1",
                        "-I", str(ROOT / "src"), "-I", str(lib / "include"), str(driver),
                        str(ROOT / "src/input/motion_sensor.c"), str(ROOT / "src/input/motion_device.c"),
                        str(ROOT / "src/input/touchpad.c"), str(ROOT / "src/input/trigger_report.c"),
                        str(ROOT / "src/chiaki/motion_fusion.c"), str(lib / "src/orientation.c"),
                        str(lib / "src/controller.c"), "-lm", "-o", str(exe)], check=True)
        subprocess.run([str(exe), str(base)], check=True)

if __name__ == "__main__":
    main()
