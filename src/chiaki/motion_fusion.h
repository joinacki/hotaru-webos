#ifndef HOTARU_MOTION_FUSION_H
#define HOTARU_MOTION_FUSION_H

#ifdef HOTARU_HAVE_LIBCHIAKI
#include <chiaki/orientation.h>

#include "../input/motion_sensor.h"

typedef struct {
    ChiakiOrientationTracker tracker;
    ChiakiAccelNewZero zero;
    uint32_t generation;
    bool valid, recenter;
} motion_fusion_t;

void motion_fusion_reset(motion_fusion_t *f);
void motion_fusion_apply(motion_fusion_t *f, const motion_batch_t *batch, bool recenter, ChiakiControllerState *state);
#endif
#endif
