/* Optional separate hid-playstation touchpad sibling. Main thread only. */
#ifndef HOTARU_TOUCHPAD_DEVICE_H
#define HOTARU_TOUCHPAD_DEVICE_H

#include "touchpad.h"

void touchpad_device_select(int pad_fd, const char *directory);
void touchpad_device_close(void);
void touchpad_device_tick(uint32_t now);
bool touchpad_device_ready(void);
const touchpad_state_t *touchpad_device_state(void);

#endif
