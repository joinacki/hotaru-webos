/* Calibrated six-axis evdev samples, bounded handoff to the session. */
#ifndef HOTARU_MOTION_SENSOR_H
#define HOTARU_MOTION_SENSOR_H

#include <stdbool.h>
#include <stdint.h>

#define MOTION_AXES       6
#define MOTION_BATCH_MAX  32
#define MOTION_STALE_MS   150u
#define MOTION_MAX_GAP_US 100000u

typedef struct {
    float accel[3], gyro[3]; /* g, radians/sec */
    uint32_t timestamp_us;
} motion_sample_t;

typedef struct {
    bool valid;
    uint32_t generation;
    unsigned count;
    motion_sample_t samples[MOTION_BATCH_MAX];
} motion_batch_t;

typedef struct {
    int32_t raw[MOTION_AXES], resolution[MOTION_AXES], minimum[MOTION_AXES], maximum[MOTION_AXES];
    uint32_t generation, timestamp, last_timestamp, last_ms;
    unsigned known;
    bool configured, timestamp_seen, have_frame, dropped;
    motion_batch_t batch;
} motion_sensor_t;

/* A sensor reset invalidates the stream but preserves configured axis ranges. */
void motion_sensor_reset(motion_sensor_t *s);
bool motion_sensor_configure(motion_sensor_t *s, const int32_t minimum[MOTION_AXES], const int32_t maximum[MOTION_AXES],
                             const int32_t resolution[MOTION_AXES]);
void motion_sensor_axis(motion_sensor_t *s, unsigned axis, int32_t value);
void motion_sensor_timestamp(motion_sensor_t *s, uint32_t timestamp);
void motion_sensor_dropped(motion_sensor_t *s);
bool motion_sensor_report(motion_sensor_t *s, uint32_t now);
void motion_sensor_take(motion_sensor_t *s, uint32_t now, motion_batch_t *out);

#endif
