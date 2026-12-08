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
typedef int SDL_SpinLock;
int SDL_AtomicTryLock(SDL_SpinLock *lock);
void SDL_AtomicLock(SDL_SpinLock *lock);
void SDL_AtomicUnlock(SDL_SpinLock *lock);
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
#include "input/haptics.h"
#include "platform/ls2.h"
#include "log.h"
#include <assert.h>
#include <json-c/json.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>

static Uint32 now;
static unsigned sends, resets, cancels, opens, anonymous_opens, coil_sends, silent_coils;
static bool deny_coils, deny_led;
static unsigned led_sends, led_clears;
static unsigned long token, delivered_token;
static bool deny, no_reply, wrong_token, missing_library, named_refused;
static bool newest_first, delivered_deny, cancel_refused;
static const char *reply_override;
static Uint32 reply_delay;
static unsigned peak_pending;
static char sent_address[18];
static uint8_t last_report[142];
typedef struct {
    bool active;
    unsigned long token;
    Uint32 due;
    uint8_t kind, mode;
    bool (*callback)(void *, void *, void *);
    void *ctx;
} fake_call_t;
static fake_call_t calls[LS2_PCM_WINDOW];
static unsigned pending_count(void) {
    unsigned n = 0;
    for (unsigned i = 0; i < LS2_PCM_WINDOW; i++) if (calls[i].active) n++;
    return n;
}
static int handle, context, message;

