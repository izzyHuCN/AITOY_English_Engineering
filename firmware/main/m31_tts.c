#include "m31_tts.h"
#include "m31_pron.h"
#include "nano_lex_g2p.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include <ctype.h>
#include "m31_media.h"
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nano_front.h"
#include "nano_dsp.h"

/* Heart-Nano 104k voice: task-6 int8 front end + task-7 harmonic/noise DSP.
 * Replaces the legacy e12nano snt_nano backend.  The old implementation is
 * kept as m31_tts_e12.c.bak for rollback, not compiled. */

extern const uint8_t front_q8_start[] asm("_binary_front_q8_bin_start");
extern const uint8_t front_q8_end[]   asm("_binary_front_q8_bin_end");
extern const uint8_t dsp_weights_start[] asm("_binary_dsp_weights_bin_start");
extern const uint8_t dsp_weights_end[]   asm("_binary_dsp_weights_bin_end");

static const char *TAG = "m31_tts";
#define FRONT_BYTES 75504
#define FRONT_TOKENS 256
#define MAX_IDS 256
#define MAX_CHUNKS 32
#define CARD_JSON "/sdcard/common/system/compiled_responses.json"
#define VOICE_SEED 2236265385529901705ULL
#define VOICE_GAIN_DB 12.0f
#define KNEE_DBFS (-7.0f)
#define CEIL_DBFS (-5.0f)

typedef struct {
    const uint8_t *base;
    size_t size;
    uint32_t count;
    const uint8_t *entries;
    const char *pool;
} extra_t;

typedef struct {
    int count;
    int32_t ids[MAX_IDS];
    int pause_ms;
} chunk_t;

typedef struct {
    int frames;
    int samples;
    int64_t elapsed_us;
    size_t front_arena;
    size_t dsp_arena;
} voice_stats_t;

static extra_t g_extra;
static nano_front_t g_front;
static nano_dsp_t g_dsp;
static void *g_front_arena;
static void *g_dsp_arena;
#ifdef M31_R8_CTRL_BENCH
static float *g_ctrl_bench_weights;

bool m31_tts_set_ctrl_bench(bool enabled)
{
    g_dsp.ctrl_fast_weights = enabled ? g_ctrl_bench_weights : NULL;
    return g_dsp.ctrl_fast_weights != NULL;
}
#endif
static const void *g_dsp_weights;
static voice_stats_t g_last;
static m31_tts_cancel_cb g_cancel_cb;
static void *g_cancel_user;

void m31_tts_set_cancel_cb(m31_tts_cancel_cb cb, void *user)
{
    g_cancel_cb = cb;
    g_cancel_user = user;
}

static bool tts_cancelled(void)
{
    return g_cancel_cb && g_cancel_cb(g_cancel_user);
}

static bool tts_progress(void *user)
{
    (void)user;
    if (tts_cancelled()) return false;
    /* CONFIG_FREERTOS_HZ is 100, so pdMS_TO_TICKS(1) is 0 and vTaskDelay(0)
     * does not yield. Use one real tick so IDLE0 can feed the task watchdog. */
    vTaskDelay(1);
    return true;
}

static uint16_t le16(const void *p) { const uint8_t *b = p; return (uint16_t)(b[0] | (b[1] << 8)); }
static uint32_t le32(const void *p) { const uint8_t *b = p; return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24); }

