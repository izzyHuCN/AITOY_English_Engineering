#ifndef M31_MIC_H
#define M31_MIC_H
#include <stdbool.h>
#include <stdint.h>
#include "driver/i2s_std.h"
#include "esp_err.h"

typedef struct {
    i2s_chan_handle_t rx;
    int16_t hist[16];
    int hist_n;
    double pos;
    int64_t t_start_us;
    bool short_control;
#ifdef M31_PCM_AB
    bool keep_uncropped;
    int capture_samples;
    int crop_start;
#endif
} m31_mic_t;

esp_err_t m31_mic_init(m31_mic_t *mic, i2s_chan_handle_t rx);
int m31_mic_capture(m31_mic_t *mic, int16_t *out16k, int max_samples, int max_ms, bool *voiced);
int m31_mic_capture_cancellable(m31_mic_t *mic, int16_t *out16k, int max_samples,
                                int max_ms, bool *voiced, bool (*cancel)(void *),
                                void *user);

#endif
