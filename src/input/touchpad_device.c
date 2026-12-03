#include "touchpad_device.h"

#include <linux/input.h>

#if defined(EVIOCGUNIQ) && defined(EVIOCGMTSLOTS)
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../log.h"
#include "trigger_report.h"

#define BIT(bits, n) (((bits)[(n) / 8] >> ((n) % 8)) & 1u)
#define TOUCH_SCAN_MS 1500u
#define TOUCH_HEALTH_MS 2000u
#define TOUCH_EVENT_BUDGET 256u

static int g_fd = -1;
static char g_address[19], g_directory[300], g_path[600];
static struct stat g_primary;
static touchpad_state_t g_state;
static uint32_t g_scan, g_health;
static bool g_scan_due, g_grab_warned, g_seen_touch, g_seen_click;

static bool identity(int fd, struct input_id *id, char address[19]) {
    memset(address, 0, 19);
    return ioctl(fd, EVIOCGID, id) >= 0 && ioctl(fd, EVIOCGUNIQ(18), address) > 0 &&
           trigger_address_valid(address);
}

static bool same_node(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino && a->st_rdev == b->st_rdev;
}

static void drop(void) {
    if (g_fd >= 0) {
        ioctl(g_fd, EVIOCGRAB, 0);
        close(g_fd);
        g_fd = -1;
        log_msg("touchpad: sibling detached; contacts and click cleared");
    }
    touchpad_clear(&g_state);
}

void touchpad_device_close(void) {
    drop();
    g_address[0] = g_directory[0] = '\0';
}

void touchpad_device_select(int pad_fd, const char *directory) {
    touchpad_device_close();
    struct input_id id = { 0 };
    char address[19];
    if (!directory || strlen(directory) >= sizeof(g_directory) || fstat(pad_fd, &g_primary) < 0 ||
        !identity(pad_fd, &id, address) || !touchpad_identity_match(id.bustype, id.vendor, id.product, address, address))
        return;
    memcpy(g_address, address, sizeof(g_address));
    snprintf(g_directory, sizeof(g_directory), "%s", directory);
    g_scan_due = true;
    g_grab_warned = false;
}

/* Snapshot positions and current kernel slot only. Already-held touches are intentionally not
 * forwarded after attach or SYN_DROPPED until a fresh tracking ID arrives. */
static void seed(void) {
    struct input_absinfo slot;
    if (ioctl(g_fd, EVIOCGABS(ABS_MT_SLOT), &slot) == 0) touchpad_event(&g_state, TOUCH_SLOT, slot.value);
    int32_t x[1 + TOUCH_CONTACTS] = { ABS_MT_POSITION_X };
    int32_t y[1 + TOUCH_CONTACTS] = { ABS_MT_POSITION_Y };
    if (ioctl(g_fd, EVIOCGMTSLOTS(sizeof(x)), x) == 0 && ioctl(g_fd, EVIOCGMTSLOTS(sizeof(y)), y) == 0)
        for (int i = 0; i < TOUCH_CONTACTS; i++) touchpad_seed(&g_state, i, x[i + 1], y[i + 1]);
}

static bool candidate(int fd, struct input_absinfo *x, struct input_absinfo *y) {
    struct input_id id = { 0 };
    struct stat st;
    char address[19];
    unsigned char abs[(ABS_CNT + 7) / 8] = { 0 }, keys[(KEY_CNT + 7) / 8] = { 0 };
    struct input_absinfo slot;
    return fstat(fd, &st) == 0 && !same_node(&st, &g_primary) && identity(fd, &id, address) &&
           touchpad_identity_match(id.bustype, id.vendor, id.product, g_address, address) &&
           ioctl(fd, EVIOCGBIT(EV_ABS, sizeof(abs)), abs) >= 0 && BIT(abs, ABS_MT_SLOT) &&
           BIT(abs, ABS_MT_TRACKING_ID) && BIT(abs, ABS_MT_POSITION_X) && BIT(abs, ABS_MT_POSITION_Y) &&
           ioctl(fd, EVIOCGBIT(EV_KEY, sizeof(keys)), keys) >= 0 && BIT(keys, BTN_LEFT) &&
           ioctl(fd, EVIOCGABS(ABS_MT_SLOT), &slot) == 0 && slot.minimum == 0 && slot.maximum == 1 &&
           ioctl(fd, EVIOCGABS(ABS_MT_POSITION_X), x) == 0 && x->maximum > x->minimum &&
           ioctl(fd, EVIOCGABS(ABS_MT_POSITION_Y), y) == 0 && y->maximum > y->minimum;
}

