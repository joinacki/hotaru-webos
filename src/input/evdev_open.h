/* Restrict evdev opens to stable character nodes. FIFO support is test-only. */
#ifndef HOTARU_EVDEV_OPEN_H
#define HOTARU_EVDEV_OPEN_H

#include <stdbool.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#if defined(HOTARU_TEST_EVDEV_FIFO) && defined(HOTARU_HAVE_NDL)
#error "Test-only FIFO devices must never be enabled in the TV build"
#endif

static inline bool evdev_event_name(const char *name) {
    return name && !strncmp(name, "event", 5) && name[5] && !name[5 + strspn(name + 5, "0123456789")];
}

static inline bool evdev_node_type(const struct stat *st) {
#ifdef HOTARU_TEST_EVDEV_FIFO
    if (S_ISFIFO(st->st_mode)) return true;
#endif
    return S_ISCHR(st->st_mode);
}

static inline bool evdev_same_node(const struct stat *a, const struct stat *b) {
    return evdev_node_type(a) && evdev_node_type(b) && a->st_dev == b->st_dev && a->st_ino == b->st_ino &&
           a->st_rdev == b->st_rdev && (a->st_mode & S_IFMT) == (b->st_mode & S_IFMT);
}

static inline bool evdev_path_matches(const char *path, int fd) {
    struct stat a, b;
    return lstat(path, &a) == 0 && fstat(fd, &b) == 0 && evdev_same_node(&a, &b);
}

static inline int evdev_open_node(const char *path, int access_mode) {
    const char *name = strrchr(path, '/');
    if (!evdev_event_name(name ? name + 1 : path) || (access_mode != O_RDONLY && access_mode != O_RDWR)) return -1;
    struct stat before, after;
    if (lstat(path, &before) != 0 || !evdev_node_type(&before)) return -1;
    if (access_mode == O_RDWR && !S_ISCHR(before.st_mode)) return -1;
    int fd = open(path, access_mode | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    if (fstat(fd, &after) != 0 || !evdev_same_node(&before, &after) || !evdev_path_matches(path, fd)) {
        close(fd);
        return -1;
    }
    return fd;
}

static inline int evdev_reopen_writable(const char *path, int original) {
    struct stat before, after;
    if (fstat(original, &before) != 0 || !S_ISCHR(before.st_mode) || !evdev_path_matches(path, original)) return -1;
    int fd = evdev_open_node(path, O_RDWR);
    if (fd < 0) return -1;
    if (fstat(fd, &after) != 0 || !evdev_same_node(&before, &after)) {
        close(fd);
        return -1;
    }
    return fd;
}

#endif
