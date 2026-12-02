/* Native LS2 transport, using the public C ABI dynamically.
 * Reference: punktfunk/client-webos ls2.rs (MIT OR Apache-2.0),
 * and webosose/luna-service2 include/public/luna-service2/lunaservice.h.
 * No subprocess, privileged service, arbitrary URI, or arbitrary HID payload API. */
#include "ls2.h"

#if defined(HOTARU_HAVE_NDL) && defined(HOTARU_HAVE_LIBCHIAKI)
#include <SDL.h>
#include <json-c/json.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

#include "../identity.h"
#include "../input/trigger_report.h"
#include "../input/haptics.h"
#include "../log.h"

typedef struct LSHandle LSHandle;
typedef struct LSMessage LSMessage;
typedef struct GMainContext GMainContext;
typedef unsigned long token_t;
typedef bool (*reply_fn)(LSHandle *, LSMessage *, void *);
/* ABI storage is aligned and oversized; no private fields are inspected. */
typedef union {
    max_align_t align;
    unsigned char bytes[128];
} ls2_error_storage_t;

static struct {
    void *lib, *glib;
    LSHandle *handle;
    GMainContext *context;
    bool (*error_init)(ls2_error_storage_t *);
    void (*error_free)(ls2_error_storage_t *);
    bool (*reg)(const char *, LSHandle **, ls2_error_storage_t *);
    bool (*unreg)(LSHandle *, ls2_error_storage_t *);
    bool (*attach)(LSHandle *, GMainContext *, ls2_error_storage_t *);
    bool (*call)(LSHandle *, const char *, const char *, reply_fn, void *, token_t *, ls2_error_storage_t *);
    bool (*cancel)(LSHandle *, token_t, ls2_error_storage_t *);
    const char *(*payload)(LSMessage *);
    token_t (*response_token)(LSMessage *);
    GMainContext *(*context_new)(void);
    int (*iterate)(GMainContext *, int);
    void (*context_unref)(GMainContext *);
    token_t token;
    Uint32 deadline;
    ls2_result_t result;
    bool blocked;
} g;

#define LOAD(object, member, name)                                                                                     \
    do {                                                                                                               \
        void *symbol = SDL_LoadFunction(object, name);                                                                 \
        if (!symbol) goto fail;                                                                                        \
        memcpy(&g.member, &symbol, sizeof(symbol));                                                                    \
    } while (0)

void ls2_close(void) {
    if (g.handle) {
        ls2_error_storage_t err;
        g.error_init(&err);
        if (!g.unreg(g.handle, &err)) {
            g.error_free(&err);
            /* Keep the handle and libraries alive rather than risk a late callback into unloaded code. */
            g.result = LS2_FAILED;
            g.blocked = true;
            log_msg("triggers: LS2 unregister failed");
            return;
        }
        g.error_free(&err);
    }
    if (g.context) g.context_unref(g.context);
    if (g.glib) SDL_UnloadObject(g.glib);
    if (g.lib) SDL_UnloadObject(g.lib);
    memset(&g, 0, sizeof(g));
}

bool ls2_open(void) {
    if (g.blocked) return false;
    if (g.handle) return g.context != NULL;
    g.lib = SDL_LoadObject("libluna-service2.so.3");
    g.glib = SDL_LoadObject("libglib-2.0.so.0");
    if (!g.lib || !g.glib) goto fail;
    LOAD(g.lib, error_init, "LSErrorInit");
    LOAD(g.lib, error_free, "LSErrorFree");
    LOAD(g.lib, reg, "LSRegister");
    LOAD(g.lib, unreg, "LSUnregister");
    LOAD(g.lib, attach, "LSGmainContextAttach");
    LOAD(g.lib, call, "LSCallOneReply");
    LOAD(g.lib, cancel, "LSCallCancel");
    LOAD(g.lib, payload, "LSMessageGetPayload");
    LOAD(g.lib, response_token, "LSMessageGetResponseToken");
    LOAD(g.glib, context_new, "g_main_context_new");
    LOAD(g.glib, iterate, "g_main_context_iteration");
    LOAD(g.glib, context_unref, "g_main_context_unref");
    ls2_error_storage_t err;
    g.error_init(&err);
    bool ok = g.reg(HOTARU_APP_ID, &g.handle, &err);
    g.error_free(&err);
    if (!ok) {
        g.handle = NULL;
        g.error_init(&err);
        ok = g.reg(NULL, &g.handle, &err);
        g.error_free(&err);
    }
    if (!ok || !g.handle) goto fail;
    g.context = g.context_new();
    if (!g.context) goto fail;
    g.error_init(&err);
    ok = g.attach(g.handle, g.context, &err);
    g.error_free(&err);
    if (!ok) goto fail;
    return true;
fail:
    ls2_close();
    log_msg("triggers: LS2 transport unavailable");
    return false;
}

