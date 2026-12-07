#include "m31_mic.h"
#include <math.h>
#include <string.h>
#include "esp_log.h"
#include "esp_timer.h"

#define IN_RATE 24000
#define OUT_RATE 16000
#define FRAMES 240
#define TAPS 16
#define HIST 32

#define READ_TIMEOUT_MS 200
#define WAIT_FOR_SPEECH_MS 5000

static const char *TAG = "m31_mic";
static int16_t g_raw[FRAMES * 2];
static float g_h0[TAPS], g_h1[TAPS];

/* 120 Hz 2nd-order high-pass: kills mains hum harmonics (50/100/150 Hz) and
 * rumble while keeping the 300-3400 Hz speech band untouched. */
#define HPF_HZ 120.0f
#define VAD_FLOOR_MIN 180
#define VAD_FLOOR_MAX 1500
/* Once a phrase has started, keep it while the level is above 60% of the enter
 * threshold: quiet syllables and word gaps must not chop the utterance. */
#define VAD_HOLD_NUM 3
#define VAD_HOLD_DEN 5
static float g_hp_b0, g_hp_b1, g_hp_b2, g_hp_a1, g_hp_a2;
static float g_hp_x1, g_hp_x2, g_hp_y1, g_hp_y2;

static float sincf(float x)
{
    if (fabsf(x) < 1e-6f) return 1.0f;
    return sinf((float)M_PI * x) / ((float)M_PI * x);
}

static void build_filters(void)
{
    const float fc = 0.30f;
    for (int k = 0; k < TAPS; ++k) {
        float w = 0.54f - 0.46f * cosf(2.0f * (float)M_PI * k / (TAPS - 1));
        g_h0[k] = 2.0f * fc * sincf(2.0f * fc * (k - 7.5f)) * w;
        g_h1[k] = 2.0f * fc * sincf(2.0f * fc * (k - 8.0f)) * w;
    }
    float s0 = 0, s1 = 0;
    for (int k = 0; k < TAPS; ++k) { s0 += g_h0[k]; s1 += g_h1[k]; }
    for (int k = 0; k < TAPS; ++k) { g_h0[k] /= s0; g_h1[k] /= s1; }

    const float w0 = 2.0f * (float)M_PI * HPF_HZ / (float)OUT_RATE;
    const float cw = cosf(w0), sw = sinf(w0);
    const float alpha = sw / (2.0f * 0.7071f);
    const float a0 = 1.0f + alpha;
    g_hp_b0 = (1.0f + cw) * 0.5f / a0;
    g_hp_b1 = -(1.0f + cw) / a0;
    g_hp_b2 = g_hp_b0;
    g_hp_a1 = -2.0f * cw / a0;
    g_hp_a2 = (1.0f - alpha) / a0;
}

esp_err_t m31_mic_init(m31_mic_t *mic, i2s_chan_handle_t rx)
{
    if (!mic || !rx) return ESP_ERR_INVALID_ARG;
    memset(mic, 0, sizeof(*mic));
    mic->rx = rx;
    mic->pos = 8.0;
    build_filters();
    return ESP_OK;
}