bool m31_tts_init(const void *extra_table, size_t extra_size)
{
    const size_t fbytes = nano_front_arena_bytes(FRONT_TOKENS);
    const size_t dbytes = nano_dsp_arena_bytes();
    g_front_arena = heap_caps_aligned_alloc(16, fbytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!g_front_arena) {
        ESP_LOGE(TAG, "FRONT_ARENA_FAIL bytes=%zu", fbytes);
        return false;
    }
    g_dsp_arena = heap_caps_aligned_alloc(16, dbytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!g_dsp_arena) {
        ESP_LOGE(TAG, "DSP_ARENA_FAIL bytes=%zu", dbytes);
        return false;
    }
    int rc = nano_front_init(front_q8_start, (size_t)(front_q8_end - front_q8_start),
                             &g_front, g_front_arena, fbytes);
    if (rc != NANO_FRONT_OK) {
        ESP_LOGE(TAG, "FRONT_INIT_FAIL rc=%d blob=%u", rc,
                 (unsigned)(front_q8_end - front_q8_start));
        return false;
    }
    g_dsp_weights = dsp_weights_start;
    if (((uintptr_t)dsp_weights_start & 3u) != 0) {
        void *copy = heap_caps_malloc(NANO_DSP_WEIGHTS_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!copy) {
            ESP_LOGE(TAG, "DSP_WEIGHTS_ALIGN_COPY_FAIL");
            return false;
        }
        memcpy(copy, dsp_weights_start, NANO_DSP_WEIGHTS_BYTES);
        g_dsp_weights = copy;
        ESP_LOGW(TAG, "DSP_WEIGHTS_REALIGNED");
    }
    rc = nano_dsp_init(g_dsp_weights, NANO_DSP_WEIGHTS_BYTES,
                       g_dsp_arena, dbytes, &g_dsp);
    if (rc != NANO_DSP_OK) {
        ESP_LOGE(TAG, "DSP_INIT_FAIL rc=%d blob=%u", rc,
                 (unsigned)(dsp_weights_end - dsp_weights_start));
        return false;
    }
    nano_dsp_set_phase_per_frame(1);
    nano_dsp_set_transpose(1);
    /* Reserve one reusable staging area only if the audio/ASR heap has room. */
    const size_t fast_bytes = nano_dsp_ctrl_fast_weight_bytes();
    if (heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) >=
        fast_bytes + 160 * 1024) {
        g_dsp.ctrl_fast_weights = heap_caps_aligned_alloc(
            16, fast_bytes, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    }
    ESP_LOGI(TAG, "DSP_CTRL_FAST bytes=%zu", g_dsp.ctrl_fast_weights ? fast_bytes : 0);
#ifdef M31_R8_CTRL_BENCH
    g_ctrl_bench_weights = g_dsp.ctrl_fast_weights;
#endif
    nano_dsp_set_progress(&g_dsp, tts_progress, NULL, 32);
    ESP_LOGI(TAG, "VOICE heartnano front=%u dsp=%u front_arena=%zu dsp_arena=%zu",
             (unsigned)(front_q8_end - front_q8_start),
             (unsigned)NANO_DSP_WEIGHTS_BYTES, fbytes, dbytes);

    memset(&g_extra, 0, sizeof(g_extra));
    if (extra_table && extra_size >= 12 && memcmp(extra_table, "M31TTS01", 8) == 0) {
        g_extra.base = extra_table;
        g_extra.size = extra_size;
        g_extra.count = le32((const uint8_t *)extra_table + 8);
        g_extra.entries = (const uint8_t *)extra_table + 12;
        /* entries is already past the 12-byte file header, so offsets into
         * it start at 0 and the valid limit is extra_size - 12. */
        const size_t limit = extra_size - 12;
        size_t off = 0;
        for (uint32_t i = 0; i < g_extra.count; ++i) {
            if (off + 2 > limit) { g_extra.count = 0; break; }
            uint16_t kl = le16(g_extra.entries + off); off += 2;
            if (off + kl + 2 > limit) { g_extra.count = 0; break; }
            off += kl;
            uint16_t cc = le16(g_extra.entries + off); off += 2;
            for (uint16_t c = 0; c < cc; ++c) {
                if (off + 2 > limit) { g_extra.count = 0; break; }
                uint16_t n = le16(g_extra.entries + off); off += 2;
                if (off + (size_t)n * 2 + 2 > limit) { g_extra.count = 0; break; }
                off += (size_t)n * 2 + 2;
            }
        }
        g_extra.pool = (const char *)g_extra.entries + off;
        ESP_LOGI(TAG, "EXTRA entries=%" PRIu32 " bytes=%zu", g_extra.count, extra_size);
    }
    return true;
}

