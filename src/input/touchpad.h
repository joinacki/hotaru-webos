/* Portable two-slot evdev touch state and Remote Play contact mapping. */
#ifndef HOTARU_TOUCHPAD_H
#define HOTARU_TOUCHPAD_H

#include <stdbool.h>
#include <stdint.h>

#define TOUCH_CONTACTS  2
#define TOUCH_PS5_X_MAX 1919
#define TOUCH_PS5_Y_MAX 1079
#define TOUCH_PS4_X_MAX 1920
#define TOUCH_PS4_Y_MAX 942

typedef struct {
    bool active;
    uint16_t x, y;
    uint32_t serial;
} touch_contact_t;

typedef struct {
    int32_t tracking, x, y;
    bool x_known, y_known;
    uint32_t serial;
} touch_slot_t;

typedef struct {
    touch_slot_t slots[TOUCH_CONTACTS];
    touch_contact_t contacts[TOUCH_CONTACTS];
    int32_t xmin, xmax, ymin, ymax;
    int slot;
    uint32_t serial;
    bool click, click_pending, dropped;
} touchpad_state_t;

typedef enum {
    TOUCH_SLOT,
    TOUCH_TRACKING,
    TOUCH_X,
    TOUCH_Y,
    TOUCH_CLICK,
    TOUCH_REPORT,
    TOUCH_DROPPED,
} touch_event_t;

bool touchpad_configure(touchpad_state_t *s, int32_t xmin, int32_t xmax, int32_t ymin, int32_t ymax);
void touchpad_clear(touchpad_state_t *s);
void touchpad_seed(touchpad_state_t *s, int slot, int32_t x, int32_t y);
/* true after a dropped frame's SYN_REPORT: caller must seed the current slot/axes again. */
bool touchpad_event(touchpad_state_t *s, touch_event_t event, int32_t value);
bool touchpad_identity_match(uint16_t bus, uint16_t vendor, uint16_t product, const char *selected,
                             const char *candidate);

typedef struct {
    bool active;
    uint16_t x, y;
    uint8_t id;
    uint32_t serial;
} touch_wire_contact_t;

typedef struct {
    touch_wire_contact_t contacts[TOUCH_CONTACTS];
    uint8_t next_id;
    bool normalized;
} touch_wire_t;

/* A new contact gets a new 7-bit ID; keep a still-held finger's ID across frames. */
void touch_wire_update(touch_wire_t *wire, const touch_contact_t contacts[TOUCH_CONTACTS], bool normalized, bool ps5);

#endif
