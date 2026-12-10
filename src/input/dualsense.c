/* Trigger effects are latest-state, never an unbounded queue. Only the main
 * thread calls transport functions; a pad epoch fences old session events. */
#include "dualsense.h"
#include "haptics.h"

#include <SDL.h>
#include <string.h>

#include "../log.h"
#include "../platform/ls2.h"

static SDL_atomic_t g_epoch;
static char g_address[18], g_next[18];
static bool g_online, g_ready, g_failed, g_reset, g_dirty, g_pending, g_sent_reset;
static uint8_t g_seq;
static Uint32 g_next_send;
static trigger_effects_t g_effects, g_trigger_sent;
#define TRIGGER_REFRESH_MS 500
static Uint32 g_trigger_refresh_at, g_trigger_sent_at;
static bool g_trigger_urgent, g_trigger_sent_refresh;
static uint8_t g_raw_left, g_raw_right;

static bool trigger_active(void) { return g_effects.left[0] != 0x05 || g_effects.right[0] != 0x05; }

static bool trigger_due(Uint32 now) {
    if (!dualsense_ready()) return false;
    if (g_dirty) return g_trigger_urgent || (Sint32)(now - g_next_send) >= 0;
    return trigger_active() && (Sint32)(now - g_trigger_refresh_at) >= 0;
}

/* The producer is libchiaki's callback; only the main thread sends to LS2. */
static SDL_SpinLock g_haptic_lock;
static haptic_queue_t g_haptic_queue;
static bool g_haptic_on, g_haptic_failed, g_haptic_stop, g_haptic_live, g_sent_haptic;
static unsigned g_haptic_tail, g_haptic_phase, g_haptic_acks;
static uint8_t g_haptic_counter;
static Uint32 g_haptic_next, g_haptic_sent_at, g_haptic_stat_at;
static unsigned g_haptic_stat_sent, g_haptic_stat_acks, g_haptic_stat_max_rtt, g_haptic_stat_max_age;
static Uint32 g_haptic_last_tick, g_haptic_last_send;
static unsigned g_haptic_stat_max_tick_gap, g_haptic_stat_max_send_gap, g_haptic_stat_due_wait_haptic;
static unsigned g_haptic_stat_due_wait_control, g_haptic_stat_depth, g_haptic_stat_oldest;
static unsigned g_haptic_stat_skipped;

static indicator_state_t g_led;
static uint8_t g_led_dirty, g_led_owned, g_led_clear;
static bool g_led_on, g_led_failed, g_sent_led, g_sent_led_clear;
static Uint32 g_led_next;

bool dualsense_haptics_active(void) { return g_haptic_on && g_haptic_live && !g_haptic_failed; }

unsigned dualsense_epoch(void) { return (unsigned)SDL_AtomicGet(&g_epoch); }
bool dualsense_ready(void) { return g_online && g_ready && !g_failed; }

bool dualsense_negotiate(bool ps5, bool pad_online) {
    /* PS5 fixes its feedback protocol at session startup. With no pad yet,
     * reserve DualSense support for later hotplug; retain legacy negotiation
     * for an already attached controller without a usable DualSense transport. */
    return ps5 && (!pad_online || g_next[0] || (g_online && !g_failed));
}

void dualsense_haptics_enable(bool on) {
    on = on && dualsense_ready() && ls2_pcm_healthy() && !g_haptic_failed && !g_haptic_stop;
    if (on == g_haptic_on) return;
    SDL_AtomicLock(&g_haptic_lock);
    g_haptic_on = on;
    haptic_clear(&g_haptic_queue);
    SDL_AtomicUnlock(&g_haptic_lock);
    g_haptic_tail = 0;
    if (on) {
        g_haptic_next = SDL_GetTicks();
        g_haptic_phase = 0;
        g_haptic_acks = 0;
        g_haptic_stat_at = g_haptic_next;
        g_haptic_stat_sent = g_haptic_stat_acks = g_haptic_stat_max_rtt = g_haptic_stat_max_age = 0;
        g_haptic_last_tick = g_haptic_last_send = 0;
        g_haptic_stat_max_tick_gap = g_haptic_stat_max_send_gap = g_haptic_stat_due_wait_haptic = 0;
        g_haptic_stat_due_wait_control = g_haptic_stat_depth = g_haptic_stat_oldest = 0;
        g_haptic_stat_skipped = 0;
    } else if (g_haptic_live || ls2_pcm_pending()) {
        g_haptic_stop = true;
    }
}