static bool extra_find(const char *key, chunk_t *chunks, int *nchunks)
{
    if (!g_extra.count || !key) return false;
    size_t off = 0;
    for (uint32_t i = 0; i < g_extra.count; ++i) {
        uint16_t kl = le16(g_extra.entries + off); off += 2;
        const char *k = (const char *)(g_extra.entries + off); off += kl;
        uint16_t cc = le16(g_extra.entries + off); off += 2;
        bool hit = (strlen(key) == kl && memcmp(key, k, kl) == 0);
        int out = 0;
        for (uint16_t c = 0; c < cc; ++c) {
            uint16_t n = le16(g_extra.entries + off); off += 2;
            const uint8_t *ids = g_extra.entries + off; off += (size_t)n * 2;
            uint16_t pause = le16(g_extra.entries + off); off += 2;
            if (hit) {
                if (out >= MAX_CHUNKS || n > MAX_IDS) return false;
                chunks[out].count = n;
                for (uint16_t j = 0; j < n; ++j) chunks[out].ids[j] = (int32_t)le16(ids + (size_t)j * 2);
                chunks[out].pause_ms = pause;
                ++out;
            }
        }
        if (hit) { *nchunks = out; return out > 0; }
    }
    return false;
}

static bool json_find(const char *key, chunk_t *chunks, int *nchunks)
{
    FILE *f = fopen(CARD_JSON, "rb");
    if (!f) return false;
    fseek(f, 0, SEEK_END);
    long size = ftell(f);
    if (size <= 0 || size > 4 * 1024 * 1024) { fclose(f); return false; }
    rewind(f);
    char *buf = heap_caps_malloc((size_t)size + 1, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!buf) { fclose(f); return false; }
    size_t got = fread(buf, 1, (size_t)size, f);
    fclose(f);
    buf[got] = 0;
    char needle[320];
    snprintf(needle, sizeof(needle), "\"%s\"", key);
    char *p = strstr(buf, needle);
    if (!p) {
        heap_caps_free(buf);
        return false;
    }
    p = strchr(p + strlen(needle), ':');
    if (!p) { heap_caps_free(buf); return false; }
    p = strchr(p, '[');
    if (!p) { heap_caps_free(buf); return false; }
    int out = 0;
    while (out < MAX_CHUNKS) {
        char *ids = strstr(p, "\"phoneme_ids\"");
        if (!ids) break;
        ids = strchr(ids, '[');
        if (!ids) break;
        char *first = ids + 1;
        char *end = NULL;
        long v = strtol(first, &end, 10);
        int n = 0;
        bool ok = (end != first);
        while (ok) {
            if (v < 0 || v >= NF_VOCAB || n >= MAX_IDS) { ok = false; break; }
            chunks[out].ids[n++] = (int32_t)v;
            if (*end == ']') break;
            v = strtol(end + 1, &end, 10);
            if (end == ids + 1 || *end == 0) { ok = false; break; }
        }
        if (!ok || n == 0 || !end) break;
        chunks[out].count = n;
        int pause = 100;
        char *pm = strstr(end, "\"pause_ms\"");
        if (pm) {
            pm = strchr(pm, ':');
            if (pm) pause = (int)strtol(pm + 1, NULL, 10);
        }
        chunks[out].pause_ms = pause;
        ++out;
        p = end + 1;
        char *next = strstr(p, "{\"text\"");
        char *close = strstr(p, "]");
        if (!next || (close && next > close)) break;
        p = next;
    }
    heap_caps_free(buf);
    *nchunks = out;
    return out > 0;
}

static int emit_silence(int samples, m31_pcm_cb cb, void *user)
{
    static const int16_t zeros[240] = {0};
    while (samples > 0) {
        int n = samples > 240 ? 240 : samples;
        if (cb(zeros, (size_t)n, user)) return 1;
        samples -= n;
    }
    return 0;
}

static int emit_float_pcm(const float *pcm, int samples, m31_pcm_cb cb, void *user)
{
    const float gain = powf(10.0f, VOICE_GAIN_DB / 20.0f);
    const float knee = powf(10.0f, KNEE_DBFS / 20.0f);
    const float ceiling = powf(10.0f, CEIL_DBFS / 20.0f);
    int16_t out[240];
    int at = 0;
    while (at < samples) {
        int n = samples - at > 240 ? 240 : samples - at;
        for (int i = 0; i < n; ++i) {
            float s = pcm[at + i] * gain;
            float m = fabsf(s);
            if (m > knee) m = knee + (ceiling - knee) * tanhf((m - knee) / (ceiling - knee));
            out[i] = (int16_t)lrintf(copysignf(m * 32767.0f, s));
        }
        if (cb(out, (size_t)n, user)) return 1;
        at += n;
    }
    return 0;
}

