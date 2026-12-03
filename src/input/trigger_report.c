/* Bluetooth report layout: Sony hid-playstation and punktfunk/client-webos
 * (MIT OR Apache-2.0, commit 229c3c217e10464df52dca094222abeca8ffaff7).
 * Only trigger flags are asserted; no motor, LED, audio or power commands. */
#include "trigger_report.h"

#include <ctype.h>
#include <string.h>

bool trigger_address_valid(const char *address) {
    if (!address || strlen(address) != 17) return false;
    bool nonzero = false, nonff = false;
    for (unsigned i = 0; i < 17; i++) {
        unsigned char c = (unsigned char)address[i];
        if (i % 3 == 2) {
            if (c != ':') return false;
        } else {
            if (!isxdigit(c)) return false;
            if (c != '0') nonzero = true;
            if (tolower(c) != 'f') nonff = true;
        }
    }
    return nonzero && nonff;
}

void trigger_effect_normalize(uint8_t effect[TRIGGER_EFFECT_LEN]) {
    switch (effect[0]) {
        case 0x01:
        case 0x02:
        case 0x06:
        case 0x21:
        case 0x22:
        case 0x23:
        case 0x26:
        case 0x27: return;
        default:
            /* Explicit motor release, as used by chiaki-ng Controller::~Controller. */
            memset(effect, 0, TRIGGER_EFFECT_LEN);
            effect[0] = 0x05;
            break;
    }
}

static uint32_t crc_byte(uint32_t crc, uint8_t value) {
    crc ^= value;
    for (unsigned i = 0; i < 8; i++) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
    return crc;
}

void dualsense_report_seal(uint8_t *report, size_t length) {
    if (!report || length < 4) return;
    uint32_t crc = crc_byte(0xffffffffu, 0xa2);
    size_t body = length - 4;
    for (size_t i = 0; i < body; i++) crc = crc_byte(crc, report[i]);
    crc ^= 0xffffffffu;
    for (unsigned i = 0; i < 4; i++) report[body + i] = (uint8_t)(crc >> (8u * i));
}

void trigger_report(uint8_t out[TRIGGER_REPORT_LEN], uint8_t seq, const trigger_effects_t *effects) {
    memset(out, 0, TRIGGER_REPORT_LEN);
    out[0] = 0x31;
    out[1] = (uint8_t)((seq & 15u) << 4);
    out[2] = 0x10;
    out[3] = 0x0c;
    if (effects) {
        memcpy(out + 13, effects->right, TRIGGER_EFFECT_LEN);
        memcpy(out + 24, effects->left, TRIGGER_EFFECT_LEN);
    }
    trigger_effect_normalize(out + 13);
    trigger_effect_normalize(out + 24);
    dualsense_report_seal(out, TRIGGER_REPORT_LEN);
}

/* LED-only common report: no trigger, motor, audio, microphone or power flags. */
void indicator_report(uint8_t out[TRIGGER_REPORT_LEN], uint8_t seq, const indicator_state_t *state) {
    memset(out, 0, TRIGGER_REPORT_LEN);
    out[0] = 0x31;
    out[1] = (uint8_t)((seq & 15u) << 4);
    out[2] = 0x10;
    if (state && (state->mask & LED_RGB)) {
        out[4] |= 0x04;
        memcpy(out + 47, state->rgb, 3);
    }
    if (state && (state->mask & LED_PLAYER)) {
        static const uint8_t lights[] = { 0x04, 0x0a, 0x15, 0x1b, 0x1f };
        out[4] |= 0x10;
        if (state->player < sizeof(lights)) out[46] = lights[state->player] | 0x20;
    }
    dualsense_report_seal(out, TRIGGER_REPORT_LEN);
}