void dualsense_haptics_frame(const uint8_t *pcm, size_t size) {
    /* Never wait on the media callback, or perform a Luna call from it. */
    if (!SDL_AtomicTryLock(&g_haptic_lock)) return;
    if (g_haptic_on) haptic_push(&g_haptic_queue, pcm, size, SDL_GetTicks());
    SDL_AtomicUnlock(&g_haptic_lock);
}

bool dualsense_indicators_ready(void) { return dualsense_ready() && !g_led_failed; }

void dualsense_indicators_enable(bool on) {
    on = on && dualsense_indicators_ready();
    if (g_led_on == on) return;
    g_led_on = on;
    if (on) g_led_dirty = g_led.mask;
    else {
        g_led_dirty = 0;
        g_led_clear |= g_led_owned;
        g_led_owned = 0;
    }
}

void dualsense_indicators(const indicator_state_t *state, unsigned epoch) {
    if (!state || !dualsense_indicators_ready() || epoch != dualsense_epoch()) return;
    if ((state->mask & LED_RGB) && (!(g_led.mask & LED_RGB) || memcmp(g_led.rgb, state->rgb, 3) != 0)) {
        memcpy(g_led.rgb, state->rgb, 3);
        g_led.mask |= LED_RGB;
        if (g_led_on) g_led_dirty |= LED_RGB;
    }
    if ((state->mask & LED_PLAYER) && (state->player < 5 || state->player == 0xff) &&
        (!(g_led.mask & LED_PLAYER) || g_led.player != state->player)) {
        g_led.player = state->player;
        g_led.mask |= LED_PLAYER;
        if (g_led_on) g_led_dirty |= LED_PLAYER;
    }
}

static void invalidate(void) {
    dualsense_indicators_enable(false);
    memset(&g_led, 0, sizeof(g_led));
    g_led_dirty = 0;
    dualsense_haptics_enable(false);
    SDL_AtomicAdd(&g_epoch, 1);
    g_ready = false;
    g_dirty = g_trigger_urgent = false;
    g_raw_left = g_raw_right = 0;
    g_trigger_refresh_at = 0;
    memset(&g_effects, 0, sizeof(g_effects));
    trigger_effect_normalize(g_effects.left);
    trigger_effect_normalize(g_effects.right);
}

void dualsense_reset(void) {
    if (g_address[0])
        log_msg("triggers: reset requested t=%u epoch=%u online=%u", SDL_GetTicks(), dualsense_epoch(),
                (unsigned)g_online);
    invalidate();
    g_haptic_failed = false;
    g_led_failed = false;
    if (g_address[0] && !g_failed) g_reset = true;
    dualsense_tick();
}

void dualsense_end_session(void) {
    dualsense_reset();
    Uint32 deadline = SDL_GetTicks() + 550;
    while ((g_pending || ls2_pcm_pending() || g_reset || g_haptic_stop || g_led_clear) &&
           (Sint32)(SDL_GetTicks() - deadline) < 0) {
        dualsense_tick();
        if (g_pending || ls2_pcm_pending() || g_reset || g_haptic_stop || g_led_clear) SDL_Delay(2);
    }
}

void dualsense_detach(void) {
    g_next[0] = '\0';
    g_online = false;
    dualsense_reset();
}

void dualsense_attach(const char *address) {
    dualsense_detach();
    if (!trigger_address_valid(address)) return;
    memcpy(g_next, address, sizeof(g_next));
}