typedef struct {
    float *pcm;
    size_t capacity;
    size_t count;
    int64_t first_us;
} stream_ctx_t;

static int stream_emit(const float *pcm, int samples, void *user)
{
    stream_ctx_t *s = (stream_ctx_t *)user;
    if (samples < 0 || (size_t)samples > s->capacity - s->count || tts_cancelled()) return 1;
    if (s->first_us == 0) s->first_us = esp_timer_get_time();
    memcpy(s->pcm + s->count, pcm, (size_t)samples * sizeof(*pcm));
    s->count += (size_t)samples;
    return 0;
}

bool m31_tts_prepare_ids(const int32_t *ids, int count, m31_tts_prepared_t *prepared)
{
    if (!prepared) return false;
    *prepared = (m31_tts_prepared_t){0};
    if (!ids || count < 1 || count > MAX_IDS) return false;
    if (tts_cancelled()) {
        ESP_LOGI(TAG, "TTS_CANCEL stage=pre ids=%d", count);
        return false;
    }
    int durations[MAX_IDS];
    int frames = 0;
    const int64_t t_dur0 = esp_timer_get_time();
    int rc = nano_front_durations(&g_front, ids, count, durations);
    const int64_t t_dur1 = esp_timer_get_time();
    if (rc != NANO_FRONT_OK) {
        ESP_LOGE(TAG, "FRONT_DUR_FAIL rc=%d ids=%d", rc, count);
        return false;
    }
    for (int i = 0; i < count; ++i) frames += durations[i];
    if (frames < 2 || frames > NANO_DSP_MAX_T) {
        ESP_LOGE(TAG, "FRONT_FRAMES_BAD frames=%d ids=%d", frames, count);
        return false;
    }
    if (tts_cancelled()) {
        ESP_LOGI(TAG, "TTS_CANCEL stage=after_dur ids=%d frames=%d", count, frames);
        return false;
    }
    const size_t mel_bytes = (size_t)frames * NANO_DSP_MEL_BINS * sizeof(float);
    float *mel = heap_caps_malloc(mel_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!mel) {
        ESP_LOGE(TAG, "VOICE_BUF_FAIL mel=%zu", mel_bytes);
        return false;
    }
    int got = 0;
    const int64_t t_mel0 = esp_timer_get_time();
    rc = nano_front_mel_with_durations(&g_front, ids, count, durations, mel, frames, &got);
    const int64_t t_mel1 = esp_timer_get_time();
    if (rc != NANO_FRONT_OK || got != frames) {
        ESP_LOGE(TAG, "FRONT_MEL_FAIL rc=%d got=%d want=%d", rc, got, frames);
        heap_caps_free(mel);
        return false;
    }
    if (tts_cancelled()) {
        ESP_LOGI(TAG, "TTS_CANCEL stage=after_mel ids=%d frames=%d", count, frames);
        heap_caps_free(mel);
        return false;
    }
    *prepared = (m31_tts_prepared_t){
        .mel = mel, .frames = frames, .ids = count,
        .duration_us = t_dur1 - t_dur0, .mel_us = t_mel1 - t_mel0,
    };
    return true;
}

void m31_tts_release_prepared(m31_tts_prepared_t *prepared)
{
    if (!prepared) return;
    heap_caps_free(prepared->mel);
    *prepared = (m31_tts_prepared_t){0};
}

typedef struct {
    m31_pcm_cb cb;
    void *user;
    size_t count;
} pcm_stream_t;

static int send_stream_pcm(const float *pcm, int samples, void *user)
{
    pcm_stream_t *out = user;
    if (tts_cancelled() || emit_float_pcm(pcm, samples, out->cb, out->user)) return 1;
    out->count += (size_t)samples;
    return 0;
}

