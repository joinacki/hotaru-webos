"""Run the actual trigger report, lifecycle and LS2 client against deterministic fake LS2/GLib.
No Bluetooth, real service, root, or TV is used. The C driver validates JSON, transport and reset behavior."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[2]

SDL_SHIM = r'''#ifndef TEST_SDL_H
#define TEST_SDL_H
#include <stdint.h>
typedef uint32_t Uint32;
typedef int32_t Sint32;
typedef struct { int value; } SDL_atomic_t;
int SDL_AtomicGet(SDL_atomic_t *a);
int SDL_AtomicAdd(SDL_atomic_t *a, int value);
Uint32 SDL_GetTicks(void);
void SDL_Delay(Uint32 ms);
void *SDL_LoadObject(const char *name);
void *SDL_LoadFunction(void *handle, const char *name);
void SDL_UnloadObject(void *handle);
#endif
'''

DRIVER = r'''
#include "SDL.h"
#include "input/dualsense.h"
#include "platform/ls2.h"
#include "log.h"
#include <assert.h>
#include <json-c/json.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

static Uint32 now;
static unsigned sends, resets, cancels, opens, anonymous_opens;
static unsigned long token, delivered_token;
static bool pending, deny, no_reply, wrong_token, missing_library, named_refused;
static char sent_address[18];
static uint8_t last_report[78];
static bool (*callback)(void *, void *, void *);
static void *callback_ctx;
static int handle, context, message;

int SDL_AtomicGet(SDL_atomic_t *a) { return a->value; }
int SDL_AtomicAdd(SDL_atomic_t *a, int value) { int old = a->value; a->value += value; return old; }
Uint32 SDL_GetTicks(void) { return now; }
void SDL_Delay(Uint32 ms) { now += ms; }
void log_msg(const char *fmt, ...) { (void)fmt; }
void log_event(log_level_t level, const char *tag, const char *fmt, ...) {
    (void)level; (void)tag; (void)fmt;
}
void log_probe(const char *fmt, ...) { (void)fmt; }

static bool error_init(void *e) { (void)e; return true; }
static void error_free(void *e) { (void)e; }
static bool reg(const char *name, void **h, void *e) {
    (void)e;
    opens++;
    if (name) {
        assert(!strcmp(name, "com.joinacki.hotaru.enhanced"));
        if (named_refused) return false;
    } else anonymous_opens++;
    *h = &handle;
    return true;
}
static bool unreg(void *h, void *e) {
    assert(h == &handle); (void)e; pending = false; return true;
}
static bool attach(void *h, void *c, void *e) {
    (void)e; assert(h == &handle && c == &context); return true;
}
static void *context_new(void) { return &context; }
static void context_unref(void *c) { assert(c == &context); }
static const char *payload(void *m) {
    assert(m == &message);
    return deny ? "{\"returnValue\":false}" : "{\"returnValue\":true}";
}
static unsigned long response_token(void *m) { assert(m == &message); return delivered_token; }
static bool call(void *h, const char *uri, const char *body, bool (*cb)(void *, void *, void *),
                 void *ctx, unsigned long *out_token, void *e) {
    (void)e;
    assert(h == &handle && !pending);
    assert(!strcmp(uri, "luna://com.webos.service.bluetooth2/hid/internal/sendData"));
    struct json_object *obj = json_tokener_parse(body), *address = NULL, *array = NULL, *other = NULL;
    assert(obj && json_object_object_length(obj) == 2);
    assert(json_object_object_get_ex(obj, "address", &address));
    assert(json_object_object_get_ex(obj, "reportData", &array));
    assert(!json_object_object_get_ex(obj, "reportId", &other));
    assert(json_object_array_length(array) == 78);
    const char *addr = json_object_get_string(address);
    assert(trigger_address_valid(addr));
    memcpy(sent_address, addr, sizeof(sent_address));
    for (unsigned i = 0; i < 78; i++) {
        struct json_object *v = json_object_array_get_idx(array, i);
        assert(json_object_is_type(v, json_type_int));
        int n = json_object_get_int(v);
        assert(n >= 0 && n <= 255);
        last_report[i] = (uint8_t)n;
    }
    json_object_put(obj);
    assert(last_report[0] == 0x31 && last_report[2] == 0x10 && last_report[3] == 0x0c);
    assert(last_report[4] == 0 && last_report[5] == 0 && last_report[6] == 0);
    if (!last_report[13] && !last_report[24]) resets++;
    sends++;
    callback = cb;
    callback_ctx = ctx;
    *out_token = ++token;
    pending = true;
    return true;
}
static bool cancel(void *h, unsigned long t, void *e) {
    (void)e; assert(h == &handle && t == token);
    cancels++; pending = false; return true;
}
static int iterate(void *c, int block) {
    assert(c == &context && !block);
    if (!pending || no_reply) return 0;
    delivered_token = wrong_token ? token - 1 : token;
    pending = false;
    assert(callback(&handle, &message, callback_ctx));
    return 1;
}
void *SDL_LoadObject(const char *name) {
    if (missing_library) return NULL;
    assert(!strcmp(name, "libluna-service2.so.3") || !strcmp(name, "libglib-2.0.so.0"));
    return &handle;
}
void SDL_UnloadObject(void *h) { assert(h == &handle); }
/* POSIX dynamic symbol convention: tests inject the fake ABI, not real LS2. */
#define SYMBOL(n, f) if (!strcmp(name, n)) return (void *)(f)
void *SDL_LoadFunction(void *h, const char *name) {
    assert(h == &handle);
    SYMBOL("LSErrorInit", error_init);
    SYMBOL("LSErrorFree", error_free);
    SYMBOL("LSRegister", reg);
    SYMBOL("LSUnregister", unreg);
    SYMBOL("LSGmainContextAttach", attach);
    SYMBOL("LSCallOneReply", call);
    SYMBOL("LSCallCancel", cancel);
    SYMBOL("LSMessageGetPayload", payload);
    SYMBOL("LSMessageGetResponseToken", response_token);
    SYMBOL("g_main_context_new", context_new);
    SYMBOL("g_main_context_iteration", iterate);
    SYMBOL("g_main_context_unref", context_unref);
    assert(false);
    return NULL;
}

static void ticks(unsigned count) {
    for (unsigned i = 0; i < count; i++) {
        now += 20;
        dualsense_tick();
    }
}

static void assert_reset(void) {
    for (unsigned i = 13; i < 35; i++) assert(last_report[i] == 0);
}

int main(void) {
    uint8_t report[78];
    trigger_effects_t fx = { .left = { 0x21, 1, 2 }, .right = { 0x26, 3, 4 } };
    trigger_report(report, 0x0f, &fx);
    assert(report[0] == 0x31 && report[1] == 0xf0 && report[2] == 0x10 && report[3] == 0x0c);
    assert(!memcmp(report + 13, fx.right, 11) && !memcmp(report + 24, fx.left, 11));
    for (unsigned i = 0; i < sizeof(report); i++) printf("%02x", report[i]);
    puts("");
    trigger_report(report, 0x10, NULL);
    assert(report[1] == 0 && report[3] == 0x0c);
    for (unsigned i = 13; i < 35; i++) assert(!report[i]);
    for (unsigned i = 0; i < sizeof(report); i++) printf("%02x", report[i]);
    puts("");
    uint8_t invalid[11] = { 0xff, 1, 2 };
    trigger_effect_normalize(invalid);
    for (unsigned i = 0; i < sizeof(invalid); i++) assert(!invalid[i]);
    assert(!trigger_address_valid(NULL) && !trigger_address_valid("00:00:00:00:00:00"));
    assert(!trigger_address_valid("ff:ff:ff:ff:ff:ff") && !trigger_address_valid("aa:bb:cc:dd:ee:gg"));
    assert(!trigger_address_valid("aa:bb:cc:dd:ee:f"));
    assert(trigger_address_valid("AA:BB:CC:DD:EE:FF"));
    puts("TRIGGER_REPORT_LAYOUT=PASS");

    named_refused = true;
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    unsigned old_epoch = dualsense_epoch();
    dualsense_effects(&fx, old_epoch);
    assert(!dualsense_ready());
    ticks(3);
    assert(dualsense_ready() && sends == 1 && resets == 1 && opens == 2 && anonymous_opens == 1);
    assert_reset();
    assert(dualsense_epoch() != old_epoch);
    dualsense_effects(&fx, old_epoch);
    ticks(1);
    assert(sends == 1);
    unsigned epoch = dualsense_epoch();
    dualsense_effects(&fx, epoch);
    ticks(1);
    assert(sends == 2 && last_report[13] == 0x26 && last_report[24] == 0x21);
    /* Coalesce changes while one command is outstanding, keep the newest. */
    fx.left[1] = 8; dualsense_effects(&fx, epoch);
    fx.left[1] = 9; dualsense_effects(&fx, epoch);
    ticks(2);
    assert(sends == 3 && last_report[25] == 9);
    dualsense_effects(&fx, epoch);
    ticks(2);
    assert(sends == 3);
    dualsense_end_session();
    assert(dualsense_ready() && resets == 2);
    assert_reset();
    dualsense_effects(&fx, epoch);
    ticks(2);
    assert(sends == 4);
    puts("TRIGGER_LATEST_STATE_AND_SESSION_RESET=PASS");

    epoch = dualsense_epoch();
    dualsense_effects(&fx, epoch);
    ticks(1);
    dualsense_detach();
    dualsense_attach("11:22:33:44:55:66");
    ticks(6);
    assert(dualsense_ready() && !strcmp(sent_address, "11:22:33:44:55:66"));
    assert_reset();
    unsigned after_reconnect = sends;
    dualsense_effects(&fx, epoch);
    ticks(2);
    assert(sends == after_reconnect);
    puts("TRIGGER_RECONNECT_EPOCH=PASS");

    epoch = dualsense_epoch();
    no_reply = true;
    dualsense_effects(&fx, epoch);
    ticks(1);
    unsigned before_timeout = sends;
    ticks(14);
    assert(cancels >= 1 && !dualsense_ready() && sends == before_timeout + 1);
    assert_reset();
    no_reply = false;
    ticks(2);
    assert(!dualsense_ready());
    dualsense_detach();
    ticks(3);
    puts("TRIGGER_TIMEOUT_FAIL_CLOSED=PASS");

    deny = true;
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(4);
    assert(!dualsense_ready());
    deny = false;
    dualsense_detach();
    ticks(2);
    missing_library = true;
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(4);
    assert(!dualsense_ready());
    dualsense_shutdown();
    missing_library = false;
    puts("TRIGGER_TRANSPORT_UNAVAILABLE=PASS");

    /* A stale reply token must not grant readiness. */
    wrong_token = true;
    assert(ls2_open());
    trigger_report(report, 0, NULL);
    assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(ls2_poll() == LS2_PENDING);
    now += 251;
    assert(ls2_poll() == LS2_FAILED);
    ls2_close();
    wrong_token = false;
    puts("TRIGGER_STALE_REPLY=PASS");
    puts("TRIGGER_MOCK_TRANSPORT=PASS");
    return 0;
}
'''

def main():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        (base / "SDL.h").write_text(SDL_SHIM)
        driver = base / "driver.c"
        driver.write_text(DRIVER)
        exe = base / "test-triggers"
        flags = shlex.split(subprocess.check_output(["pkg-config", "--cflags", "--libs", "json-c"], text=True))
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-fno-sanitize-recover=all",
                        "-DHOTARU_HAVE_NDL=1", "-DHOTARU_HAVE_LIBCHIAKI=1",
                        "-I", str(base), "-I", str(ROOT / "src"), str(driver),
                        str(ROOT / "src/input/trigger_report.c"), str(ROOT / "src/input/dualsense.c"),
                        str(ROOT / "src/platform/ls2.c"), "-o", str(exe), *flags], check=True)
        result = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
        lines = result.stdout.splitlines()
        for line in lines[:2]:
            report = bytes.fromhex(line)
            assert len(report) == 78
            assert int.from_bytes(report[-4:], "little") == zlib.crc32(b"\xa2" + report[:-4])
        print("TRIGGER_CRC_GOLDEN_INDEPENDENT=PASS")
        print("\n".join(lines[2:]))


if __name__ == "__main__":
    main()