void dualsense_effects(const trigger_effects_t *effects, unsigned epoch) {
    if (!effects || !dualsense_ready() || epoch != dualsense_epoch()) return;
    trigger_effects_t normalized = *effects;
    trigger_effect_normalize(normalized.left);
    trigger_effect_normalize(normalized.right);
    if (g_raw_left != effects->left[0] || g_raw_right != effects->right[0] || normalized.left[0] != g_effects.left[0] ||
        normalized.right[0] != g_effects.right[0]) {
        log_msg("triggers: mode t=%u epoch=%u raw=%02x/%02x normalized=%02x/%02x", SDL_GetTicks(), dualsense_epoch(),
                (unsigned)effects->left[0], (unsigned)effects->right[0], (unsigned)normalized.left[0],
                (unsigned)normalized.right[0]);
    }
    g_raw_left = effects->left[0];
    g_raw_right = effects->right[0];
    if (!memcmp(&normalized, &g_effects, sizeof(normalized))) return;
    /* A new explicit release must not wait for the active-effect rate limit. */
    if ((g_effects.left[0] != 0x05 && normalized.left[0] == 0x05) ||
        (g_effects.right[0] != 0x05 && normalized.right[0] == 0x05))
        g_trigger_urgent = true;
    g_effects = normalized;
    g_dirty = true;
    log_probe("triggers: L2 mode %02x R2 mode %02x", (unsigned)normalized.left[0], (unsigned)normalized.right[0]);
}

static void failed(void) {
    if (!g_failed) log_event(LOG_WARN, "INPUT", "DualSense trigger transport unavailable");
    g_failed = true;
    invalidate();
}

static bool send_haptic_silence(void) {
    uint8_t report[HAPTIC_REPORT_LEN];
    haptic_report(report, g_seq++, g_haptic_counter++, NULL);
    g_sent_led = false;
    g_sent_haptic = true;
    g_sent_reset = false;
    g_haptic_sent_at = SDL_GetTicks();
    if (g_haptic_last_send) {
        unsigned gap = g_haptic_sent_at - g_haptic_last_send;
        if (gap > g_haptic_stat_max_send_gap) g_haptic_stat_max_send_gap = gap;
    }
    g_haptic_last_send = g_haptic_sent_at;
    g_pending = ls2_send_haptic_report(g_address, report);
    if (g_pending) g_haptic_stat_sent++;
    if (!g_pending) {
        g_haptic_failed = true;
        dualsense_haptics_enable(false);
        log_msg("haptics: LS2 send failed; coil lane disabled");
    }
    return g_pending;
}

static bool send_pcm(const haptic_sample_t samples[HAPTIC_FRAMES]) {
    uint8_t report[HAPTIC_REPORT_LEN];
    haptic_report(report, g_seq++, g_haptic_counter++, samples);
    Uint32 now = SDL_GetTicks();
    if (g_haptic_last_send) {
        unsigned gap = now - g_haptic_last_send;
        if (gap > g_haptic_stat_max_send_gap) g_haptic_stat_max_send_gap = gap;
    }
    g_haptic_last_send = now;
    if (ls2_send_pcm(g_address, report)) {
        g_haptic_stat_sent++;
        return true;
    }
    g_haptic_failed = true;
    dualsense_haptics_enable(false);
    log_msg("haptics: PCM send failed; coil lane disabled");
    return false;
}

