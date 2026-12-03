#include "motion_sensor.h"

#include <string.h>

#define ALL_AXES ((1u << MOTION_AXES) - 1u)
#define DEG_TO_RAD 0.017453292519943295f

void motion_sensor_reset(motion_sensor_t *s) {
    ++s->generation;
    s->known = 0;
    s->timestamp_seen = s->have_frame = s->dropped = false;
    s->batch = (motion_batch_t){ 0 };
}

bool motion_sensor_configure(motion_sensor_t *s, const int32_t minimum[MOTION_AXES],
                             const int32_t maximum[MOTION_AXES], const int32_t resolution[MOTION_AXES]) {
    motion_sensor_reset(s);
    s->configured = false;
    for (unsigned i = 0; i < MOTION_AXES; i++) {
        /* hid-playstation reports counts/g or counts/degree/sec. Refuse unknown units
         * and implausible ranges rather than divide by zero or forward extreme values. */
        int64_t limit = (int64_t)resolution[i] * (i < 3 ? 8 : 4096);
        if (resolution[i] <= 0 || minimum[i] >= 0 || maximum[i] <= 0 ||
            minimum[i] < -limit || maximum[i] > limit) return false;
    }
    memcpy(s->minimum, minimum, sizeof(s->minimum));
    memcpy(s->maximum, maximum, sizeof(s->maximum));
    memcpy(s->resolution, resolution, sizeof(s->resolution));
    s->configured = true;
    return true;
}

void motion_sensor_axis(motion_sensor_t *s, unsigned axis, int32_t value) {
    if (!s->configured || s->dropped || axis >= MOTION_AXES) return;
    if (value < s->minimum[axis]) value = s->minimum[axis];
    if (value > s->maximum[axis]) value = s->maximum[axis];
    s->raw[axis] = value;
    s->known |= 1u << axis;
}

void motion_sensor_timestamp(motion_sensor_t *s, uint32_t timestamp) {
    if (!s->configured || s->dropped) return;
    s->timestamp = timestamp;
    s->timestamp_seen = true;
}

void motion_sensor_dropped(motion_sensor_t *s) {
    motion_sensor_reset(s);
    s->dropped = true;
}

bool motion_sensor_report(motion_sensor_t *s, uint32_t now) {
    if (s->dropped) {
        s->dropped = false;
        return false; /* caller reseeds axes after this SYN_REPORT */
    }
    if (!s->configured || s->known != ALL_AXES || !s->timestamp_seen) {
        s->timestamp_seen = false;
        return false;
    }
    s->timestamp_seen = false;
    if (s->have_frame) {
        uint32_t delta = s->timestamp - s->last_timestamp;
        if (!delta) return false;
        if (delta > MOTION_MAX_GAP_US || now - s->last_ms > MOTION_STALE_MS ||
            s->batch.count == MOTION_BATCH_MAX) {
            /* No integration over a gap, timestamp rollback or discarded batch. */
            ++s->generation;
            s->batch.count = 0;
        }
    }
    motion_sample_t *sample = &s->batch.samples[s->batch.count++];
    for (unsigned i = 0; i < 3; i++) {
        sample->accel[i] = (float)s->raw[i] / (float)s->resolution[i];
        sample->gyro[i] = DEG_TO_RAD * (float)s->raw[i + 3] / (float)s->resolution[i + 3];
    }
    sample->timestamp_us = s->timestamp;
    s->last_timestamp = s->timestamp;
    s->last_ms = now;
    s->have_frame = true;
    return true;
}

void motion_sensor_take(motion_sensor_t *s, uint32_t now, motion_batch_t *out) {
    if (s->have_frame && now - s->last_ms > MOTION_STALE_MS) motion_sensor_reset(s);
    *out = s->batch;
    out->valid = s->configured && s->have_frame;
    out->generation = s->generation;
    s->batch.count = 0;
}
