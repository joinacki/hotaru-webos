/* Main-thread trigger transport; epoch is also safe to read from libchiaki callbacks. */
#ifndef HOTARU_DUALSENSE_H
#define HOTARU_DUALSENSE_H

#include "trigger_report.h"

void dualsense_attach(const char *address);
void dualsense_detach(void);
void dualsense_tick(void);
void dualsense_reset(void);
void dualsense_end_session(void); /* bounded flush when leaving a session */
void dualsense_shutdown(void);
bool dualsense_ready(void);
unsigned dualsense_epoch(void);
void dualsense_effects(const trigger_effects_t *effects, unsigned epoch);

#endif
