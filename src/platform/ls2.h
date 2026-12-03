/* Private main-thread LS2 client. At most one outstanding HID request. */
#ifndef HOTARU_LS2_H
#define HOTARU_LS2_H

#include <stdbool.h>
#include <stdint.h>

typedef enum { LS2_IDLE, LS2_PENDING, LS2_OK, LS2_FAILED } ls2_result_t;

bool ls2_open(void);
bool ls2_send_trigger_report(const char *address, const uint8_t report[78]);
bool ls2_send_haptic_report(const char *address, const uint8_t report[142]);
ls2_result_t ls2_poll(void);
void ls2_close(void);

#endif