bool m31_tts_stream_prepared(const m31_tts_prepared_t *prepared, int pause_ms,
                             m31_pcm_cb cb, void *user)
{
    if (!prepared || !prepared->mel || !cb || tts_cancelled()) return false;
    pcm_stream_t out = {.cb = cb, .user = user};
    const int rc = nano_dsp_render_stream(&g_dsp, prepared->mel, prepared->frames,
                                         VOICE_SEED, send_stream_pcm, &out);
    if (rc != NANO_DSP_OK || out.count != nano_dsp_required_samples(prepared->frames))
        return false;
    return pause_ms <= 0 || !emit_silence(pause_ms * (NANO_DSP_SR / 1000), cb, user);
}

bool m31_tts_speak_prepared(const m31_tts_prepared_t *prepared, int pause_ms,
                            m31_pcm_cb cb, void *user)
{
    if (!prepared || !prepared->mel || !cb || tts_cancelled()) return false;
    const int frames = prepared->frames;
    const int count = prepared->ids;
    const int samples = (int)nano_dsp_required_samples(frames);
    const int64_t t0 = esp_timer_get_time();
    int rc;
    float *segment_pcm;
    /* The current board cannot generate consecutive hops at playback speed.
     * Hold a complete text segment so playback cannot break inside a word. */
    segment_pcm = heap_caps_malloc((size_t)samples * sizeof(*segment_pcm),
                                  MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!segment_pcm) {
        ESP_LOGE(TAG, "VOICE_PCM_ALLOC_FAIL samples=%d", samples);
        rc = -1;
        goto done;
    }
    stream_ctx_t sc = { .pcm = segment_pcm, .capacity = (size_t)samples };
    const int64_t t_dsp0 = esp_timer_get_time();
    rc = nano_dsp_render_stream(&g_dsp, prepared->mel, frames, VOICE_SEED, stream_emit, &sc);
    const int64_t t_dsp1 = esp_timer_get_time();
    if (rc == NANO_DSP_ERR_CANCEL) {
        ESP_LOGI(TAG, "TTS_CANCEL stage=dsp ids=%d frames=%d dsp_ms=%lld",
                 count, frames, (long long)((t_dsp1 - t_dsp0) / 1000));
        rc = -1;
        goto done;
    }
    if (rc != NANO_DSP_OK || sc.count != (size_t)samples) {
        ESP_LOGE(TAG, "DSP_RENDER_FAIL rc=%d T=%d samples=%d", rc, frames, samples);
        rc = -1;
        goto done;
    }
    {
        nano_dsp_profile_t pf;
        nano_dsp_profile_get(&g_dsp, &pf);
        ESP_LOGI(TAG, "DSP_PROFILE ids=%d ctrl_ms=%lld ct_in_ms=%lld ct_blk_ms=%lld ct_head_ms=%lld params_ms=%lld pm_mpm_ms=%lld pm_harm_ms=%lld pm_nim_ms=%lld build_ms=%lld noise_ms=%lld ola_ms=%lld audio_ms=%lld",
                 count, (long long)(pf.controls_us / 1000),
                 (long long)(pf.ctrl_in_us / 1000), (long long)(pf.ctrl_blk_us / 1000),
                 (long long)(pf.ctrl_head_us / 1000), (long long)(pf.params_us / 1000),
                 (long long)(pf.params_mpm_us / 1000), (long long)(pf.params_harm_us / 1000),
                 (long long)(pf.params_nim_us / 1000),
                 (long long)(pf.build_us / 1000), (long long)(pf.noise_us / 1000),
                 (long long)(pf.emit_us / 1000), (long long)(pf.audio_us / 1000));
    }
    ESP_LOGI(TAG, "TTS_SEGMENT_BUFFERED samples=%d generate_first_ms=%lld",
             samples, (long long)(sc.first_us ? (sc.first_us - t0) / 1000 : -1));
    if (tts_cancelled() || emit_float_pcm(segment_pcm, samples, cb, user)) {
        ESP_LOGI(TAG, "TTS_CANCEL stage=output ids=%d", count);
        rc = -1;
        goto done;
    }
    const int64_t t_pcm_end = esp_timer_get_time();
    if (pause_ms > 0 && emit_silence(pause_ms * (NANO_DSP_SR / 1000), cb, user)) {
        ESP_LOGI(TAG, "TTS_CANCEL stage=pause ids=%d", count);
        rc = -1;
        goto done;
    }
    const int64_t t_emit1 = esp_timer_get_time();
    const int64_t play_us = t_pcm_end - t_dsp1;
    g_last.frames = frames;
    g_last.samples = samples;
    g_last.elapsed_us = t_emit1 - t0;
    g_last.front_arena = nano_front_arena_bytes(FRONT_TOKENS);
    g_last.dsp_arena = nano_dsp_arena_bytes();
    ESP_LOGI(TAG, "TTS_SEG ids=%d frames=%d samples=%d dur_ms=%lld mel_ms=%lld dsp_ms=%lld emit_ms=%lld first_pcm_ms=%lld synth_ms=%lld play_ms=%lld total_ms=%lld",
             count, frames, samples,
             (long long)(prepared->duration_us / 1000),
             (long long)(prepared->mel_us / 1000),
             (long long)((t_dsp1 - t_dsp0) / 1000),
             (long long)((t_emit1 - t_dsp1) / 1000),
             (long long)((t_dsp1 - t0) / 1000),
             (long long)((t_dsp1 - t_dsp0) / 1000),
             (long long)(play_us / 1000),
             (long long)((t_emit1 - t0) / 1000));
    rc = 0;

done:
    heap_caps_free(segment_pcm);
    return rc == 0;
}

