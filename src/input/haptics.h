/* DualSense voice-coil PCM and bounded queue. No speaker audio or rumble conversion. */
#ifndef HOTARU_HAPTICS_H
#define HOTARU_HAPTICS_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define HAPTIC_REPORT_LEN 142
#define HAPTIC_FRAMES     32
#define HAPTIC_CAPACITY   192
#define HAPTIC_MAX_PCM    480

typedef struct { int8_t left, right; } haptic_sample_t;

typedef struct {
    haptic_sample_t data[HAPTIC_CAPACITY];
    uint32_t arrival[HAPTIC_CAPACITY];
    unsigned head, count, dropped, received, last_take_age;
    uint32_t last_at;
} haptic_queue_t;

/* Caller serializes access. Input is stereo signed 16-bit little-endian at 3 kHz. */
bool haptic_push(haptic_queue_t *q, const uint8_t *pcm, size_t bytes, uint32_t now);
unsigned haptic_take(haptic_queue_t *q, haptic_sample_t out[HAPTIC_FRAMES], uint32_t now, bool playing);
void haptic_clear(haptic_queue_t *q);
void haptic_report(uint8_t out[HAPTIC_REPORT_LEN], uint8_t seq, uint8_t counter,
                   const haptic_sample_t samples[HAPTIC_FRAMES]);

#endif
