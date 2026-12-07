#include "m31_r8_bench.h"

#ifdef M31_R8_BENCH

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "m31_light.h"
#include "m31_media.h"
#include "m31_tts.h"
#include "voice/nano_dsp.h"

static const char *TAG = "r8_bench";
#define TF_ROOT "/sdcard"
#define BENCH_REPS 3
#define BENCH_STORY_SEGS 3

typedef struct {
    size_t samples;
    int calls;
    int64_t first_us;
} bench_sink_t;

static int sink_cb(const int16_t *pcm, size_t count, void *user)
{
    (void)pcm;
    bench_sink_t *s = (bench_sink_t *)user;
    if (s->first_us == 0 && count) s->first_us = esp_timer_get_time();
    s->samples += count;
    s->calls++;
    return 0;
}

static int64_t bench_text(const char *text, bench_sink_t *sink, int64_t *first_out)
{
    memset(sink, 0, sizeof(*sink));
    const int64_t t0 = esp_timer_get_time();
    bool ok = m31_tts_speak_text(text, sink_cb, sink);
    const int64_t t1 = esp_timer_get_time();
    const int64_t first = sink->first_us ? (sink->first_us - t0) / 1000 : -1;
    if (first_out) *first_out = first;
    ESP_LOGI(TAG, "BENCH_TEXT ok=%d text=%.24s total_ms=%lld first_ms=%lld samples=%zu calls=%d",
             (int)ok, text, (long long)((t1 - t0) / 1000), (long long)first,
             sink->samples, sink->calls);
    return (t1 - t0) / 1000;
}

static int bench_story(const char *path, bench_sink_t *sink, int64_t *first_out)
{
    FILE *f = fopen(path, "rb");
    if (!f) { ESP_LOGE(TAG, "BENCH_STORY_OPEN_FAIL %s", path); return -1; }
    char *line = heap_caps_malloc(65536, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!line) { fclose(f); return -1; }
    memset(sink, 0, sizeof(*sink));
    const int64_t t0 = esp_timer_get_time();
    int seg = 0, done = 0;
    while (seg < BENCH_STORY_SEGS && fgets(line, 65536, f)) {
        cJSON *j = cJSON_Parse(line);
        if (!j) continue;
        cJSON *ids = cJSON_GetObjectItem(j, "phoneme_ids");
        cJSON *pause = cJSON_GetObjectItem(j, "pause_ms");
        if (cJSON_IsArray(ids)) {
            int n = cJSON_GetArraySize(ids);
            int32_t v[256];
            int k = 0;
            for (int i = 0; i < n && k < 256; ++i) {
                cJSON *it = cJSON_GetArrayItem(ids, i);
                if (cJSON_IsNumber(it)) v[k++] = it->valueint;
            }
            if (k > 0) {
                const int64_t ts0 = esp_timer_get_time();
                bool ok = m31_tts_speak_ids(v, k, cJSON_IsNumber(pause) ? pause->valueint : 100,
                                            sink_cb, sink);
                const int64_t ts1 = esp_timer_get_time();
                ESP_LOGI(TAG, "BENCH_SEG seg=%d ids=%d ok=%d ms=%lld samples=%zu",
                         seg, k, (int)ok, (long long)((ts1 - ts0) / 1000), sink->samples);
                if (!ok) { cJSON_Delete(j); break; }
                done++;
            }
        }
        cJSON_Delete(j);
        seg++;
    }
    heap_caps_free(line);
    fclose(f);
    const int64_t t1 = esp_timer_get_time();
    const int64_t first = sink->first_us ? (sink->first_us - t0) / 1000 : -1;
    if (first_out) *first_out = first;
    ESP_LOGI(TAG, "BENCH_STORY done=%d total_ms=%lld first_ms=%lld samples=%zu calls=%d",
             done, (long long)((t1 - t0) / 1000), (long long)first, sink->samples, sink->calls);
    return (int)((t1 - t0) / 1000);
}

static const char *mode_name(int mode)
{
    return mode == M31_LIGHT_BENCH_FREEZE ? "freeze" :
           mode == M31_LIGHT_BENCH_STOP ? "stop" : "normal";
}

#ifdef M31_R8_CTRL_BENCH
typedef struct { int32_t ids[256]; int count, pause; } dual_segment_t;
static dual_segment_t segments[BENCH_STORY_SEGS];
typedef struct { m31_tts_prepared_t prepared; int index; bool ok; } dual_reply_t;