static void scan(uint32_t now) {
    DIR *dir = opendir(g_directory);
    if (!dir) return;
    int selected = -1;
    struct input_absinfo x, y, selected_x = { 0 }, selected_y = { 0 };
    for (struct dirent *e; (e = readdir(dir));) {
        if (strncmp(e->d_name, "event", 5) != 0 || !e->d_name[5] ||
            e->d_name[5 + strspn(e->d_name + 5, "0123456789")]) continue;
        char path[600];
        int n = snprintf(path, sizeof(path), "%s/%s", g_directory, e->d_name);
        if (n < 0 || (size_t)n >= sizeof(path)) continue;
        int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
        if (fd < 0) continue;
        if (!candidate(fd, &x, &y)) {
            close(fd);
            continue;
        }
        if (selected >= 0) {
            close(fd);
            close(selected);
            selected = -1;
            log_msg("touchpad: ambiguous matching siblings; none selected");
            break;
        }
        selected = fd;
        selected_x = x;
        selected_y = y;
        snprintf(g_path, sizeof(g_path), "%s", path);
    }
    closedir(dir);
    if (selected < 0) return;
    if (ioctl(selected, EVIOCGRAB, 1) < 0) {
        if (!g_grab_warned) log_msg("touchpad: sibling grab refused");
        g_grab_warned = true;
        close(selected);
        return;
    }
    g_fd = selected;
    if (!touchpad_configure(&g_state, selected_x.minimum, selected_x.maximum, selected_y.minimum,
                            selected_y.maximum)) {
        drop();
        return;
    }
    seed();
    g_seen_touch = g_seen_click = false;
    g_health = now + TOUCH_HEALTH_MS;
    log_msg("touchpad: matched Bluetooth DualSense sibling; 2 slots, X %d..%d Y %d..%d", selected_x.minimum,
            selected_x.maximum, selected_y.minimum, selected_y.maximum);
}

bool touchpad_device_ready(void) { return g_fd >= 0; }
const touchpad_state_t *touchpad_device_state(void) { return &g_state; }

void touchpad_device_tick(uint32_t now) {
    if (!g_address[0]) return;
    if (g_fd < 0) {
        if (!g_scan_due && (int32_t)(now - g_scan) < 0) return;
        g_scan_due = false;
        g_scan = now + TOUCH_SCAN_MS;
        scan(now);
        if (g_fd < 0) return;
    }
    if ((int32_t)(now - g_health) >= 0) {
        struct stat path, fd;
        g_health = now + TOUCH_HEALTH_MS;
        if (stat(g_path, &path) < 0 || fstat(g_fd, &fd) < 0 || !same_node(&path, &fd)) {
            drop();
            return;
        }
    }
    for (unsigned i = 0; i < TOUCH_EVENT_BUDGET; i++) {
        struct input_event ev;
        ssize_t n = read(g_fd, &ev, sizeof(ev));
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) break;
        if (n != (ssize_t)sizeof(ev)) {
            drop();
            break;
        }
        if (ev.type == EV_SYN) {
            if (ev.code == SYN_DROPPED) {
                touchpad_event(&g_state, TOUCH_DROPPED, 0);
                log_probe("touchpad: SYN_DROPPED; contacts released");
            } else if (ev.code == SYN_REPORT && touchpad_event(&g_state, TOUCH_REPORT, 0)) {
                seed();
            }
        } else if (ev.type == EV_KEY && ev.code == BTN_LEFT) {
            touchpad_event(&g_state, TOUCH_CLICK, ev.value);
        } else if (ev.type == EV_ABS) {
            switch (ev.code) {
                case ABS_MT_SLOT: touchpad_event(&g_state, TOUCH_SLOT, ev.value); break;
                case ABS_MT_TRACKING_ID: touchpad_event(&g_state, TOUCH_TRACKING, ev.value); break;
                case ABS_MT_POSITION_X: touchpad_event(&g_state, TOUCH_X, ev.value); break;
                case ABS_MT_POSITION_Y: touchpad_event(&g_state, TOUCH_Y, ev.value); break;
                default: break;
            }
        }
    }
    if (g_fd >= 0 && !g_seen_touch && (g_state.contacts[0].active || g_state.contacts[1].active)) {
        g_seen_touch = true;
        log_msg("touchpad: first contact frame received");
    }
    if (g_fd >= 0 && !g_seen_click && g_state.click) {
        g_seen_click = true;
        log_msg("touchpad: physical click received");
    }
}

#else
static const touchpad_state_t g_state;
void touchpad_device_select(int pad_fd, const char *directory) {
    (void)pad_fd;
    (void)directory;
}
void touchpad_device_close(void) {}
void touchpad_device_tick(uint32_t now) { (void)now; }
bool touchpad_device_ready(void) { return false; }
const touchpad_state_t *touchpad_device_state(void) { return &g_state; }
#endif