static void haptic_tick(void) {
    if (!g_haptic_on || !dualsense_ready()) return;
    Uint32 now = SDL_GetTicks();
    if ((Sint32)(now - g_haptic_next) < 0) return;
    /* 32 frames at 3000 Hz: 10, 11, 11 ms; never burst to catch up after a stall. */
    if ((Sint32)(now - g_haptic_next) >= 10) g_haptic_next = now;
    g_haptic_next += g_haptic_phase == 0 ? 10 : 11;
    g_haptic_phase = (g_haptic_phase + 1) % 3;
    haptic_sample_t samples[HAPTIC_FRAMES];
    SDL_AtomicLock(&g_haptic_lock);
    unsigned count = haptic_take(&g_haptic_queue, samples, SDL_GetTicks(), g_haptic_live);
    unsigned age = g_haptic_queue.last_take_age;
    SDL_AtomicUnlock(&g_haptic_lock);
    if (age > g_haptic_stat_max_age) g_haptic_stat_max_age = age;
    bool active = false;
    for (unsigned i = 0; i < count; i++) {
        if (samples[i].left || samples[i].right) active = true;
    }
    if (active) {
        /* The frame was already removed from the queue. Never replay it if
         * the transport window is full, even when the ACK arrives later. */
        if (!ls2_pcm_available()) {
            g_haptic_stat_skipped++;
            return;
        }
        g_haptic_live = true; /* even a failed request could have reached the device */
        g_haptic_tail = 3;
        send_pcm(samples);
    } else if (g_haptic_tail && !ls2_pcm_pending()) {
        g_haptic_tail--;
        send_haptic_silence();
        if (!g_haptic_tail && g_pending) {
            g_haptic_live = false;
            g_haptic_last_send = 0;
        }
    }
}

/* Sample the scheduler even if LS2 is busy; logging from haptic_tick alone
 * hides transport starvation. ACK includes polling delay, not coil playback. */
static void haptic_stats_tick(Uint32 now) {
    if (!g_haptic_on) return;
    if (g_haptic_last_tick) {
        unsigned gap = now - g_haptic_last_tick;
        if (gap > g_haptic_stat_max_tick_gap) g_haptic_stat_max_tick_gap = gap;
    }
    g_haptic_last_tick = now;
    if ((Sint32)(now - g_haptic_next) >= 0) {
        if (ls2_pcm_pending() >= LS2_PCM_WINDOW || (g_pending && g_sent_haptic)) g_haptic_stat_due_wait_haptic++;
        else if (g_pending) g_haptic_stat_due_wait_control++;
    }
    unsigned depth = 0, oldest = 0, received = 0, dropped = 0;
    if (!SDL_AtomicTryLock(&g_haptic_lock)) return;
    depth = g_haptic_queue.count;
    if (depth) oldest = SDL_GetTicks() - g_haptic_queue.arrival[g_haptic_queue.head];
    received = g_haptic_queue.received;
    dropped = g_haptic_queue.dropped;
    SDL_AtomicUnlock(&g_haptic_lock);
    if (depth > g_haptic_stat_depth) g_haptic_stat_depth = depth;
    if (oldest > g_haptic_stat_oldest) g_haptic_stat_oldest = oldest;
    if (now - g_haptic_stat_at < 5000) return;
    log_msg("haptics: 5s window sent=%u ack=%u max_ack_ms=%u max_pcm_age_ms=%u frames_in=%u dropped=%u",
            g_haptic_stat_sent, g_haptic_stat_acks, g_haptic_stat_max_rtt, g_haptic_stat_max_age, received, dropped);
    log_msg("haptics: scheduler max_tick_gap_ms=%u max_send_gap_ms=%u due_wait_haptic=%u due_wait_control=%u",
            g_haptic_stat_max_tick_gap, g_haptic_stat_max_send_gap, g_haptic_stat_due_wait_haptic,
            g_haptic_stat_due_wait_control);
    log_msg("haptics: queue peak_observed_frames=%u oldest_observed_ms=%u", g_haptic_stat_depth, g_haptic_stat_oldest);
    log_msg("haptics: async window=%u pending=%u skipped_intervals=%u", LS2_PCM_WINDOW, ls2_pcm_pending(),
            g_haptic_stat_skipped);
    g_haptic_stat_skipped = 0;
    g_haptic_stat_at = now;
    g_haptic_stat_sent = g_haptic_stat_acks = g_haptic_stat_max_rtt = g_haptic_stat_max_age = 0;
    g_haptic_stat_max_tick_gap = g_haptic_stat_max_send_gap = g_haptic_stat_due_wait_haptic = 0;
    g_haptic_stat_due_wait_control = g_haptic_stat_depth = g_haptic_stat_oldest = 0;
}

