#ifndef HOTARU_MOTION_DEVICE_H
#define HOTARU_MOTION_DEVICE_H

#include "motion_sensor.h"

void motion_device_select(int pad_fd, const char *directory);
void motion_device_close(void);
void motion_device_tick(uint32_t now);
void motion_device_take(uint32_t now, motion_batch_t *out);
bool motion_device_ready(void);
void motion_device_flush(void);

#endif
