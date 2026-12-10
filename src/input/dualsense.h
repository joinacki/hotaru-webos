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
/* Main-thread session negotiation; independent of the acknowledged local reset. */
bool dualsense_negotiate(bool ps5, bool pad_online);
unsigned dualsense_epoch(void);
/* Main-thread user/session gate and libchiaki callback (bounded, thread-safe). */
void dualsense_haptics_enable(bool on);
bool dualsense_haptics_active(void);
void dualsense_haptics_frame(const uint8_t *pcm, size_t size);
void dualsense_indicators_enable(bool on);
void dualsense_indicators(const indicator_state_t *state, unsigned epoch);
bool dualsense_indicators_ready(void);
void dualsense_effects(const trigger_effects_t *effects, unsigned epoch);

#endif
