/* Use the pinned libchiaki orientation tracker, not a second filter. */
#include "motion_fusion.h"

#ifdef HOTARU_HAVE_LIBCHIAKI
#include <math.h>

void motion_fusion_reset(motion_fusion_t *f) {
    *f = (motion_fusion_t){ 0 };
    chiaki_orientation_tracker_init(&f->tracker);
    chiaki_accel_new_zero_set_inactive(&f->zero, false);
}

static bool sample_valid(const motion_sample_t *s) {
    for (unsigned i = 0; i < 3; i++)
        if (!isfinite(s->accel[i]) || !isfinite(s->gyro[i]) || fabsf(s->accel[i]) > 8.0f ||
            fabsf(s->gyro[i]) > 72.0f) return false;
    return true;
}

static void neutral(ChiakiControllerState *state) {
    state->gyro_x = state->gyro_y = state->gyro_z = 0.0f;
    state->accel_x = state->accel_z = 0.0f;
    state->accel_y = 1.0f;
    state->orient_x = state->orient_y = state->orient_z = 0.0f;
    state->orient_w = 1.0f;
}

void motion_fusion_apply(motion_fusion_t *f, const motion_batch_t *batch, bool recenter, ChiakiControllerState *state) {
    neutral(state);
    if (!batch->valid || batch->count > MOTION_BATCH_MAX) {
        motion_fusion_reset(f);
        return;
    }
    if (!f->valid || f->generation != batch->generation) {
        motion_fusion_reset(f);
        f->generation = batch->generation;
        f->valid = true;
    }
    f->recenter |= recenter;
    for (unsigned i = 0; i < batch->count; i++) {
        const motion_sample_t *s = &batch->samples[i];
        if (!sample_valid(s)) {
            motion_fusion_reset(f);
            return;
        }
        uint32_t delta = s->timestamp_us - f->tracker.timestamp;
        if (f->tracker.sample_index && !delta) continue;
        if (f->tracker.sample_index && delta > MOTION_MAX_GAP_US) {
            chiaki_orientation_tracker_init(&f->tracker);
            chiaki_accel_new_zero_set_inactive(&f->zero, false);
        }
        if (f->recenter) {
            chiaki_orientation_tracker_init(&f->tracker);
            chiaki_accel_new_zero_set_active(&f->zero, s->accel[0], s->accel[1], s->accel[2], false);
            f->recenter = false;
        }
        chiaki_orientation_tracker_update(&f->tracker, s->gyro[0], s->gyro[1], s->gyro[2], s->accel[0],
                                          s->accel[1], s->accel[2], &f->zero, false, s->timestamp_us);
    }
    if (!f->tracker.sample_index) return;
    chiaki_orientation_tracker_apply_to_controller_state(&f->tracker, state);
    if (!isfinite(state->orient_x) || !isfinite(state->orient_y) || !isfinite(state->orient_z) ||
        !isfinite(state->orient_w)) {
        motion_fusion_reset(f);
        neutral(state);
    }
}
#endif
