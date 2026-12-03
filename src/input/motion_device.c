/* Read only the motion sibling of the selected Bluetooth DualSense. */
#include "motion_device.h"

#include <linux/input.h>

/* Older webOS SDK headers omit newer evdev UAPI names, although the C5
 * kernel implements these ioctls. The Linux ABI values are stable. */
#ifdef HOTARU_HAVE_NDL
#ifndef EVIOCGPROP
#define EVIOCGPROP(len) _IOC(_IOC_READ, 'E', 0x09, len)
#endif
#ifndef INPUT_PROP_ACCELEROMETER
#define INPUT_PROP_ACCELEROMETER 0x06
#endif
#ifndef INPUT_PROP_CNT
#define INPUT_PROP_CNT 0x20
#endif
#ifndef MSC_TIMESTAMP
#define MSC_TIMESTAMP 0x05
#endif
#endif

#if defined(EVIOCGUNIQ) && defined(EVIOCGPROP) && defined(INPUT_PROP_ACCELEROMETER) && defined(MSC_TIMESTAMP)
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../log.h"
#include "touchpad.h"

#define BIT(bits, n)        (((bits)[(n) / 8] >> ((n) % 8)) & 1u)
#define MOTION_SCAN_MS      1500u
#define MOTION_HEALTH_MS    2000u
#define MOTION_EVENT_BUDGET 512u

static const unsigned g_axes[MOTION_AXES] = { ABS_X, ABS_Y, ABS_Z, ABS_RX, ABS_RY, ABS_RZ };
static int g_fd = -1;
static char g_address[19], g_directory[300], g_path[600];
static struct stat g_primary;
static motion_sensor_t g_sensor;
static uint32_t g_scan, g_health;
static bool g_scan_due, g_grab_warned, g_seen_frame;

static bool identity(int fd, struct input_id *id, char address[19]) {
    memset(address, 0, 19);
    return ioctl(fd, EVIOCGID, id) >= 0 && ioctl(fd, EVIOCGUNIQ(18), address) > 0;
}

static bool same_node(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino && a->st_rdev == b->st_rdev;
}

static void drop(void) {
    if (g_fd >= 0) {
        ioctl(g_fd, EVIOCGRAB, 0);
        close(g_fd);
        g_fd = -1;
        log_msg("motion: sensor sibling detached");
    }
    motion_sensor_reset(&g_sensor);
    g_sensor.configured = false;
}

void motion_device_close(void) {
    drop();
    g_address[0] = g_directory[0] = '\0';
}

void motion_device_select(int pad_fd, const char *directory) {
    motion_device_close();
    struct input_id id = { 0 };
    char address[19];
    if (!directory || strlen(directory) >= sizeof(g_directory) || fstat(pad_fd, &g_primary) < 0 ||
        !identity(pad_fd, &id, address) ||
        !touchpad_identity_match(id.bustype, id.vendor, id.product, address, address))
        return;
    memcpy(g_address, address, sizeof(g_address));
    snprintf(g_directory, sizeof(g_directory), "%s", directory);
    g_scan_due = true;
    g_grab_warned = false;
}

static bool seed(void) {
    for (unsigned i = 0; i < MOTION_AXES; i++) {
        struct input_absinfo ai;
        if (ioctl(g_fd, EVIOCGABS(g_axes[i]), &ai) < 0) {
            motion_sensor_reset(&g_sensor);
            return false;
        }
        motion_sensor_axis(&g_sensor, i, ai.value);
    }
    return true;
}

static bool candidate(int fd, motion_sensor_t *sensor) {
    struct input_id id = { 0 };
    struct stat st;
    char address[19];
    unsigned char props[(INPUT_PROP_CNT + 7) / 8] = { 0 };
    unsigned char abs[(ABS_CNT + 7) / 8] = { 0 }, msc[(MSC_CNT + 7) / 8] = { 0 };
    if (fstat(fd, &st) < 0 || same_node(&st, &g_primary) || !identity(fd, &id, address) ||
        !touchpad_identity_match(id.bustype, id.vendor, id.product, g_address, address) ||
        ioctl(fd, EVIOCGPROP(sizeof(props)), props) < 0 || !BIT(props, INPUT_PROP_ACCELEROMETER) ||
        ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs)), abs) < 0 || ioctl(fd, EVIOCGBIT(EV_MSC, sizeof(msc)), msc) < 0 ||
        !BIT(msc, MSC_TIMESTAMP))
        return false;
    int32_t lo[MOTION_AXES], hi[MOTION_AXES], res[MOTION_AXES];
    for (unsigned i = 0; i < MOTION_AXES; i++) {
        struct input_absinfo ai;
        if (!BIT(abs, g_axes[i]) || ioctl(fd, EVIOCGABS(g_axes[i]), &ai) < 0) return false;
        lo[i] = ai.minimum;
        hi[i] = ai.maximum;
        res[i] = ai.resolution;
    }
    return motion_sensor_configure(sensor, lo, hi, res);
}