static bool load_dual_segments(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) return false;
    char *line = heap_caps_malloc(65536, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!line) { fclose(f); return false; }
    int n = 0;
    while (n < BENCH_STORY_SEGS && fgets(line, 65536, f)) {
        cJSON *j = cJSON_Parse(line);
        if (!j) continue;
        cJSON *ids = cJSON_GetObjectItem(j, "phoneme_ids");
        cJSON *pause = cJSON_GetObjectItem(j, "pause_ms");
        if (cJSON_IsArray(ids)) {
            dual_segment_t *s = &segments[n];
            s->count = 0;
            const int length = cJSON_GetArraySize(ids);
            for (int i = 0; i < length && s->count < 256; ++i) {
                cJSON *id = cJSON_GetArrayItem(ids, i);
                if (cJSON_IsNumber(id)) s->ids[s->count++] = id->valueint;
            }
            s->pause = cJSON_IsNumber(pause) ? pause->valueint : 100;
            if (s->count) ++n;
        }
        cJSON_Delete(j);
    }
    heap_caps_free(line);
    fclose(f);
    return n == BENCH_STORY_SEGS;
}

static void prepare_segments(void *opaque)
{
    QueueHandle_t queue = opaque;
    for (int i = 0; i < BENCH_STORY_SEGS; ++i) {
        dual_reply_t result = {.index = i};
        result.ok = m31_tts_prepare_ids(segments[i].ids, segments[i].count, &result.prepared);
        xQueueSend(queue, &result, portMAX_DELAY);
    }
    vTaskDelete(NULL);
}

static void dual_benchmark(const char *path)
{
    if (!load_dual_segments(path)) { ESP_LOGE(TAG, "DUAL_BENCH_INPUT_FAIL"); return; }
    bench_sink_t serial = {0};
    int64_t first = -1;
    const int serial_ms = bench_story(path, &serial, &first);
    ESP_LOGW(TAG, "DUAL_BENCH serial_ms=%d first_ms=%lld samples=%zu", serial_ms, (long long)first, serial.samples);
    QueueHandle_t queue = xQueueCreate(1, sizeof(dual_reply_t));
    if (!queue) { ESP_LOGE(TAG, "DUAL_BENCH_QUEUE_FAIL"); return; }
    bench_sink_t sink = {0};
    const int64_t t0 = esp_timer_get_time();
    if (xTaskCreatePinnedToCore(prepare_segments, "mel_cpu1", 8192, queue, 5, NULL, 1) != pdPASS) {
        vQueueDelete(queue);
        ESP_LOGE(TAG, "DUAL_BENCH_TASK_FAIL");
        return;
    }
    bool ok = true;
    for (int i = 0; i < BENCH_STORY_SEGS; ++i) {
        dual_reply_t result;
        xQueueReceive(queue, &result, portMAX_DELAY);
        if (!result.ok || result.index != i) ok = false;
        if (ok && !m31_tts_speak_prepared(&result.prepared, segments[i].pause, sink_cb, &sink)) ok = false;
        m31_tts_release_prepared(&result.prepared);
    }
    const int64_t elapsed = (esp_timer_get_time() - t0) / 1000;
    vQueueDelete(queue);
    ok = ok && sink.samples == serial.samples && serial.samples > 0;
    ESP_LOGW(TAG, "DUAL_BENCH_DONE ok=%d parallel_ms=%lld first_ms=%lld samples=%zu audio_ms=%zu",
             ok, (long long)elapsed,
             (long long)(sink.first_us ? (sink.first_us - t0) / 1000 : -1),
             sink.samples, sink.samples * 1000 / 24000);
}
#endif