bool m31_tts_speak_ids(const int32_t *ids, int count, int pause_ms, m31_pcm_cb cb, void *user)
{
    m31_tts_prepared_t prepared;
    if (!cb || !m31_tts_prepare_ids(ids, count, &prepared)) return false;
    const bool ok = m31_tts_speak_prepared(&prepared, pause_ms, cb, user);
    m31_tts_release_prepared(&prepared);
    return ok;
}

static bool g_text_missing;
static SemaphoreHandle_t g_pronunciation_lock;
static void *g_pronunciation_workspace;
void m31_g2p_use_workspace(void *workspace);

static bool pronounce_text(const char *text, chunk_t *chunks, int *nchunks)
{
    if (!g_pronunciation_lock || strlen(text) > 1023) return false;
    xSemaphoreTake(g_pronunciation_lock, portMAX_DELAY);
    bool ok = true;
    int count = 0;
    const char *start = text;
    while (*start && ok) {
        while (isspace((unsigned char)*start)) ++start;
        if (!*start) break;
        if (count == MAX_CHUNKS) { ok = false; break; }
        const char *bounds[8];
        size_t words = 0;
        const char *end = start;
        while (*end && words < 8) {
            while (*end && !isspace((unsigned char)*end)) ++end;
            bounds[words++] = end;
            if (end > start && (end[-1] == '.' || end[-1] == '?' || end[-1] == '!')) break;
            while (isspace((unsigned char)*end)) ++end;
        }
        ok = false;
        while (words) {
            end = bounds[words - 1];
            const size_t length = (size_t)(end - start);
            char phrase[160];
            if (length < sizeof(phrase)) {
                memcpy(phrase, start, length);
                phrase[length] = '\0';
                const int n = m31_pron_text_to_ids(phrase, chunks[count].ids, 60);
                if (n > 2) {
                    chunks[count].count = n;
                    chunks[count].pause_ms = end[-1] == '.' || end[-1] == '?' || end[-1] == '!' ? 90 : 35;
                    ++count;
                    start = end;
                    ok = true;
                    break;
                }
            }
            --words;
        }
    }
    xSemaphoreGive(g_pronunciation_lock);
    if (!ok || !count) return false;
    *nchunks = count;
    ESP_LOGI(TAG, "TTS_RUNTIME_G2P chunks=%d", count);
    return true;
}

bool m31_tts_enable_runtime_pronunciation(void)
{
    g_pronunciation_workspace = heap_caps_calloc(1, nano_lex_g2p_workspace_bytes(),
                                                MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!g_pronunciation_workspace) return false;
    g_pronunciation_lock = xSemaphoreCreateMutex();
    if (!g_pronunciation_lock) {
        heap_caps_free(g_pronunciation_workspace);
        g_pronunciation_workspace = NULL;
        return false;
    }
    m31_g2p_use_workspace(g_pronunciation_workspace);
    return true;
}

bool m31_tts_text_missing(void)
{
    return g_text_missing;
}