static void scan(uint32_t now) {
    DIR *dir = opendir(g_directory);
    if (!dir) return;
    int selected = -1;
    motion_sensor_t chosen = { 0 };
    for (struct dirent *e; (e = readdir(dir));) {
        if (strncmp(e->d_name, "event", 5) != 0 || !e->d_name[5] || e->d_name[5 + strspn(e->d_name + 5, "0123456789")])
            continue;
        char path[600];
        int n = snprintf(path, sizeof(path), "%s/%s", g_directory, e->d_name);
        if (n < 0 || (size_t)n >= sizeof(path)) continue;
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) continue;
        motion_sensor_t sensor = { 0 };
        if (!candidate(fd, &sensor)) {
            close(fd);
            continue;
        }
        if (selected >= 0) {
            close(fd);
            close(selected);
            selected = -1;
            log_msg("motion: ambiguous matching siblings; none selected");
            break;
        }
        selected = fd;
        chosen = sensor;
        snprintf(g_path, sizeof(g_path), "%s", path);
    }
    closedir(dir);
    if (selected < 0) return;
    if (ioctl(selected, EVIOCGRAB, 1) < 0) {
        if (!g_grab_warned) log_msg("motion: sibling grab refused");
        g_grab_warned = true;
        close(selected);
        return;
    }
    g_fd = selected;
    chosen.generation = g_sensor.generation + 1u;
    g_sensor = chosen;
    if (!seed()) {
        drop();
        return;
    }
    g_health = now + MOTION_HEALTH_MS;
    g_seen_frame = false;
    log_msg("motion: matched Bluetooth DualSense sensor sibling; six calibrated axes");
    log_msg("motion: resolutions accel %d/%d/%d gyro %d/%d/%d", g_sensor.resolution[0], g_sensor.resolution[1],
            g_sensor.resolution[2], g_sensor.resolution[3], g_sensor.resolution[4], g_sensor.resolution[5]);
}

bool motion_device_ready(void) { return g_fd >= 0; }

void motion_device_flush(void) {
    motion_sensor_reset(&g_sensor);
    if (g_fd >= 0 && !seed()) drop();
}

void motion_device_take(uint32_t now, motion_batch_t *out) {
    bool before = g_sensor.have_frame;
    motion_sensor_take(&g_sensor, now, out);
    if (before && !out->valid && g_fd >= 0 && !seed()) drop();
}

void motion_device_tick(uint32_t now) {
    if (!g_address[0]) return;
    if (g_fd < 0) {
        if (!g_scan_due && (int32_t)(now - g_scan) < 0) return;
        g_scan_due = false;
        g_scan = now + MOTION_SCAN_MS;
        scan(now);
        if (g_fd < 0) return;
    }
    if ((int32_t)(now - g_health) >= 0) {
        struct stat path, fd;
        g_health = now + MOTION_HEALTH_MS;
        if (stat(g_path, &path) < 0 || fstat(g_fd, &fd) < 0 || !same_node(&path, &fd)) {
            drop();
            return;
        }
    }
    for (unsigned i = 0; i < MOTION_EVENT_BUDGET; i++) {
        struct input_event ev;
        ssize_t n = read(g_fd, &ev, sizeof(ev));
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) break;
        if (n != (ssize_t)sizeof(ev)) {
            drop();
            break;
        }
        if (ev.type == EV_SYN) {
            if (ev.code == SYN_DROPPED) {
                motion_sensor_dropped(&g_sensor);
                log_probe("motion: SYN_DROPPED; fusion reset");
            } else if (ev.code == SYN_REPORT) {
                bool was_dropped = g_sensor.dropped;
                if (motion_sensor_report(&g_sensor, now) && !g_seen_frame) {
                    g_seen_frame = true;
                    log_msg("motion: first complete sensor frame received");
                }
                if (was_dropped && !seed()) {
                    drop();
                    break;
                }
            }
        } else if (ev.type == EV_MSC && ev.code == MSC_TIMESTAMP) {
            motion_sensor_timestamp(&g_sensor, (uint32_t)ev.value);
        } else if (ev.type == EV_ABS) {
            for (unsigned axis = 0; axis < MOTION_AXES; axis++)
                if (ev.code == g_axes[axis]) motion_sensor_axis(&g_sensor, axis, ev.value);
        }
    }
}

#else
#ifdef HOTARU_HAVE_NDL
#error "TV build must include the real evdev motion reader"
#endif
void motion_device_select(int pad_fd, const char *directory) {
    (void)pad_fd;
    (void)directory;
}
void motion_device_close(void) {}
void motion_device_tick(uint32_t now) { (void)now; }
void motion_device_take(uint32_t now, motion_batch_t *out) {
    (void)now;
    *out = (motion_batch_t){ 0 };
}
bool motion_device_ready(void) { return false; }
void motion_device_flush(void) {}
#endif