static void send_led(bool clear) {
    indicator_state_t state = clear ? (indicator_state_t){ .mask = g_led_clear, .player = 0xff } : g_led;
    if (clear) g_led_clear = 0;
    else {
        state.mask = g_led_dirty;
        g_led_dirty = 0;
        g_led_owned |= state.mask; /* a failed request may still have reached the pad */
    }
    uint8_t report[TRIGGER_REPORT_LEN];
    indicator_report(report, g_seq++, &state);
    g_sent_led = true;
    g_sent_led_clear = clear;
    g_sent_haptic = g_sent_reset = false;
    g_led_next = SDL_GetTicks() + 100;
    g_pending = ls2_send_trigger_report(g_address, report);
    if (!g_pending) {
        g_led_failed = true;
        dualsense_indicators_enable(false);
        log_msg("indicators: LS2 send failed; LED lane disabled");
    }
}

void dualsense_tick(void) {
    ls2_result_t result = ls2_poll();
    if (g_pending && result != LS2_PENDING) {
        g_pending = false;
        if (g_sent_led) {
            if (result != LS2_OK) {
                g_led_failed = true;
                dualsense_indicators_enable(false);
                log_msg("indicators: LS2 reply failed; LED lane disabled");
            } else if (!g_sent_led_clear) log_probe("indicators: console light state acknowledged");
        } else if (g_sent_haptic) {
            if (result == LS2_OK) {
                unsigned rtt = SDL_GetTicks() - g_haptic_sent_at;
                g_haptic_stat_acks++;
                if (rtt > g_haptic_stat_max_rtt) g_haptic_stat_max_rtt = rtt;
            }
            if (result != LS2_OK) {
                g_haptic_failed = true;
                dualsense_haptics_enable(false);
                log_msg("haptics: LS2 silence reply failed; coil lane disabled");
            }
        } else if (result != LS2_OK) {
            log_msg("triggers: control ACK failed t=%u epoch=%u reset=%u refresh=%u", SDL_GetTicks(), dualsense_epoch(),
                    (unsigned)g_sent_reset, (unsigned)g_trigger_sent_refresh);
            /* A failed active report may have reached the pad: attempt a reset once. */
            if (!g_sent_reset) g_reset = true;
            failed();
        } else if (g_sent_reset && !g_reset && g_online && !g_failed) {
            SDL_AtomicAdd(&g_epoch, 1); /* drop effects received before reset acknowledgement */
            g_ready = true;
            log_event(LOG_OK, "INPUT", "DualSense Bluetooth trigger transport ready");
        } else if (!g_sent_reset) {
            log_probe("triggers: ACK t=%u rtt=%u refresh=%u L2=%02x R2=%02x", SDL_GetTicks(),
                      SDL_GetTicks() - g_trigger_sent_at, (unsigned)g_trigger_sent_refresh,
                      (unsigned)g_trigger_sent.left[0], (unsigned)g_trigger_sent.right[0]);
        }
    }
    ls2_pcm_stats_t pcm = ls2_pcm_take_stats();
    if (pcm.acked) {
        if (!g_haptic_acks) log_event(LOG_OK, "INPUT", "DualSense native haptics report acknowledged");
        g_haptic_acks += pcm.acked;
        g_haptic_stat_acks += pcm.acked;
        if (pcm.max_rtt_ms > g_haptic_stat_max_rtt) g_haptic_stat_max_rtt = pcm.max_rtt_ms;
    }
    if (pcm.failed) {
        g_haptic_failed = true;
        dualsense_haptics_enable(false);
        log_msg("haptics: async PCM reply failed or timed out; coil lane disabled");
    }
    Uint32 now = SDL_GetTicks();
    haptic_stats_tick(now);
    if (g_pending) return;
    /* Stop producing PCM whenever a control command is due. Drain the small
     * window before issuing control, so no new PCM can overtake a reset. */
    bool control_due = g_reset || g_haptic_stop || g_led_clear || !g_online || trigger_due(now) ||
                       (g_led_on && g_led_dirty && dualsense_indicators_ready() && (Sint32)(now - g_led_next) >= 0);
    if (ls2_pcm_pending() && control_due) return;
    if (g_reset && g_address[0]) {
        g_reset = false;
        uint8_t report[TRIGGER_REPORT_LEN];
        trigger_report(report, g_seq++, NULL);
        g_sent_led = false;
        g_sent_haptic = false;
        g_sent_reset = true;
        g_trigger_sent_refresh = false;
        g_pending = ls2_send_trigger_report(g_address, report);
        if (!g_pending) failed();
        return;
    }
    if (g_haptic_stop && g_address[0]) {
        g_haptic_stop = false;
        g_haptic_live = false;
        g_haptic_tail = 0;
        send_haptic_silence(); /* bounded best effort; never retry a failed silence indefinitely */
        return;
    }
    if (g_led_clear && g_address[0]) {
        send_led(true);
        return;
    }
    if (!g_online && g_address[0]) {
        ls2_close();
        g_address[0] = '\0';
    }
    if (!g_address[0] && g_next[0]) {
        memcpy(g_address, g_next, sizeof(g_address));
        g_next[0] = '\0';
        g_online = true;
        g_failed = false;
        g_seq = 0;
        g_haptic_counter = 0;
        g_haptic_failed = false;
        g_led_failed = false;
        g_led_next = SDL_GetTicks();
        g_next_send = SDL_GetTicks();
        invalidate();
        if (!ls2_open()) {
            failed();
            return;
        }
        g_reset = true; /* never activate a newly attached pad before an acknowledged reset */
        return;
    }
    if (trigger_due(now)) {
        uint8_t report[TRIGGER_REPORT_LEN];
        /* Always rebuild from current desired state, never retry old bytes.
         * Both-OFF is sent once on change and never refreshed. */
        g_trigger_sent = g_effects;
        g_trigger_sent_refresh = !g_dirty;
        trigger_report(report, g_seq++, &g_trigger_sent);
        g_dirty = g_trigger_urgent = false;
        g_sent_led = false;
        g_sent_haptic = false;
        g_sent_reset = false;
        g_trigger_sent_at = SDL_GetTicks();
        g_next_send = g_trigger_sent_at + 20;
        g_trigger_refresh_at = g_trigger_sent_at + TRIGGER_REFRESH_MS;
        log_probe("triggers: send t=%u epoch=%u refresh=%u L2=%02x R2=%02x", g_trigger_sent_at, dualsense_epoch(),
                  (unsigned)g_trigger_sent_refresh, (unsigned)g_trigger_sent.left[0],
                  (unsigned)g_trigger_sent.right[0]);
        g_pending = ls2_send_trigger_report(g_address, report);
        if (!g_pending) {
            log_msg("triggers: control send failed t=%u epoch=%u refresh=%u", SDL_GetTicks(), dualsense_epoch(),
                    (unsigned)g_trigger_sent_refresh);
            g_reset = true;
            failed();
        }
        return;
    }
    if (g_led_on && g_led_dirty && dualsense_indicators_ready() && (Sint32)(SDL_GetTicks() - g_led_next) >= 0) {
        send_led(false);
        return;
    }
    haptic_tick();
}

void dualsense_shutdown(void) {
    dualsense_detach();
    Uint32 deadline = SDL_GetTicks() + 600;
    do {
        dualsense_tick();
        if (!g_pending && !ls2_pcm_pending() && !g_reset && !g_haptic_stop && !g_led_clear && !g_address[0]) break;
        SDL_Delay(2);
    } while ((Sint32)(SDL_GetTicks() - deadline) < 0);
    ls2_close();
}