int m31_mic_capture_cancellable(m31_mic_t *mic, int16_t *out16k, int max_samples,
                                int max_ms, bool *voiced, bool (*cancel)(void *),
                                void *user)
{
    if (voiced) *voiced = false;
#ifdef M31_PCM_AB
    if (mic) {
        mic->capture_samples = 0;
        mic->crop_start = 0;
    }
#endif
    if (!mic || !mic->rx || !out16k || max_samples <= 0 || max_ms <= 0) return 0;
    int16_t hist[HIST];
    int newest = -1;
    int twice_pos = 16;
    const int64_t start = esp_timer_get_time();
    /* Leave time to begin speaking, then end on the trailing silence of a
     * confirmed utterance. Preserve its pre-roll and the first consonant. */
    const int min_voiced = (mic->short_control ? 120 : 250) * OUT_RATE / 1000;
    const int silence_stop = (mic->short_control ? 350 : 600) * OUT_RATE / 1000;
    const int guard_samples = 80 * OUT_RATE / 1000;
    const char *end_reason = "limit";
    const int64_t max_frames = (int64_t)max_ms * OUT_RATE / 1000;
    const int limit = max_frames < max_samples ? (int)max_frames : max_samples;
    const int64_t deadline = start + (int64_t)max_ms * 1000;
    g_hp_x1 = g_hp_x2 = g_hp_y1 = g_hp_y2 = 0.0f;
    int total = 0, silent = 0, voiced_samples = 0, first_voiced = -1, last_voiced = 0;
    int floor_est = -1, vad_threshold = VAD_FLOOR_MIN;
    bool in_voice = false;
    unsigned raw_frames = 0, empty_reads = 0, left_clipped = 0;
    int peak_left = 0, peak_right = 0, max_rms = 0;
    while (total < limit) {
        if (cancel && cancel(user)) {
            ESP_LOGI(TAG, "MIC_ENDPOINT reason=cancel capture_ms=%d", total * 1000 / OUT_RATE);
            return 0;
        }
        const int64_t speech_deadline = start + WAIT_FOR_SPEECH_MS * 1000LL;
        const int64_t stop_at = first_voiced < 0 && speech_deadline < deadline
            ? speech_deadline : deadline;
        const int64_t left_us = stop_at - esp_timer_get_time();
        if (left_us < 1000) {
            end_reason = first_voiced < 0 ? "initial_timeout" : "deadline";
            break;
        }
        const uint32_t left_ms = (uint32_t)(left_us / 1000);
        const uint32_t read_limit = cancel ? 40 : READ_TIMEOUT_MS;
        const uint32_t read_ms = left_ms < read_limit ? left_ms : read_limit;
        size_t got = 0;
        esp_err_t e = i2s_channel_read(mic->rx, g_raw, sizeof(g_raw), &got, read_ms);
        if (e != ESP_OK && e != ESP_ERR_TIMEOUT) {
            ESP_LOGW(TAG, "MIC_READ_FAIL %d", (int)e);
            return 0;
        }
        if (got < sizeof(int16_t) * 2) { ++empty_reads; continue; }
        int frames = (int)(got / (sizeof(int16_t) * 2));
        raw_frames += (unsigned)frames;
        int produced = 0;
        for (int i = 0; i < frames; ++i) {
            const int left = g_raw[2 * i], right = g_raw[2 * i + 1];
            const int abs_left = left < 0 ? -left : left;
            const int abs_right = right < 0 ? -right : right;
            if (abs_left > peak_left) peak_left = abs_left;
            if (abs_right > peak_right) peak_right = abs_right;
            if (abs_left >= 32760) ++left_clipped;
            /* The mono ES8311 ADC is on the measured left I2S slot. */
            const int16_t s = (int16_t)left;
            ++newest;
            hist[newest % HIST] = s;
            while (twice_pos / 2 + 7 <= newest && total + produced < limit) {
                const int base = twice_pos / 2;
                const float *h = (twice_pos & 1) ? g_h1 : g_h0;
                float acc = 0;
                for (int k = 0; k < TAPS; ++k) {
                    const int idx = base - 8 + k;
                    acc += h[k] * (float)hist[idx % HIST];
                }
                const float hv = g_hp_b0 * acc + g_hp_b1 * g_hp_x1 + g_hp_b2 * g_hp_x2
                               - g_hp_a1 * g_hp_y1 - g_hp_a2 * g_hp_y2;
                g_hp_x2 = g_hp_x1; g_hp_x1 = acc;
                g_hp_y2 = g_hp_y1; g_hp_y1 = hv;
                const int32_t v = (int32_t)lrintf(hv);
                out16k[total + produced++] = (int16_t)(v > 32767 ? 32767 : v < -32768 ? -32768 : v);
                twice_pos += 3;  /* 24 kHz -> 16 kHz, 1.5 input samples per output */
            }
        }
        if (produced <= 0) continue;
        double sum = 0;
        for (int i = 0; i < produced; ++i) sum += (double)out16k[total + i] * out16k[total + i];
        int rms = (int)sqrt(sum / produced);
        if (rms > max_rms) max_rms = rms;
        /* Track the latest silence floor (fast down, slow up). */
        if (floor_est < 0) floor_est = rms;
        else if (rms < floor_est) floor_est = (floor_est * 3 + rms) / 4;
        else floor_est += (rms - floor_est) / 512;
        vad_threshold = floor_est * 3;
        if (vad_threshold < VAD_FLOOR_MIN) vad_threshold = VAD_FLOOR_MIN;
        if (vad_threshold > VAD_FLOOR_MAX) vad_threshold = VAD_FLOOR_MAX;
        const int hold_threshold = vad_threshold * VAD_HOLD_NUM / VAD_HOLD_DEN;
        const int compare = in_voice ? hold_threshold : vad_threshold;
        if (total >= guard_samples && rms > compare) {
            if (first_voiced < 0) first_voiced = total;
            last_voiced = total + produced;
            voiced_samples += produced;
            silent = 0;
            in_voice = true;
        } else {
            silent += produced;
            if (silent > 150 * OUT_RATE / 1000) in_voice = false;
        }
        total += produced;
        if (voiced_samples >= min_voiced && silent >= silence_stop) {
            end_reason = "trailing_silence";
            break;
        }
    }
    ESP_LOGI(TAG, "MIC_ENDPOINT reason=%s first_ms=%d last_ms=%d capture_ms=%d voiced_ms=%d",
             end_reason, first_voiced < 0 ? -1 : first_voiced * 1000 / OUT_RATE,
             last_voiced * 1000 / OUT_RATE, total * 1000 / OUT_RATE,
             voiced_samples * 1000 / OUT_RATE);
    ESP_LOGI(TAG, "MIC_LEVELS raw_frames=%u empty_reads=%u peak_l=%d peak_r=%d max_rms=%d voiced_samples=%d clipped_l=%u floor=%d threshold=%d",
             raw_frames, empty_reads, peak_left, peak_right, max_rms, voiced_samples, left_clipped,
             floor_est < 0 ? 0 : floor_est, vad_threshold);
#ifdef M31_PCM_AB
    mic->capture_samples = total;
#endif
    if (voiced_samples < min_voiced) {
#ifdef M31_MIC_DUMP
        /* Diagnostic build: keep the audio so the developer can hear and
         * measure exactly what the microphone delivered, even when the VAD
         * decided it was silence. */
        ESP_LOGW(TAG, "MIC_VAD_REJECT samples=%d floor=%d threshold=%d kept=1",
                 total, floor_est < 0 ? 0 : floor_est, vad_threshold);
        if (total <= 0) return 0;
        if (voiced) *voiced = true;
        if (total > max_samples) total = max_samples;
        ESP_LOGI(TAG, "MIC_CAPTURE samples=%d ms=%d voiced_ms=%d first=%d",
                 total, total * 1000 / OUT_RATE, voiced_samples * 1000 / OUT_RATE, first_voiced);
        return total;
#else
        return 0;
#endif
    }
    if (voiced) *voiced = true;
    const int lead_keep = 300 * OUT_RATE / 1000;
    const int start_sample = first_voiced > lead_keep ? first_voiced - lead_keep : 0;
    const int tail_limit = OUT_RATE / 4;
    const int end_sample = total - last_voiced > tail_limit ? last_voiced + tail_limit : total;
    total = end_sample - start_sample;
    bool move_crop = start_sample > 0;
#ifdef M31_PCM_AB
    mic->crop_start = start_sample;
    move_crop = move_crop && !mic->keep_uncropped;
#endif
    if (move_crop) memmove(out16k, out16k + start_sample, (size_t)total * sizeof(*out16k));
    if (total > max_samples) total = max_samples;
    ESP_LOGI(TAG, "MIC_CAPTURE samples=%d ms=%d voiced_ms=%d first=%d", total, total * 1000 / OUT_RATE, voiced_samples * 1000 / OUT_RATE, first_voiced);
    return total;
}

int m31_mic_capture(m31_mic_t *mic, int16_t *out16k, int max_samples, int max_ms, bool *voiced)
{
    return m31_mic_capture_cancellable(mic, out16k, max_samples, max_ms, voiced, NULL, NULL);
}
