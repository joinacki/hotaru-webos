"""Exercise the pinned release archive's event loop (not the host system libevent)."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
COMP = next(c for c in json.loads((ROOT / "native-dependencies.lock.json").read_text())["components"]
            if c["name"] == "libevent")

TEST = r'''
#include <event2/event.h>
#include <event2/util.h>
#include <arpa/inet.h>
#include <sys/socket.h>
#include <unistd.h>
#include <stdio.h>
#include <string.h>

static int read_ok, timeout_seen;
static void on_read(evutil_socket_t fd, short flags, void *arg)
{
    char buf[16];
    (void)arg;
    read_ok = (flags & EV_READ) && recv(fd, buf, sizeof(buf), 0) == 4 &&
              memcmp(buf, "test", 4) == 0;
}
static void on_timer(evutil_socket_t fd, short flags, void *arg)
{
    (void)fd; (void)arg;
    timeout_seen = !!(flags & EV_TIMEOUT);
}
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); return 1; } } while (0)

int main(int argc, char **argv)
{
    struct sockaddr_in addr = {0};
    socklen_t len = sizeof(addr);
    struct timeval tv = {0, 10000};
    CHECK(argc == 2 && strcmp(event_get_version(), argv[1]) == 0);
    CHECK(strcmp(event_get_version(), LIBEVENT_VERSION) == 0);
    CHECK(event_get_version_number() == LIBEVENT_VERSION_NUMBER);
    int rx = socket(AF_INET, SOCK_DGRAM, 0), tx = socket(AF_INET, SOCK_DGRAM, 0);
    CHECK(rx >= 0 && tx >= 0);
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    CHECK(bind(rx, (struct sockaddr *)&addr, sizeof(addr)) == 0);
    CHECK(getsockname(rx, (struct sockaddr *)&addr, &len) == 0);
    CHECK(evutil_make_socket_nonblocking(rx) == 0);
    struct event_base *base = event_base_new();
    CHECK(base);
    struct event *reader = event_new(base, rx, EV_READ, on_read, NULL);
    struct event *timer = evtimer_new(base, on_timer, NULL);
    CHECK(reader && timer);
    CHECK(event_add(reader, &tv) == 0);
    CHECK(evtimer_add(timer, &tv) == 0);
    CHECK(sendto(tx, "test", 4, 0, (struct sockaddr *)&addr, sizeof(addr)) == 4);
    CHECK(event_base_dispatch(base) >= 0);
    CHECK(read_ok && timeout_seen);
    event_free(reader);
    event_free(timer);
    event_base_free(base);
    close(rx);
    close(tx);
    puts("LIBEVENT_STATIC_LOOP=PASS");
    return 0;
}
'''

def run(*args):
    subprocess.run(args, check=True, timeout=180)


with tempfile.TemporaryDirectory(prefix="hotaru-libevent-") as tmp:
    root = Path(tmp)
    archive = root / COMP["download"]
    run("curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
        "--proto", "=https", "--proto-redir", "=https", "--output", str(archive), COMP["url"])
    if hashlib.sha256(archive.read_bytes()).hexdigest() != COMP["sha256"]:
        raise RuntimeError("libevent archive checksum mismatch")
    run("tar", "-xzf", str(archive), "-C", str(root))
    src = root / ("libevent-" + COMP["version"] + "-stable")
    build = root / "build"
    run("cmake", "-S", str(src), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
        "-DEVENT__LIBRARY_TYPE=STATIC", "-DEVENT__DISABLE_OPENSSL=ON",
        "-DEVENT__DISABLE_MBEDTLS=ON", "-DEVENT__DISABLE_TESTS=ON",
        "-DEVENT__DISABLE_REGRESS=ON", "-DEVENT__DISABLE_SAMPLES=ON",
        "-DEVENT__DISABLE_BENCHMARK=ON", "-DCMAKE_POLICY_VERSION_MINIMUM=3.5")
    run("cmake", "--build", str(build), "--parallel", "2")
    test = root / "regression.c"
    test.write_text(TEST)
    binary = root / "regression"
    run("cc", "-O2", "-Wall", "-Wextra", "-Werror",
        "-I" + str(src / "include"), "-I" + str(build / "include"), str(test),
        str(build / "lib/libevent.a"), "-pthread", "-o", str(binary))
    run(str(binary), COMP["version"] + "-stable")