int SDL_AtomicTryLock(SDL_SpinLock *lock) { if (*lock) return 0; *lock = 1; return 1; }
void SDL_AtomicLock(SDL_SpinLock *lock) { assert(SDL_AtomicTryLock(lock)); }
void SDL_AtomicUnlock(SDL_SpinLock *lock) { assert(*lock); *lock = 0; }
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
    assert(h == &handle); (void)e; memset(calls, 0, sizeof(calls)); return true;
}
static bool attach(void *h, void *c, void *e) {
    (void)e; assert(h == &handle && c == &context); return true;
}
static void *context_new(void) { return &context; }
static void context_unref(void *c) { assert(c == &context); }
static const char *payload(void *m) {
    assert(m == &message);
    if (reply_override) return reply_override;
    return delivered_deny ? "{\"returnValue\":false}" : "{\"returnValue\":true}";
}
static unsigned long response_token(void *m) { assert(m == &message); return delivered_token; }
static bool call(void *h, const char *uri, const char *body, bool (*cb)(void *, void *, void *),
                 void *ctx, unsigned long *out_token, void *e) {
    (void)e;
    assert(h == &handle && pending_count() < LS2_PCM_WINDOW);
    assert(!strcmp(uri, "luna://com.webos.service.bluetooth2/hid/internal/sendData"));
    struct json_object *obj = json_tokener_parse(body), *address = NULL, *array = NULL, *other = NULL;
    assert(obj && json_object_object_length(obj) == 2);
    assert(json_object_object_get_ex(obj, "address", &address));
    assert(json_object_object_get_ex(obj, "reportData", &array));
    assert(!json_object_object_get_ex(obj, "reportId", &other));
    size_t length = json_object_array_length(array);
    assert(length == 78 || length == 142);
    const char *addr = json_object_get_string(address);
    assert(trigger_address_valid(addr));
    memcpy(sent_address, addr, sizeof(sent_address));
    for (size_t i = 0; i < length; i++) {
        struct json_object *v = json_object_array_get_idx(array, i);
        assert(json_object_is_type(v, json_type_int));
        int n = json_object_get_int(v);
        assert(n >= 0 && n <= 255);
        last_report[i] = (uint8_t)n;
    }
    json_object_put(obj);
    if (length == 78 && !last_report[3]) {
        assert(last_report[0] == 0x31 && last_report[2] == 0x10);
        assert(last_report[4] == 0x04 || last_report[4] == 0x10 || last_report[4] == 0x14);
        for (unsigned i = 5; i < 46; i++) assert(!last_report[i]);
        for (unsigned i = 50; i < 74; i++) assert(!last_report[i]);
        led_sends++;
        if (!last_report[46] && !last_report[47] && !last_report[48] && !last_report[49]) led_clears++;
    } else if (length == 78) {
        assert(last_report[0] == 0x31 && last_report[2] == 0x10 && last_report[3] == 0x0c);
        assert(last_report[4] == 0 && last_report[5] == 0 && last_report[6] == 0);
        if (last_report[13] == 0x05 && last_report[24] == 0x05) resets++;
        sends++;
    } else {
        assert(last_report[0] == 0x32 && last_report[2] == 0x91 && last_report[3] == 7);
        assert(last_report[4] == 0xfe && last_report[9] == 0xff && last_report[11] == 0x92 && last_report[12] == 64);
        bool silent = true;
        for (unsigned i = 13; i < 77; i++) if (last_report[i]) silent = false;
        for (unsigned i = 77; i < 138; i++) assert(!last_report[i]);
        coil_sends++;
        if (silent) silent_coils++;
    }
    for (unsigned i = 0; i < LS2_PCM_WINDOW; i++) {
        if (calls[i].active) continue;
        *out_token = ++token;
        calls[i] = (fake_call_t){true, token, now + reply_delay, last_report[0], last_report[3], cb, ctx};
        if (pending_count() > peak_pending) peak_pending = pending_count();
        return true;
    }
    assert(false);
    return false;
}
static bool cancel(void *h, unsigned long t, void *e) {
    (void)e; assert(h == &handle);
    cancels++;
    if (cancel_refused) return false;
    for (unsigned i = 0; i < LS2_PCM_WINDOW; i++)
        if (calls[i].active && calls[i].token == t) calls[i].active = false;
    return true;
}
static int iterate(void *c, int block) {
    assert(c == &context && !block);
    if (no_reply) return 0;
    int selected = -1;
    for (unsigned i = 0; i < LS2_PCM_WINDOW; i++) {
        if (!calls[i].active || (Sint32)(now - calls[i].due) < 0) continue;
        if (selected < 0 || (newest_first ? calls[i].token > calls[selected].token
                                         : calls[i].token < calls[selected].token)) selected = (int)i;
    }
    if (selected < 0) return 0;
    fake_call_t completed = calls[selected];
    calls[selected].active = false;
    delivered_token = wrong_token ? completed.token - 1 : completed.token;
    delivered_deny = deny || (deny_coils && completed.kind == 0x32) ||
                     (deny_led && completed.kind == 0x31 && !completed.mode);
    assert(completed.callback(&handle, &message, completed.ctx));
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
    for (unsigned i = 13; i < 35; i++) assert(last_report[i] == (i == 13 || i == 24 ? 0x05 : 0));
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
    for (unsigned i = 13; i < 35; i++) assert(report[i] == (i == 13 || i == 24 ? 0x05 : 0));
    for (unsigned i = 0; i < sizeof(report); i++) printf("%02x", report[i]);
    puts("");
    uint8_t invalid[11] = { 0xff, 1, 2 };
    trigger_effect_normalize(invalid);
    assert(invalid[0] == 0x05);
    for (unsigned i = 1; i < sizeof(invalid); i++) assert(!invalid[i]);
    trigger_effects_t release = { .left = { 0x05, 0xff }, .right = { 0x26, 3, 4 } };
    trigger_report(report, 1, &release);
    assert(report[24] == 0x05 && report[25] == 0 && report[13] == 0x26);
    assert(!trigger_address_valid(NULL) && !trigger_address_valid("00:00:00:00:00:00"));
    assert(!trigger_address_valid("ff:ff:ff:ff:ff:ff") && !trigger_address_valid("aa:bb:cc:dd:ee:gg"));
    assert(!trigger_address_valid("aa:bb:cc:dd:ee:f"));
    assert(trigger_address_valid("AA:BB:CC:DD:EE:FF"));
    puts("TRIGGER_REPORT_LAYOUT=PASS");

    assert(dualsense_negotiate(true, false)); /* PS5 starts before pad */
    assert(!dualsense_negotiate(false, false)); /* PS4 unchanged */
    assert(!dualsense_negotiate(true, true)); /* attached legacy pad */
    assert(!dualsense_ready()); /* negotiation alone must not send anything */
    named_refused = true;
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    assert(dualsense_negotiate(true, true)); /* verified candidate, reset pending */
    assert(!dualsense_negotiate(false, true));
    unsigned old_epoch = dualsense_epoch();
    dualsense_effects(&fx, old_epoch);
    assert(!dualsense_ready());
    ticks(3);
    assert(dualsense_ready() && sends == 1 && resets == 1 && opens == 2 && anonymous_opens == 1);
    assert(dualsense_negotiate(true, true));
    puts("PS5_FEEDBACK_NEGOTIATION_HOTPLUG_POLICY=PASS");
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

    uint8_t pcm[120];
    for (unsigned i = 0; i < sizeof(pcm); i += 4) {
        pcm[i] = 0xff; pcm[i+1] = 0x7f; /* left +32767 -> +127 */
        pcm[i+2] = 0; pcm[i+3] = 0x80; /* right -32768 -> -128 */
    }
    haptic_queue_t q = {0};
    haptic_sample_t samples[32];
    assert(!haptic_push(&q, NULL, 120, now));
    assert(!haptic_push(&q, pcm, 119, now));
    assert(!haptic_push(&q, pcm, 484, now));
    assert(haptic_push(&q, pcm, 120, now));
    assert(haptic_take(&q, samples, now, false) == 0);
    assert(haptic_push(&q, pcm, 120, now));
    assert(haptic_take(&q, samples, now, false) == 32);
    for (unsigned i = 0; i < 32; i++) assert(samples[i].left == 127 && samples[i].right == -128);
    uint8_t coil[142];
    haptic_report(coil, 15, 255, samples);
    assert(coil[1] == 0xf0 && coil[10] == 255);
    assert(coil[13] == 127 && coil[14] == 128);
    printf("COIL_HEX=");
    for (unsigned i = 0; i < sizeof(coil); i++) printf("%02x", coil[i]);
    puts("");
    haptic_report(coil, 16, 0, NULL);
    assert(coil[1] == 0 && coil[10] == 0);
    for (unsigned i = 13; i < 138; i++) assert(coil[i] == 0);
    printf("COIL_HEX=");
    for (unsigned i = 0; i < sizeof(coil); i++) printf("%02x", coil[i]);
    puts("");
    for (unsigned i = 0; i < 10; i++) assert(haptic_push(&q, pcm, 120, now));
    assert(q.count == HAPTIC_CAPACITY && q.dropped > 0);
    assert(haptic_take(&q, samples, now, true) == 32 && q.count <= 64);
    assert(haptic_take(&q, samples, now + 65, true) == 0);
    haptic_clear(&q);
    assert(haptic_push(&q, pcm, 120, now));
    assert(haptic_push(&q, pcm, 120, now + 50));
    assert(haptic_take(&q, samples, now + 50, true) == 30);
    assert(q.dropped == 30 && q.last_take_age == 0);
    puts("HAPTICS_PER_FRAME_DEADLINE=PASS");
    puts("HAPTICS_PCM_STEREO_AND_BOUNDED_QUEUE=PASS");

    /* Real LS2 lane with delayed and reordered responses: two submissions
     * before any acknowledgement, no third, and no control overtaking PCM. */
    assert(ls2_open());
    haptic_report(coil, 1, 1, samples);
    reply_delay = 25;
    unsigned before_async = coil_sends;
    assert(ls2_send_pcm("aa:bb:cc:dd:ee:ff", coil));
    now += 10;
    assert(ls2_send_pcm("aa:bb:cc:dd:ee:ff", coil));
    assert(ls2_pcm_pending() == 2 && peak_pending == 2);
    assert(!ls2_pcm_available() && !ls2_send_pcm("aa:bb:cc:dd:ee:ff", coil));
    assert(!ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(coil_sends == before_async + 2);
    now += 25;
    newest_first = true;
    assert(ls2_poll() == LS2_IDLE && ls2_pcm_pending() == 0);
    ls2_pcm_stats_t stats = ls2_pcm_take_stats();
    assert(stats.acked == 2 && !stats.failed && stats.max_rtt_ms == 35);
    newest_first = false;
    no_reply = true;
    assert(ls2_send_pcm("aa:bb:cc:dd:ee:ff", coil));
    now += 60;
    assert(ls2_poll() == LS2_IDLE && ls2_pcm_pending() == 0);
    stats = ls2_pcm_take_stats();
    assert(stats.failed == 1 && !ls2_pcm_available());
    assert(!ls2_send_pcm("aa:bb:cc:dd:ee:ff", coil));
    no_reply = false;
    reply_delay = 0;
    assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(ls2_poll() == LS2_OK);
    ls2_close();
    /* Keep pre-existing lifecycle counter assertions independent. */
    coil_sends = silent_coils = 0;
    puts("HAPTICS_ASYNC_WINDOW_REORDER_TIMEOUT_BARRIER=PASS");

    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(3);
    assert(dualsense_ready());
    dualsense_haptics_frame(pcm, sizeof(pcm)); /* disabled gate */
    ticks(2);
    assert(coil_sends == 0);
    dualsense_haptics_enable(true);
    dualsense_haptics_frame(pcm, sizeof(pcm));
    dualsense_haptics_frame(pcm, sizeof(pcm));
    ticks(1);
    assert(coil_sends == 1 && last_report[0] == 0x32 && dualsense_haptics_active());
    assert(last_report[13] == 127 && last_report[14] == 128);
    unsigned triggers_before = sends;
    epoch = dualsense_epoch();
    dualsense_effects(&fx, epoch);
    ticks(1);
    assert(sends == triggers_before + 1 && last_report[0] == 0x31);
    assert(last_report[13] == 0x26 && last_report[24] == 0x21);
    ticks(6);
    assert(silent_coils >= 3 && !dualsense_haptics_active());
    unsigned stopped = coil_sends;
    ticks(5);
    assert(coil_sends == stopped);
    puts("HAPTICS_SHARED_TRANSPORT_AND_SILENCE=PASS");

    dualsense_haptics_frame(pcm, sizeof(pcm));
    dualsense_haptics_frame(pcm, sizeof(pcm));
    ticks(1);
    unsigned prior_silence = silent_coils;
    dualsense_end_session();
    assert(silent_coils == prior_silence + 1 && dualsense_ready());
    assert(!dualsense_haptics_active());
    stopped = coil_sends;
    dualsense_haptics_frame(pcm, sizeof(pcm));
    ticks(2);
    assert(coil_sends == stopped);
    dualsense_haptics_enable(true);
    dualsense_haptics_frame(pcm, sizeof(pcm));
    dualsense_haptics_frame(pcm, sizeof(pcm));
    ticks(1);
    deny_coils = true;
    ticks(3);
    assert(dualsense_ready() && !dualsense_haptics_active());
    stopped = coil_sends;
    dualsense_haptics_enable(true);
    dualsense_haptics_frame(pcm, sizeof(pcm));
    ticks(2);
    assert(coil_sends == stopped);
    epoch = dualsense_epoch();
    dualsense_effects(&fx, epoch);
    ticks(2);
    assert(last_report[0] == 0x31 && last_report[24] == 0x21);
    deny_coils = false;
    dualsense_shutdown();
    puts("HAPTICS_FAILURE_ISOLATION_AND_STOP=PASS");

    /* Exercise the actual scheduler, not just the raw LS2 API. Hold ACKs
     * for 25 ms, fill both slots and skip an interval without replay. */
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(3);
    assert(dualsense_ready());
    dualsense_haptics_enable(true);
    reply_delay = 25;
    uint8_t full_pcm[128];
    memcpy(full_pcm, pcm, sizeof(pcm));
    memcpy(full_pcm + sizeof(pcm), pcm, sizeof(full_pcm) - sizeof(pcm));
    unsigned scheduled = coil_sends;
    dualsense_haptics_frame(full_pcm, sizeof(full_pcm));
    dualsense_tick();
    assert(coil_sends == scheduled + 1 && ls2_pcm_pending() == 1);
    now += 10;
    dualsense_haptics_frame(full_pcm, sizeof(full_pcm));
    dualsense_tick();
    assert(coil_sends == scheduled + 2 && ls2_pcm_pending() == 2);
    now += 11;
    dualsense_haptics_frame(full_pcm, sizeof(full_pcm));
    dualsense_tick();
    assert(coil_sends == scheduled + 2 && ls2_pcm_pending() == 2);
    now += 4;
    dualsense_tick();
    assert(coil_sends == scheduled + 2 && ls2_pcm_pending() == 1);
    now += 7;
    dualsense_haptics_frame(full_pcm, sizeof(full_pcm));
    dualsense_tick();
    assert(coil_sends == scheduled + 3 && ls2_pcm_pending() == 2);
    unsigned old_reset = resets;
    dualsense_reset();
    assert(resets == old_reset && ls2_pcm_pending() == 2);
    dualsense_end_session();
    assert(!ls2_pcm_pending() && resets == old_reset + 1 && dualsense_ready());
    assert(!dualsense_haptics_active() && last_report[0] == 0x32);
    reply_delay = 0;
    dualsense_shutdown();
    puts("HAPTICS_ASYNC_SCHEDULER_DROP_AND_DRAIN=PASS");

    uint8_t light[78];
    indicator_state_t lights = { .mask = LED_RGB | LED_PLAYER, .rgb = { 12, 34, 56 }, .player = 2 };
    indicator_report(light, 15, &lights);
    assert(light[0] == 0x31 && light[1] == 0xf0 && light[2] == 0x10 && light[3] == 0 && light[4] == 0x14);
    assert(light[46] == 0x35 && light[47] == 12 && light[48] == 34 && light[49] == 56);
    for (unsigned i = 5; i < 46; i++) assert(!light[i]);
    for (unsigned i = 50; i < 74; i++) assert(!light[i]);
    printf("LED_HEX=");
    for (unsigned i = 0; i < sizeof(light); i++) printf("%02x", light[i]);
    puts("");
    static const uint8_t masks[] = { 0x24, 0x2a, 0x35, 0x3b, 0x3f };
    for (unsigned i = 0; i < 5; i++) {
        lights.player = i;
        lights.mask = LED_PLAYER;
        indicator_report(light, 16, &lights);
        assert(light[1] == 0 && light[4] == 0x10 && light[46] == masks[i]);
        assert(!light[47] && !light[48] && !light[49]);
    }
    lights.player = 0xff;
    indicator_report(light, 0, &lights);
    assert(light[46] == 0);
    printf("LED_HEX=");
    for (unsigned i = 0; i < sizeof(light); i++) printf("%02x", light[i]);
    puts("");
    puts("LED_LAYOUT_PLAYER_MASKS_AND_ISOLATION=PASS");

    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(3);
    assert(dualsense_indicators_ready());
    epoch = dualsense_epoch();
    lights = (indicator_state_t){ .mask = LED_RGB, .rgb = { 1, 2, 3 } };
    dualsense_indicators(&lights, epoch);
    ticks(2);
    assert(!led_sends);
    dualsense_indicators_enable(true);
    lights = (indicator_state_t){ .mask = LED_PLAYER, .player = 1 };
    dualsense_indicators(&lights, epoch);
    ticks(1);
    assert(led_sends == 1 && last_report[4] == 0x14 && last_report[46] == 0x2a);
    assert(last_report[47] == 1 && last_report[48] == 2 && last_report[49] == 3);
    dualsense_indicators(&lights, epoch);
    ticks(6);
    assert(led_sends == 1);
    lights.player = 9;
    dualsense_indicators(&lights, epoch);
    ticks(6);
    assert(led_sends == 1);
    lights.player = 3;
    dualsense_indicators(&lights, epoch - 1);
    ticks(6);
    assert(led_sends == 1);

    lights.mask = LED_RGB;
    lights.rgb[0] = 4;
    lights.rgb[1] = 5;
    lights.rgb[2] = 6;
    dualsense_indicators(&lights, epoch);
    triggers_before = sends;
    dualsense_effects(&fx, epoch);
    ticks(1);
    assert(sends == triggers_before + 1 && last_report[3] == 0x0c);
    ticks(1);
    assert(led_sends == 2 && last_report[4] == 0x04 && last_report[47] == 4);
    lights.rgb[0] = 7;
    dualsense_indicators(&lights, epoch);
    lights.rgb[0] = 8;
    dualsense_indicators(&lights, epoch);
    ticks(1);
    assert(led_sends == 2);
    ticks(5);
    assert(led_sends == 3 && last_report[47] == 8);
    puts("LED_COALESCING_RATE_EPOCH_AND_TRIGGER_PRIORITY=PASS");

    dualsense_indicators_enable(false);
    ticks(2);
    assert(led_clears == 1 && last_report[4] == 0x14);
    dualsense_indicators_enable(true);
    ticks(6);
    assert(led_sends == 5 && last_report[47] == 8 && last_report[46] == 0x2a);
    lights.rgb[0] = 9;
    dualsense_indicators(&lights, epoch);
    deny_led = true;
    ticks(7);
    assert(!dualsense_indicators_ready() && dualsense_ready());
    unsigned stopped_leds = led_sends;
    dualsense_indicators_enable(true);
    dualsense_indicators(&lights, epoch);
    ticks(8);
    assert(led_sends == stopped_leds);
    triggers_before = sends;
    fx.left[1] ^= 1;
    dualsense_effects(&fx, epoch);
    ticks(2);
    assert(sends == triggers_before + 1 && last_report[3] == 0x0c);
    deny_led = false;
    dualsense_end_session();
    assert(dualsense_indicators_ready());
    unsigned before_clear = led_clears;
    epoch = dualsense_epoch();
    dualsense_indicators_enable(true);
    dualsense_indicators(&lights, epoch);
    ticks(6);
    dualsense_end_session();
    assert(led_clears == before_clear + 1);
    dualsense_shutdown();
    puts("LED_DISABLE_FAILURE_ISOLATION_AND_TEARDOWN=PASS");

    /* Persistent effects: refresh current bytes at 2 Hz without making an
     * identical console event reset the clock, or catching up after a stall. */
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(3);
    assert(dualsense_ready());
    epoch = dualsense_epoch();
    dualsense_effects(&fx, epoch);
    ticks(1);
    unsigned refreshed = sends;
    ticks(24);
    assert(sends == refreshed);
    dualsense_effects(&fx, epoch);
    ticks(1);
    assert(sends == refreshed + 1 && last_report[24] == fx.left[0] && last_report[13] == fx.right[0]);
    now += 5000;
    dualsense_tick();
    assert(sends == refreshed + 2);
    dualsense_tick();
    assert(sends == refreshed + 2);

    /* A one-sided OFF supersedes the old effect, including on refresh. */
    trigger_effects_t one_off = fx;
    memset(one_off.left, 0, sizeof(one_off.left));
    dualsense_effects(&one_off, epoch);
    dualsense_tick();
    assert(sends == refreshed + 3 && last_report[24] == 0x05 && last_report[13] == fx.right[0]);
    ticks(25);
    assert(sends == refreshed + 4 && last_report[24] == 0x05 && last_report[13] == fx.right[0]);
    trigger_effects_t all_off = {0};
    dualsense_effects(&all_off, epoch);
    dualsense_tick();
    assert(sends == refreshed + 5);
    assert_reset();
    ticks(100);
    assert(sends == refreshed + 5);
    puts("TRIGGER_REFRESH_LATEST_STATE_AND_OFF=PASS");

    /* A due refresh drains PCM first. OFF arriving during the drain must
     * replace the pending refresh, not revive the preceding resistance. */
    dualsense_effects(&fx, epoch);
    ticks(1);
    refreshed = sends;
    ticks(24);
    dualsense_haptics_enable(true);
    reply_delay = 25;
    dualsense_haptics_frame(full_pcm, sizeof(full_pcm));
    dualsense_tick();
    assert(ls2_pcm_pending() == 1);
    now += 10;
    dualsense_haptics_frame(full_pcm, sizeof(full_pcm));
    dualsense_tick();
    assert(ls2_pcm_pending() == 2);
    now += 10;
    dualsense_tick();
    assert(sends == refreshed && ls2_pcm_pending() == 2);
    dualsense_effects(&all_off, epoch);
    now += 5;
    dualsense_tick();
    assert(sends == refreshed && ls2_pcm_pending() == 1);
    now += 10;
    dualsense_tick();
    assert(sends == refreshed + 1 && !ls2_pcm_pending());
    assert_reset();
    reply_delay = 0;
    dualsense_end_session();
    refreshed = sends;
    dualsense_effects(&fx, epoch);
    ticks(100);
    assert(sends == refreshed);
    dualsense_shutdown();
    puts("TRIGGER_REFRESH_PCM_DRAIN_AND_EPOCH=PASS");

    /* The 32-bit SDL clock wraps during a long-running TV session. */
    now = UINT32_MAX - 300;
    dualsense_attach("aa:bb:cc:dd:ee:ff");
    ticks(3);
    assert(dualsense_ready());
    epoch = dualsense_epoch();
    dualsense_effects(&fx, epoch);
    ticks(1);
    refreshed = sends;
    ticks(24);
    assert(sends == refreshed);
    ticks(1);
    assert(sends == refreshed + 1);
    dualsense_tick();
    /* A refused refresh preserves the existing fail-closed behavior. */
    no_reply = true;
    ticks(25);
    assert(sends == refreshed + 2);
    ticks(14);
    assert(!dualsense_ready() && sends == refreshed + 3);
    assert_reset();
    no_reply = false;
    ticks(100);
    assert(sends == refreshed + 3 && !dualsense_ready());
    dualsense_shutdown();
    puts("TRIGGER_REFRESH_TIMER_WRAP_AND_TIMEOUT=PASS");

    /* Real parser rejects malformed, non-boolean, overly deep and oversized
     * replies without logging their contents or granting readiness. */
    assert(ls2_open());
    trigger_report(report, 0, NULL);
    static const char *bad_replies[] = {
        "", "null", "true", "[]", "{}", "{\"returnValue\":1}",
        "{\"returnValue\":\"true\"}", "{\"returnValue\":true}garbage",
        "{\"returnValue\":true}{\"x\":1}", "{\"returnValue\":true,}",
        "{\"returnValue\":true,\"x\":\"\xff\"}",
        "{\"returnValue\":true,\"x\":[[[[[[[[[[[[[[[[[[0]]]]]]]]]]]]]]]]]]}"
    };
    for (unsigned i = 0; i < sizeof(bad_replies) / sizeof(*bad_replies); i++) {
        reply_override = bad_replies[i];
        assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
        assert(ls2_poll() == LS2_FAILED);
    }
    char oversized[4098];
    memset(oversized, ' ', sizeof(oversized));
    memcpy(oversized, "{\"returnValue\":true}", 20);
    oversized[sizeof(oversized) - 1] = 0;
    reply_override = oversized;
    assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(ls2_poll() == LS2_FAILED);
    reply_override = "{\"returnValue\":true,\"extra\":42} \n";
    assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(ls2_poll() == LS2_OK);
    reply_override = NULL;
    assert(!ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", NULL));
    assert(ls2_poll() == LS2_FAILED);
    assert(!ls2_send_pcm("aa:bb:cc:dd:ee:ff", NULL));
    puts("LS2_BOUNDED_STRICT_REPLY=PASS");

    /* Failed cancellation means the old call may still be in the service:
     * neither a reset nor another PCM request may reuse the blocked handle. */
    no_reply = cancel_refused = true;
    assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    now += 251;
    assert(ls2_poll() == LS2_FAILED);
    assert(!ls2_pcm_healthy() && !ls2_open());
    assert(!ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(!ls2_send_pcm("aa:bb:cc:dd:ee:ff", coil));
    no_reply = cancel_refused = false;
    assert(ls2_poll() == LS2_FAILED); /* late callback must not grant success */
    ls2_close();
    assert(ls2_open());
    assert(ls2_send_trigger_report("aa:bb:cc:dd:ee:ff", report));
    assert(ls2_poll() == LS2_OK);
    ls2_close();
    puts("LS2_CONTROL_CANCEL_FAILURE_FENCE=PASS");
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
                        str(ROOT / "src/platform/ls2.c"), str(ROOT / "src/input/haptics.c"), "-o", str(exe), *flags], check=True)
        result = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
        lines = result.stdout.splitlines()
        for line in lines[:2]:
            report = bytes.fromhex(line)
            assert len(report) == 78
            assert int.from_bytes(report[-4:], "little") == zlib.crc32(b"\xa2" + report[:-4])
        print("TRIGGER_CRC_GOLDEN_INDEPENDENT=PASS")
        coil_vectors = [bytes.fromhex(line.split("=", 1)[1]) for line in lines if line.startswith("COIL_HEX=")]
        assert len(coil_vectors) == 2
        for report in coil_vectors:
            assert len(report) == 142
            assert int.from_bytes(report[-4:], "little") == zlib.crc32(b"\xa2" + report[:-4])
        print("HAPTICS_CRC_INDEPENDENT=PASS")
        led_vectors = [bytes.fromhex(line.split("=", 1)[1]) for line in lines if line.startswith("LED_HEX=")]
        assert len(led_vectors) == 2
        for report in led_vectors:
            assert len(report) == 78
            assert int.from_bytes(report[-4:], "little") == zlib.crc32(b"\xa2" + report[:-4])
        print("LED_CRC_INDEPENDENT=PASS")
        print("\n".join(line for line in lines[2:] if not line.startswith(("COIL_HEX=", "LED_HEX="))))


if __name__ == "__main__":
    main()
