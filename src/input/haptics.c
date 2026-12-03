/* Coil subpacket layout follows punktfunk/client-webos (MIT, pinned in THIRD_PARTY_NOTICES).
 * 3 kHz stereo s16 PCM from libchiaki maps to the controller's 3 kHz stereo s8 frames. */
#include "haptics.h"

#include <string.h>

#include "trigger_report.h"

static int8_t sample8(const uint8_t *p) {
    int value = (int)p[0] + 256 * (int)p[1];
    if (value >= 32768) value -= 65536;
    return (int8_t)(value / 256);
}

void haptic_clear(haptic_queue_t *q) { memset(q, 0, sizeof(*q)); }

bool haptic_push(haptic_queue_t *q, const uint8_t *pcm, size_t bytes, uint32_t now) {
    if (!pcm || !bytes || bytes > HAPTIC_MAX_PCM || bytes % 4) return false;
    for (size_t i = 0; i < bytes; i += 4) {
        if (q->count == HAPTIC_CAPACITY) {
            q->head = (q->head + 1) % HAPTIC_CAPACITY;
            q->count--;
            q->dropped++;
        }
        unsigned pos = (q->head + q->count) % HAPTIC_CAPACITY;
        q->data[pos].left = sample8(pcm + i);
        q->data[pos].right = sample8(pcm + i + 2);
        q->arrival[pos] = now;
        q->count++;
        q->received++;
    }
    q->last_at = now;
    return true;
}

unsigned haptic_take(haptic_queue_t *q, haptic_sample_t out[HAPTIC_FRAMES], uint32_t now, bool playing) {
    memset(out, 0, sizeof(*out) * HAPTIC_FRAMES);
    q->last_take_age = 0;
    /* Age each sample, not the most recent packet: a fresh callback must not
     * make older queued frames young again. Prefer timely feedback over replay. */
    while (q->count && now - q->arrival[q->head] > 40) {
        q->head = (q->head + 1) % HAPTIC_CAPACITY;
        q->count--;
        q->dropped++;
    }
    if (!playing && q->count < HAPTIC_FRAMES && now - q->last_at < 11) return 0;
    /* Prefer recent samples if the consumer was delayed; never catch up in a burst. */
    if (q->count > 3 * HAPTIC_FRAMES) {
        unsigned skip = q->count - 3 * HAPTIC_FRAMES;
        q->head = (q->head + skip) % HAPTIC_CAPACITY;
        q->count -= skip;
        q->dropped += skip;
    }
    unsigned count = q->count < HAPTIC_FRAMES ? q->count : HAPTIC_FRAMES;
    if (count) q->last_take_age = now - q->arrival[q->head];
    for (unsigned i = 0; i < count; i++) {
        out[i] = q->data[q->head];
        q->head = (q->head + 1) % HAPTIC_CAPACITY;
    }
    q->count -= count;
    return count;
}

void haptic_report(uint8_t out[HAPTIC_REPORT_LEN], uint8_t seq, uint8_t counter,
                   const haptic_sample_t samples[HAPTIC_FRAMES]) {
    memset(out, 0, HAPTIC_REPORT_LEN);
    out[0] = 0x32;
    out[1] = (uint8_t)((seq & 15u) << 4);
    out[2] = 0x91;
    out[3] = 7;
    out[4] = 0xfe;
    out[9] = 0xff;
    out[10] = counter;
    out[11] = 0x92;
    out[12] = 64;
    if (samples) {
        for (unsigned i = 0; i < HAPTIC_FRAMES; i++) {
            out[13 + 2 * i] = (uint8_t)samples[i].left;
            out[14 + 2 * i] = (uint8_t)samples[i].right;
        }
    }
    dualsense_report_seal(out, HAPTIC_REPORT_LEN);
}