static bool on_reply(LSHandle *handle, LSMessage *message, void *ctx) {
    (void)handle;
    (void)ctx;
    if (g.result != LS2_PENDING || g.response_token(message) != g.token) return true;
    const char *payload = g.payload(message);
    struct json_object *obj = payload ? json_tokener_parse(payload) : NULL, *value = NULL;
    bool ok = obj && json_object_object_get_ex(obj, "returnValue", &value) &&
              json_object_is_type(value, json_type_boolean) && json_object_get_boolean(value);
    if (obj) json_object_put(obj);
    g.result = ok ? LS2_OK : LS2_FAILED;
    if (!ok) log_msg("triggers: LS2 sendData refused");
    return true;
}

static bool send_report(const char *address, const uint8_t *report, size_t length) {
    if (g.blocked || !g.handle || !g.context || g.result == LS2_PENDING || !trigger_address_valid(address))
        return false;
    if ((length != TRIGGER_REPORT_LEN || report[0] != 0x31) &&
        (length != HAPTIC_REPORT_LEN || report[0] != 0x32)) return false;
    char payload[4 * HAPTIC_REPORT_LEN + 64];
    int n = snprintf(payload, sizeof(payload), "{\"address\":\"%s\",\"reportData\":[", address);
    if (n < 0 || (size_t)n >= sizeof(payload)) return false;
    size_t used = (size_t)n;
    for (size_t i = 0; i < length; i++) {
        n = snprintf(payload + used, sizeof(payload) - used, "%s%u", i ? "," : "", (unsigned)report[i]);
        if (n < 0 || (size_t)n >= sizeof(payload) - used) return false;
        used += (size_t)n;
    }
    if (sizeof(payload) - used < 3) return false;
    memcpy(payload + used, "]}", 3);
    ls2_error_storage_t err;
    g.error_init(&err);
    g.token = 0;
    bool ok = g.call(g.handle, "luna://com.webos.service.bluetooth2/hid/internal/sendData", payload, on_reply, NULL,
                     &g.token, &err);
    g.error_free(&err);
    g.result = ok ? LS2_PENDING : LS2_FAILED;
    g.deadline = SDL_GetTicks() + 250;
    return ok;
}

bool ls2_send_trigger_report(const char *address, const uint8_t report[78]) {
    return send_report(address, report, TRIGGER_REPORT_LEN);
}

bool ls2_send_haptic_report(const char *address, const uint8_t report[142]) {
    return send_report(address, report, HAPTIC_REPORT_LEN);
}

ls2_result_t ls2_poll(void) {
    if (g.context) {
        for (unsigned i = 0; i < 8 && g.iterate(g.context, 0); i++) {}
    }
    if (g.result == LS2_PENDING && (Sint32)(SDL_GetTicks() - g.deadline) >= 0) {
        ls2_error_storage_t err;
        g.error_init(&err);
        g.cancel(g.handle, g.token, &err);
        g.error_free(&err);
        g.result = LS2_FAILED;
        log_msg("triggers: LS2 reply timed out");
    }
    ls2_result_t result = g.result;
    if (result != LS2_PENDING) g.result = LS2_IDLE;
    return result;
}

#else
bool ls2_open(void) { return false; }
bool ls2_send_trigger_report(const char *address, const uint8_t report[78]) {
    (void)address;
    (void)report;
    return false;
}
bool ls2_send_haptic_report(const char *address, const uint8_t report[142]) {
    (void)address;
    (void)report;
    return false;
}
ls2_result_t ls2_poll(void) { return LS2_IDLE; }
void ls2_close(void) {}
#endif