static void bench_task(void *arg)
{
    (void)arg;
    m31_media_entry_t e;
    if (!m31_media_find(M31_KIND_STORY, 1, &e)) {
        ESP_LOGE(TAG, "BENCH_STORY_FIND_FAIL");
        vTaskDelay(portMAX_DELAY);
    }
    char path[256];
    snprintf(path, sizeof(path), "%s/%s", TF_ROOT, e.path);
#ifdef M31_R8_CTRL_BENCH
    dual_benchmark(path);
    vTaskDelay(portMAX_DELAY);
#elif defined(M31_R8_PHASE_BENCH)
    ESP_LOGW(TAG, "AB_BENCH_START path=%s segs=%d", path, BENCH_STORY_SEGS);
    vTaskDelay(pdMS_TO_TICKS(1000));
    for (int rep = 1; rep <= BENCH_REPS; ++rep) {
        for (int mode = 0; mode <= 3; ++mode) {
            const int phase = mode & 1;
            const int transpose = (mode >> 1) & 1;
            nano_dsp_set_phase_per_frame(phase);
            nano_dsp_set_transpose(transpose);
            const size_t internal0 = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
            const size_t spiram0 = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
            bench_sink_t ss;
            int64_t sfirst = -1;
            const int64_t sm = bench_story(path, &ss, &sfirst);
            const int64_t s_audio_ms = (int64_t)(ss.samples * 1000 / 24000);
            ESP_LOGW(TAG, "AB_BENCH mode=%d phase=%d transpose=%d rep=%d story_ms=%lld first_ms=%lld samples=%zu "
                     "audio_ms=%lld rtf_x1000=%lld internal_free=%zu->%zu spiram_free=%zu->%zu",
                     mode, phase, transpose, rep, (long long)sm, (long long)sfirst, ss.samples,
                     (long long)s_audio_ms,
                     s_audio_ms > 0 ? (long long)(sm * 1000 / s_audio_ms) : -1,
                     internal0, heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
                     spiram0, heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
            vTaskDelay(pdMS_TO_TICKS(300));
        }
    }
    ESP_LOGW(TAG, "AB_BENCH_DONE");
    vTaskDelay(portMAX_DELAY);
#else
    ESP_LOGW(TAG, "R8_BENCH_START path=%s text=Hello! I am ready to chat.", path);
    vTaskDelay(pdMS_TO_TICKS(1000));
    for (int mode = M31_LIGHT_BENCH_NORMAL; mode <= M31_LIGHT_BENCH_STOP; ++mode) {
        for (int rep = 1; rep <= BENCH_REPS; ++rep) {
            m31_light_media(M31_MEDIA_STORY, M31_MEDIA_START);
            m31_light_bench_set(mode);
            vTaskDelay(pdMS_TO_TICKS(500));
            const size_t internal0 = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
            const size_t spiram0 = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
            bench_sink_t gs, ss;
            int64_t gfirst = -1, sfirst = -1;
            const int64_t gm = bench_text("Hello! I am ready to chat.", &gs, &gfirst);
            const int64_t sm = bench_story(path, &ss, &sfirst);
            const size_t internal1 = heap_caps_get_free_size(MALLOC_CAP_INTERNAL);
            const size_t spiram1 = heap_caps_get_free_size(MALLOC_CAP_SPIRAM);
            const int64_t g_audio_ms = (int64_t)(gs.samples * 1000 / 24000);
            const int64_t s_audio_ms = (int64_t)(ss.samples * 1000 / 24000);
            const int64_t g_rtf_x1000 = g_audio_ms > 0 ? gm * 1000 / g_audio_ms : -1;
            const int64_t s_rtf_x1000 = s_audio_ms > 0 ? sm * 1000 / s_audio_ms : -1;
            ESP_LOGW(TAG, "R8_BENCH_SUMMARY mode=%s rep=%d greeting_ms=%lld story_ms=%lld "
                     "g_first_ms=%lld s_first_ms=%lld g_samples=%zu s_samples=%zu "
                     "g_audio_ms=%lld s_audio_ms=%lld g_rtf_x1000=%lld s_rtf_x1000=%lld "
                     "g_short_ms=%lld s_short_ms=%lld "
                     "internal_free=%zu->%zu spiram_free=%zu->%zu internal_min=%zu spiram_min=%zu",
                     mode_name(mode), rep, (long long)gm, (long long)sm,
                     (long long)gfirst, (long long)sfirst,
                     gs.samples, ss.samples,
                     (long long)g_audio_ms, (long long)s_audio_ms,
                     (long long)g_rtf_x1000, (long long)s_rtf_x1000,
                     (long long)(gm - g_audio_ms), (long long)(sm - s_audio_ms),
                     internal0, internal1, spiram0, spiram1,
                     heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL),
                     heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM));
            vTaskDelay(pdMS_TO_TICKS(300));
        }
    }
    m31_light_bench_set(M31_LIGHT_BENCH_NORMAL);
    m31_light_media(M31_MEDIA_STORY, M31_MEDIA_STOP);
    ESP_LOGW(TAG, "R8_BENCH_DONE");
    vTaskDelay(portMAX_DELAY);
#endif
}

void m31_r8_bench_start(void)
{
    xTaskCreatePinnedToCore(bench_task, "r8_bench", 8192, NULL, 5, NULL, 0);
}

#endif
