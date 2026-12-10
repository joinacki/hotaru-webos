#ifndef HOTARU_BATTERY_H
#define HOTARU_BATTERY_H

#include <stdbool.h>

typedef enum {
    PAD_BATTERY_UNKNOWN,
    PAD_BATTERY_DISCHARGING,
    PAD_BATTERY_CHARGING,
    PAD_BATTERY_FULL,
    PAD_BATTERY_NOT_CHARGING,
} pad_battery_status_t;

typedef struct {
    int percent;
    pad_battery_status_t status;
} pad_battery_t;

/* Directory must belong to the selected evdev node's HID parent. */
bool pad_battery_read(const char *directory, pad_battery_t *out);
const char *pad_battery_suffix(pad_battery_status_t status);

#endif
