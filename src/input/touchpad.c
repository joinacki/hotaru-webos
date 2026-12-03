#include "touchpad.h"

#include <string.h>
#include <strings.h>

#include "trigger_report.h"

void touchpad_clear(touchpad_state_t *s) {
    memset(s->slots, 0, sizeof(s->slots));
    memset(s->contacts, 0, sizeof(s->contacts));
    for (unsigned i = 0; i < TOUCH_CONTACTS; i++) s->slots[i].tracking = -1;
    s->slot = -1;
    s->click = s->click_pending = s->dropped = false;
}

bool touchpad_configure(touchpad_state_t *s, int32_t xmin, int32_t xmax, int32_t ymin, int32_t ymax) {
    touchpad_clear(s);
    if (xmin >= xmax || ymin >= ymax) return false;
    s->xmin = xmin;
    s->xmax = xmax;
    s->ymin = ymin;
    s->ymax = ymax;
    return true;
}

void touchpad_seed(touchpad_state_t *s, int slot, int32_t x, int32_t y) {
    if (slot < 0 || slot >= TOUCH_CONTACTS) return;
    s->slots[slot].x = x;
    s->slots[slot].y = y;
    s->slots[slot].x_known = s->slots[slot].y_known = true;
}

static uint16_t scale(int32_t value, int32_t min, int32_t max, uint16_t target) {
    if (value <= min || max <= min) return 0;
    if (value >= max) return target;
    int64_t span = (int64_t)max - min;
    return (uint16_t)(((int64_t)value - min) * target / span);
}

bool touchpad_event(touchpad_state_t *s, touch_event_t event, int32_t value) {
    if (event == TOUCH_DROPPED) {
        touchpad_clear(s);
        s->dropped = true;
        return false;
    }
    if (s->dropped) {
        if (event != TOUCH_REPORT) return false;
        s->dropped = false;
        return true;
    }
    if (event == TOUCH_REPORT) {
        for (unsigned i = 0; i < TOUCH_CONTACTS; i++) {
            touch_slot_t *slot = &s->slots[i];
            touch_contact_t *c = &s->contacts[i];
            c->active = slot->tracking >= 0 && slot->x_known && slot->y_known;
            c->serial = slot->serial;
            c->x = scale(slot->x, s->xmin, s->xmax, TOUCH_PS5_X_MAX);
            c->y = scale(slot->y, s->ymin, s->ymax, TOUCH_PS5_Y_MAX);
        }
        s->click = s->click_pending;
        return false;
    }
    if (event == TOUCH_CLICK) {
        if (value == 0 || value == 1) s->click_pending = value == 1;
        return false;
    }
    if (event == TOUCH_SLOT) {
        s->slot = value >= 0 && value < TOUCH_CONTACTS ? value : -1;
        return false;
    }
    if (s->slot < 0 || s->slot >= TOUCH_CONTACTS) return false;
    touch_slot_t *slot = &s->slots[s->slot];
    switch (event) {
        case TOUCH_TRACKING:
            if (value >= 0 && value != slot->tracking) {
                if (++s->serial == 0) ++s->serial;
                slot->serial = s->serial;
            }
            slot->tracking = value >= 0 ? value : -1;
            break;
        case TOUCH_X:
            slot->x = value;
            slot->x_known = true;
            break;
        case TOUCH_Y:
            slot->y = value;
            slot->y_known = true;
            break;
        default: break;
    }
    return false;
}

bool touchpad_identity_match(uint16_t bus, uint16_t vendor, uint16_t product, const char *selected,
                             const char *candidate) {
    return bus == 0x0005 && vendor == 0x054c && product == 0x0ce6 && trigger_address_valid(selected) &&
           trigger_address_valid(candidate) && strcasecmp(selected, candidate) == 0;
}

void touch_wire_update(touch_wire_t *wire, const touch_contact_t contacts[TOUCH_CONTACTS], bool normalized, bool ps5) {
    for (unsigned i = 0; i < TOUCH_CONTACTS; i++) {
        touch_wire_contact_t *w = &wire->contacts[i];
        if (!contacts[i].active || w->serial != contacts[i].serial || wire->normalized != normalized) w->active = false;
    }
    wire->normalized = normalized;
    for (unsigned i = 0; i < TOUCH_CONTACTS; i++) {
        if (!contacts[i].active) continue;
        touch_wire_contact_t *w = &wire->contacts[i];
        if (!w->active) {
            unsigned other = 1u - i;
            if (wire->contacts[other].active && wire->contacts[other].id == wire->next_id)
                wire->next_id = (wire->next_id + 1u) & 127u;
            w->id = wire->next_id;
            wire->next_id = (wire->next_id + 1u) & 127u;
            w->serial = contacts[i].serial;
            w->active = true;
        }
        uint16_t xmax = ps5 ? TOUCH_PS5_X_MAX : TOUCH_PS4_X_MAX;
        uint16_t ymax = ps5 ? TOUCH_PS5_Y_MAX : TOUCH_PS4_Y_MAX;
        if (normalized) {
            w->x = scale(contacts[i].x, 0, TOUCH_PS5_X_MAX, xmax);
            w->y = scale(contacts[i].y, 0, TOUCH_PS5_Y_MAX, ymax);
        } else {
            w->x = contacts[i].x < xmax ? contacts[i].x : xmax;
            w->y = contacts[i].y < ymax ? contacts[i].y : ymax;
        }
    }
}
