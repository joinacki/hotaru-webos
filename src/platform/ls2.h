/* Private main-thread LS2 client. One control request or a bounded window of PCM requests. */
#ifndef HOTARU_LS2_H
#define HOTARU_LS2_H

#include <stdbool.h>
#include <stdint.h>

typedef enum { LS2_IDLE, LS2_PENDING, LS2_OK, LS2_FAILED } ls2_result_t;

bool ls2_open(void);
bool ls2_send_trigger_report(const char *address, const uint8_t report[78]);
bool ls2_send_haptic_report(const char *address, const uint8_t report[142]);
/* Active PCM only: no retry, two outstanding calls maximum. Control/silence
 * must wait for the PCM window to drain. All functions are main-thread only. */
#define LS2_PCM_WINDOW 2
typedef struct {
    unsigned acked, failed, max_rtt_ms;
} ls2_pcm_stats_t;
bool ls2_pcm_healthy(void);
bool ls2_pcm_available(void);
unsigned ls2_pcm_pending(void);
bool ls2_send_pcm(const char *address, const uint8_t report[142]);
ls2_pcm_stats_t ls2_pcm_take_stats(void);
ls2_result_t ls2_poll(void);
void ls2_close(void);

#endif
