/* DualSense Bluetooth trigger-only output report. */
#ifndef HOTARU_TRIGGER_REPORT_H
#define HOTARU_TRIGGER_REPORT_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define TRIGGER_EFFECT_LEN 11
#define TRIGGER_REPORT_LEN 78
#define LED_RGB            1u
#define LED_PLAYER         2u

typedef struct { uint8_t mask, rgb[3], player; /* zero-based player index, 0xff = off */ } indicator_state_t;

typedef struct { uint8_t left[TRIGGER_EFFECT_LEN], right[TRIGGER_EFFECT_LEN]; } trigger_effects_t;

bool trigger_address_valid(const char *address);
void trigger_effect_normalize(uint8_t effect[TRIGGER_EFFECT_LEN]);
void indicator_report(uint8_t out[TRIGGER_REPORT_LEN], uint8_t seq, const indicator_state_t *state);
void dualsense_report_seal(uint8_t *report, size_t length);
void trigger_report(uint8_t out[TRIGGER_REPORT_LEN], uint8_t seq, const trigger_effects_t *effects);

#endif