static bool chunks_have_names(const char *text, const chunk_t *chunks, int count)
{
    int santa = 0, claus = 0;
    for (int i = 0; i < count; ++i) {
        santa += m31_pron_ids_name_count(chunks[i].ids, chunks[i].count, false);
        claus += m31_pron_ids_name_count(chunks[i].ids, chunks[i].count, true);
    }
    return santa == m31_pron_name_count(text, false) &&
           claus == m31_pron_name_count(text, true);
}

bool m31_tts_visit_chunks(const char *text, m31_tts_chunk_cb cb, void *user)
{
    if (!text || !*text || !cb) return false;
    g_text_missing = false;
    chunk_t *chunks = heap_caps_malloc(sizeof(*chunks) * MAX_CHUNKS,
                                       MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!chunks) return false;
    int n = 0;
    bool exact = extra_find(text, chunks, &n);
    if (exact && m31_pron_has_names(text)) {
        exact = chunks_have_names(text, chunks, n);
        if (!exact) ESP_LOGW(TAG, "TTS_NAME_EXACT_REBUILD");
    }
    if (!exact) {
        char with_dot[300];
        snprintf(with_dot, sizeof(with_dot), "%s%s", text, text[strlen(text)-1] == '.' ? "" : ".");
        if (!pronounce_text(text, chunks, &n) &&
            !json_find(text, chunks, &n) && !json_find(with_dot, chunks, &n)) {
            ESP_LOGW(TAG, "MISSING_TEXT %s", text);
            g_text_missing = true;
            heap_caps_free(chunks);
            return false;
        }
    }
    if (m31_pron_has_names(text) && !chunks_have_names(text, chunks, n)) {
        ESP_LOGW(TAG, "TTS_NAME_MISSING text=%.40s", text);
        g_text_missing = true;
        heap_caps_free(chunks);
        return false;
    }
    ESP_LOGI(TAG, "TTS_TEXT chunks=%d text=%.40s", n, text);
    if (n == 2 && (!strcmp(text, "Hello! I am ready to chat.") ||
                   !strcmp(text, "Goodbye. See you next time."))) {
        const chunk_t *a = &chunks[0], *b = &chunks[1];
        if (a->count >= 2 && b->count >= 2 && a->count + b->count - 1 <= MAX_IDS &&
            a->ids[0] == 1 && a->ids[a->count - 1] == 2 &&
            b->ids[0] == 1 && b->ids[b->count - 1] == 2) {
            int32_t joined[MAX_IDS];
            memcpy(joined, a->ids, (size_t)(a->count - 1) * sizeof(*joined));
            joined[a->count - 1] = 3;  /* word boundary, with one BOS/EOS pair */
            memcpy(joined + a->count, b->ids + 1, (size_t)(b->count - 1) * sizeof(*joined));
            ESP_LOGI(TAG, "TTS_NOTICE_JOIN ids=%d", a->count + b->count - 1);
            const int pause = b->pause_ms;
            const int count = a->count + b->count - 1;
            heap_caps_free(chunks);
            return cb(joined, count, pause, user);
        }
    }
    for (int i = 0; i < n; ++i) {
        ESP_LOGI(TAG, "TTS_CHUNK index=%d of=%d ids=%d", i, n, chunks[i].count);
        if (!cb(chunks[i].ids, chunks[i].count, chunks[i].pause_ms, user)) {
            ESP_LOGW(TAG, "TTS_CHUNK_STOP index=%d of=%d", i, n);
            heap_caps_free(chunks);
            return false;
        }
    }
    heap_caps_free(chunks);
    return true;
}

static bool speak_chunk(const int32_t *ids, int count, int pause_ms, void *user)
{
    pcm_stream_t *out = user;
    return m31_tts_speak_ids(ids, count, pause_ms, out->cb, out->user);
}

bool m31_tts_speak_text(const char *text, m31_pcm_cb cb, void *user)
{
    pcm_stream_t out = {.cb = cb, .user = user};
    return cb && m31_tts_visit_chunks(text, speak_chunk, &out);
}

void m31_tts_log_stats(void)
{
    ESP_LOGI(TAG, "TTS_STATS frames=%d samples=%d elapsed_us=%" PRId64 " front_arena=%zu dsp_arena=%zu",
             g_last.frames, g_last.samples, g_last.elapsed_us, g_last.front_arena, g_last.dsp_arena);
}
