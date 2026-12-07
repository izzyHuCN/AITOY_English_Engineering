#include <inttypes.h>
#include <limits.h>
#include <math.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "driver/gpio.h"
#include "driver/i2c_master.h"
#include "driver/i2s_std.h"
#include "driver/sdmmc_host.h"
#include "esp_check.h"
#include "esp_codec_dev.h"
#include "esp_codec_dev_defaults.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_sleep.h"
#include "esp_timer.h"
#include "esp_vfs_fat.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "m31_asr_client.h"
#ifdef M31_MEDIA_CANDIDATE
#include "m31_kws_b3.h"
#endif
#include "m31_board_pins.h"
#include "m31_holiday.h"
#include "m31_qa.h"
#include "m31_light.h"
#include "m31_media.h"
#include "m31_mic.h"
#include "m31_r8_bench.h"
#include "m31_router.h"
#include "m31_tts.h"
#include "voice/nano_dsp.h"
#if defined(M31_MIC_DUMP) || defined(M31_PCM_AB)
#include "mbedtls/base64.h"
#endif

extern const uint8_t media_index_start[] asm("_binary_media_index_bin_start");
extern const uint8_t media_index_end[] asm("_binary_media_index_bin_end");
extern const uint8_t holiday_table_start[] asm("_binary_holiday_compiled_bin_start");
extern const uint8_t holiday_table_end[] asm("_binary_holiday_compiled_bin_end");

static const char *TAG = "m31_full";
#define TF_ROOT "/sdcard"
#define SAMPLE_RATE 24000
#define CHUNK 240

static i2s_chan_handle_t g_tx, g_rx;
static m31_mic_t g_mic;
static volatile bool g_stop;
static volatile int g_btn_event;
static volatile bool g_talk_open;
static bool g_dialogue_running;
static bool g_voice_media_finished;
static volatile bool g_playing;
static volatile bool g_speaking;
static volatile bool g_media_playing;
static bool g_retry_spoken;
static int64_t g_last_retry_us;
static int64_t g_last_user_us;
static int64_t g_last_reminder_us;
static int64_t g_remind_us;
static int64_t g_off_us;
static void power_off(void);
static uint16_t g_current_music;
static uint16_t g_current_story;
static int64_t g_first_pcm_us;
typedef struct {
    uint32_t segment;
    size_t samples;
} media_position_t;
static struct {
    m31_media_entry_t item;
    media_position_t position;
    bool continuous;
    bool valid;
} g_bookmark;
static media_position_t g_media_position;
static bool g_account_media;
static bool g_media_drained;
static uint8_t g_active_media_kind;
static int g_pause_button_consumed;
static bool g_wait_voice_resume;
static char g_paused_reply[1024];
static size_t g_paused_reply_at, g_reply_skip, g_reply_position;
static bool g_reply_drained;
static atomic_int g_media_interrupt;
static atomic_bool g_monitor_active;
static atomic_bool g_media_audible;
static TaskHandle_t g_monitor_task;
static SemaphoreHandle_t g_monitor_done;
static void playback_monitor_start(void);
static void playback_monitor_stop(void);

enum { EV_NONE = 0, EV_KEY1_SHORT, EV_KEY1_LONG, EV_KEY2_SHORT, EV_KEY2_LONG };

static bool media_button_pauses(int ev, uint8_t kind, bool talk)
{
    if (talk) return ev == EV_KEY1_SHORT;
    return kind == M31_KIND_MUSIC ? ev == EV_KEY1_SHORT : ev == EV_KEY2_SHORT;
}

static void note_activity(void)
{
    g_last_user_us = esp_timer_get_time();
}

static bool output_cancelled(void)
{
    return g_stop || g_btn_event || atomic_load(&g_media_interrupt) != M31_PLAY_CONTROL_NONE;
}

static bool write_pcm(const int16_t *mono, size_t count)
{
    if (g_speaking && mono && g_reply_skip) {
        const size_t skip = count < g_reply_skip ? count : g_reply_skip;
        mono += skip;
        count -= skip;
        g_reply_skip -= skip;
    }
    int16_t stereo[2 * CHUNK];
    size_t at = 0;
    while (at < count) {
        if (output_cancelled()) return false;
        size_t n = count - at > CHUNK ? CHUNK : count - at;
        for (size_t i = 0; i < n; ++i) {
            int16_t s = mono ? mono[at + i] : 0;
            stereo[2 * i] = stereo[2 * i + 1] = s;
        }
        size_t done = 0;
        const esp_err_t result = i2s_channel_write(g_tx, stereo, n * 2 * sizeof(int16_t), &done, 250);
        if (g_account_media) g_media_position.samples += done / (2 * sizeof(int16_t));
        if (g_speaking && mono) g_reply_position += done / (2 * sizeof(int16_t));
        if (result != ESP_OK || done != n * 2 * sizeof(int16_t)) {
            return false;
        }
        at += n;
    }
    return true;
}

static int pcm_cb(const int16_t *pcm, size_t count, void *user)
{
    (void)user;
    if (count && g_first_pcm_us == 0) {
        g_first_pcm_us = esp_timer_get_time();
        ESP_LOGI(TAG, "PCM_FIRST samples=%u", (unsigned)count);
    }
    return write_pcm(pcm, count) ? 0 : 1;
}

static bool tts_cancel_requested(void *user)
{
    (void)user;
    return output_cancelled();
}

static bool speaker_start(void)
{
    g_stop = false;
    for (int i = 0; i < 3; ++i) if (!write_pcm(NULL, CHUNK)) return false;
    esp_err_t e = gpio_set_level(M31_PA_EN_GPIO, M31_PA_UNMUTE_LEVEL);
    if (e == ESP_OK && (g_media_playing || g_speaking)) atomic_store(&g_media_audible, true);
    if (e == ESP_OK) ESP_LOGI(TAG, "PA_UNMUTE");
    return e == ESP_OK;
}

static void speaker_stop(void)
{
    atomic_store(&g_media_audible, false);
    gpio_set_level(M31_PA_EN_GPIO, M31_PA_MUTE_LEVEL);
}

/* Six TX slots are configured below. Queue silence behind the media already
 * submitted before muting, so a saved pause position does not skip queued PCM. */
static bool drain_media(int allowed_button)
{
    int16_t zero[CHUNK * 2] = {0};
    atomic_store(&g_media_audible, false);
    for (int i = 0; i < 6; ++i) {
        size_t done = 0;
        if ((g_btn_event && g_btn_event != allowed_button) ||
            atomic_load(&g_media_interrupt) == M31_PLAY_CONTROL_CLOSE) return false;
        if (i2s_channel_write(g_tx, zero, sizeof(zero), &done, 40) != ESP_OK || done != sizeof(zero)) return false;
    }
    return true;
}

static bool play_voice(const char *path, const char *text, bool *natural);

/* ---- Fixed-phrase PCM cache ---------------------------------------------
 * Every canned reply the router can emit is rendered once, kept in PSRAM and
 * mirrored to TF, so later uses start playing immediately instead of paying a
 * full mel + DSP render first. Dynamic replies keep the normal streaming path
 * untouched. */
typedef struct {
    const char *name;
    const char *text;
    int16_t *pcm;
    size_t count;
} phrase_t;

static phrase_t g_phrases[] = {
    {"nohear", "I did not hear anything.", NULL, 0},
    {"reminder", M31_REMINDER_TEXT, NULL, 0},
    {"listening_after_media", "I am listening.", NULL, 0},
#ifdef M31_MEDIA_CANDIDATE
    {"unclear_gentle", M31_RETRY_TEXT, NULL, 0},
    {"music_ask", M31_MUSIC_CONFIRM_TEXT, NULL, 0},
    {"story_ask_short", M31_STORY_CONFIRM_TEXT, NULL, 0},
    {"media_choice", M31_MEDIA_CHOICE_TEXT, NULL, 0},
    {"author_choice", M31_AUTHOR_CHOICE_TEXT, NULL, 0},
    {"twelve_days_ask", M31_TWELVE_DAYS_CONFIRM_TEXT, NULL, 0},
    {"confirm_declined", M31_CONFIRM_DECLINED_TEXT, NULL, 0},
    {"media_found", "Would you like this one? Please say yes or no.", NULL, 0},
#else
    {"unclear", M31_RETRY_TEXT, NULL, 0},
    {"story_ask", "Would you like a story? Please say yes or no.", NULL, 0},
#endif
    {"greet", "Hello! I am ready to chat.", NULL, 0},
    {"bye", "Goodbye. See you next time.", NULL, 0},
    {"yesno", "Please say yes or no.", NULL, 0},
    {"welcome", "You are welcome.", NULL, 0},
    {"stopping", "Stopping.", NULL, 0},
    {"first", "First choice.", NULL, 0},
    {"second", "Second choice.", NULL, 0},
    {"pick", "Please say first or second.", NULL, 0},
    {"riddle_q", "Would you like to play a riddle? Please say yes or no.", NULL, 0},
    {"riddle_start", "Let us play a riddle.", NULL, 0},
    {"outside", "That is outside my small library. You can choose a story instead.", NULL, 0},
    {"knowledge", "I do not know that yet. We can try a holiday question.", NULL, 0},
    {"caps", "I can tell stories, play music, and talk about Christmas and Halloween.", NULL, 0},
};
#define PHRASE_MAX ((int)(sizeof(g_phrases) / sizeof(g_phrases[0])))
static bool g_sd_ok;
static sdmmc_card_t *g_sd_card;

typedef struct {
    int16_t *pcm;
    size_t count;
    size_t capacity;
} grow_pcm_t;

static int grow_push(const int16_t *samples, size_t count, void *user)
{
    grow_pcm_t *out = user;
    if (!samples) return 1;
    if (!count) return 0;
    if (out->count + count > out->capacity) {
        size_t capacity = out->capacity ? out->capacity : (size_t)SAMPLE_RATE * 2;
        while (capacity < out->count + count) capacity *= 2;
        int16_t *grown = heap_caps_realloc(out->pcm, capacity * sizeof(*grown),
                                           MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!grown) return 1;
        out->pcm = grown;
        out->capacity = capacity;
    }
    memcpy(out->pcm + out->count, samples, count * sizeof(*samples));
    out->count += count;
    return 0;
}

typedef struct {
    grow_pcm_t *out;
    bool ok;
} phrase_render_t;

static bool phrase_chunk(const int32_t *ids, int count, int pause_ms, void *user)
{
    phrase_render_t *job = user;
    if (!job->ok || count <= 0) return job->ok;
    m31_tts_prepared_t prepared;
    if (!m31_tts_prepare_ids(ids, count, &prepared)) { job->ok = false; return false; }
    job->ok = m31_tts_speak_prepared(&prepared, pause_ms, grow_push, job->out);
    m31_tts_release_prepared(&prepared);
    return job->ok;
}

static bool phrase_render(const char *text, int16_t **pcm, size_t *count)
{
    grow_pcm_t out = {0};
    phrase_render_t job = {.out = &out, .ok = true};
    if (!m31_tts_visit_chunks(text, phrase_chunk, &job) || !job.ok || !out.count) {
        heap_caps_free(out.pcm);
        return false;
    }
    *pcm = out.pcm;
    *count = out.count;
    return true;
}

static void phrase_save(const phrase_t *phrase)
{
#if defined(M31_PCM_AB) || defined(M31_MEDIA_CANDIDATE)
    (void)phrase;
#else
    if (!g_sd_ok) return;
    char path[64];
    snprintf(path, sizeof(path), TF_ROOT "/vc_%s.pcm", phrase->name);
    FILE *f = fopen(path, "wb");
    if (!f) { ESP_LOGW(TAG, "PHRASE_SAVE_FAIL name=%s", phrase->name); return; }
    const size_t wrote = fwrite(phrase->pcm, sizeof(*phrase->pcm), phrase->count, f);
    fclose(f);
    ESP_LOGI(TAG, "PHRASE_SAVE name=%s samples=%zu wrote=%zu", phrase->name, phrase->count, wrote);
#endif
}

static void phrase_load(phrase_t *phrase)
{
    if (!g_sd_ok || phrase->pcm) return;
    char path[64];
    snprintf(path, sizeof(path), TF_ROOT "/vc_%s.pcm", phrase->name);
    FILE *f = fopen(path, "rb");
    if (!f) return;
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return; }
    const long size = ftell(f);
    rewind(f);
    if (size <= 0 || (size % (long)sizeof(int16_t)) != 0) { fclose(f); return; }
    int16_t *pcm = heap_caps_malloc((size_t)size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!pcm) { fclose(f); return; }
    const size_t got = fread(pcm, sizeof(*pcm), (size_t)size / sizeof(*pcm), f);
    fclose(f);
    if (!got) { heap_caps_free(pcm); return; }
    phrase->pcm = pcm;
    phrase->count = got;
    ESP_LOGI(TAG, "PHRASE_LOAD name=%s samples=%zu", phrase->name, phrase->count);
}

static void phrase_load_all(void)
{
    for (int i = 0; i < PHRASE_MAX; ++i) phrase_load(&g_phrases[i]);
}

static phrase_t *phrase_find(const char *text)
{
    for (int i = 0; i < PHRASE_MAX; ++i)
        if (!strcmp(g_phrases[i].text, text)) return &g_phrases[i];
    return NULL;
}

static bool phrase_play(const phrase_t *phrase)
{
    const int64_t began = esp_timer_get_time();
    if (!speaker_start()) return false;
    const int64_t first_us = esp_timer_get_time() - began;
    g_playing = true;
    const bool ok = write_pcm(phrase->pcm, phrase->count);
    if (g_speaking && (ok || (g_talk_open &&
        (g_btn_event == EV_KEY1_SHORT || atomic_load(&g_media_interrupt) == M31_PLAY_CONTROL_PAUSE))))
        g_reply_drained = drain_media(g_btn_event);
    g_playing = false;
    speaker_stop();
    ESP_LOGI(TAG, "PHRASE_PLAY name=%s samples=%zu ok=%d first_ms=%lld play_ms=%lld", phrase->name,
             phrase->count, (int)ok, (long long)(first_us / 1000),
             (long long)((esp_timer_get_time() - began) / 1000));
    return ok && (!g_speaking || g_reply_drained);
}

/* Play several already-rendered phrases inside one speaker session.  Used both
 * for all-cached composite replies and for the cached tail of a mixed reply. */
static bool play_cached_parts(const phrase_t *const *parts, int n)
{
    if (n <= 0) return true;
    if (n == 1) return phrase_play(parts[0]);
    const int64_t began = esp_timer_get_time();
    if (!speaker_start()) return false;
    const int64_t first_us = esp_timer_get_time() - began;
    g_playing = true;
    bool ok = true;
    size_t samples = 0;
    for (int i = 0; i < n; ++i) {
        if (ok) ok = write_pcm(parts[i]->pcm, parts[i]->count);
        samples += parts[i]->count;
    }
    if (g_speaking && (ok || (g_talk_open &&
        (g_btn_event == EV_KEY1_SHORT || atomic_load(&g_media_interrupt) == M31_PLAY_CONTROL_PAUSE))))
        g_reply_drained = drain_media(g_btn_event);
    g_playing = false;
    speaker_stop();
    ESP_LOGI(TAG, "PHRASE_PLAY name=multi n=%d samples=%zu ok=%d first_ms=%lld play_ms=%lld", n,
             samples, (int)ok, (long long)(first_us / 1000),
             (long long)((esp_timer_get_time() - began) / 1000));
    return ok && (!g_speaking || g_reply_drained);
}

/* Play a canned reply that the router may have assembled from several fixed
 * sentences joined with '|'. Only fires when every part is already rendered. */
static bool speak_cached(const char *text, bool *hit)
{
    *hit = false;
    const size_t len = strlen(text);
    if (len >= 1024) return false;
    char buf[1024];
    memcpy(buf, text, len + 1);
    const phrase_t *parts[8];
    int n = 0;
    for (char *part = buf; part && *part && n < 8;) {
        char *bar = strchr(part, '|');
        if (bar) *bar = 0;
        if (*part) {
            phrase_t *phrase = phrase_find(part);
            if (!phrase || !phrase->pcm) return false;
            parts[n++] = phrase;
        }
        part = bar ? bar + 1 : NULL;
    }
    if (!n) return false;
    *hit = true;
    return play_cached_parts(parts, n);
}

/* A composite reply may contain a dynamic part (a media call name) that is
 * not pre-rendered.  Speak cached runs in one speaker session and synthesize
 * the missing parts, instead of dropping the whole sentence to a fallback. */
static bool speak_mixed(const char *text)
{
    char buf[1024];
    const size_t len = strlen(text);
    if (len >= sizeof(buf)) return false;
    memcpy(buf, text, len + 1);
    const phrase_t *run[8];
    int nr = 0;
    bool any = false;
    bool ok = true;
    for (char *part = buf; part && *part;) {
        char *bar = strchr(part, '|');
        if (bar) *bar = 0;
        if (*part) {
            phrase_t *phrase = phrase_find(part);
            if (phrase && phrase->pcm) {
                any = true;
                if (nr == 8) { ok = ok && play_cached_parts(run, nr); nr = 0; }
                run[nr++] = phrase;
            } else {
                if (nr) { ok = ok && play_cached_parts(run, nr); nr = 0; }
                if (ok) {
                    ESP_LOGI(TAG, "SPEAK_SYNTH text=%.40s", part);
                    ok = play_voice(NULL, part, NULL);
                    any = true;
                }
            }
        }
        part = bar ? bar + 1 : NULL;
    }
    if (nr) ok = ok && play_cached_parts(run, nr);
    return ok && any;
}

/* A reply that the pronunciation frontend cannot render gets this fallback. */
#define FALLBACK_REPLY "I do not know that yet. We can try a holiday question."

static bool speak_from(const char *text, size_t offset)
{
    if (!text || !*text) return true;
    g_stop = false;
    g_speaking = true;
    g_reply_skip = g_reply_position = offset;
    g_reply_drained = false;
    if (g_talk_open || g_dialogue_running) m31_light_dialogue(M31_DIALOGUE_SPEAK);
    atomic_store(&g_media_interrupt, M31_PLAY_CONTROL_NONE);
    const bool monitor_reply = g_talk_open && !g_media_playing && g_monitor_task;
    if (monitor_reply) playback_monitor_start();
    bool hit = false;
    bool ok = speak_cached(text, &hit);
    if (!hit) {
        ESP_LOGI(TAG, "PHRASE_MISS text=%.40s", text);
        ok = strchr(text, '|') ? speak_mixed(text) : play_voice(NULL, text, NULL);
        if (!ok && m31_tts_text_missing() && !output_cancelled() && strcmp(text, FALLBACK_REPLY) != 0) {
            const bool media_confirm = strstr(text, "|Please say yes or no.") != NULL;
            const char *fallback = media_confirm
                ? "Would you like this one? Please say yes or no."
                : FALLBACK_REPLY;
            ESP_LOGW(TAG, "TTS_FALLBACK%s text=%.40s", media_confirm ? "_MEDIA" : "", text);
            bool fallback_hit = false;
            ok = speak_cached(fallback, &fallback_hit);
            if (!fallback_hit && media_confirm) {
                ok = speak_cached("Please say yes or no.", &fallback_hit);
            }
            if (!fallback_hit) ok = play_voice(NULL, fallback, NULL);
        }
    }
    if (monitor_reply) playback_monitor_stop();
    const int interrupt = atomic_exchange(&g_media_interrupt, M31_PLAY_CONTROL_NONE);
    const bool paused = !ok && g_talk_open && (g_btn_event == EV_KEY1_SHORT ||
        (!g_btn_event && interrupt == M31_PLAY_CONTROL_PAUSE));
    if (paused && strlen(text) < sizeof(g_paused_reply)) {
        memmove(g_paused_reply, text, strlen(text) + 1);
        g_paused_reply_at = g_reply_drained ? g_reply_position :
                            (g_reply_position > 6 * CHUNK ? g_reply_position - 6 * CHUNK : 0);
        if (g_paused_reply_at < offset) g_paused_reply_at = offset;
        if (g_btn_event == EV_KEY1_SHORT) g_pause_button_consumed = EV_KEY1_SHORT;
        ESP_LOGI(TAG, "REPLY_BOOKMARK offset=%zu source=%s drained=%d",
                 g_paused_reply_at, g_btn_event ? "button" : "voice", (int)g_reply_drained);
        m31_router_cancel_pending();
        m31_light_cmd_t auto_light = {.kind = M31_LIGHT_CMD_AUTO};
        m31_light_apply(&auto_light);
        m31_light_dialogue(M31_DIALOGUE_IDLE);
    }
    g_reply_skip = 0;
    g_speaking = false;
    if (interrupt == M31_PLAY_CONTROL_CLOSE && !g_btn_event) {
        g_talk_open = false;
        g_stop = false;
        g_bookmark.valid = false;
        g_paused_reply[0] = 0;
        m31_router_cancel_pending();
        m31_holiday_clear();
        speak_from("Goodbye. See you next time.", 0);
        m31_light_dialogue(M31_DIALOGUE_OFF);
    } else if (paused) {
        g_stop = false;
        m31_light_dialogue(M31_DIALOGUE_LISTEN);
    }
    return ok;
}

static bool speak(const char *text)
{
    return speak_from(text, 0);
}

static bool resume_reply(void)
{
    if (!g_paused_reply[0]) return false;
    char text[sizeof(g_paused_reply)];
    memcpy(text, g_paused_reply, sizeof(text));
    const size_t offset = g_paused_reply_at;
    g_paused_reply[0] = 0;
    const bool completed = speak_from(text, offset);
    if (!completed && !g_paused_reply[0] && g_talk_open && !g_btn_event) {
        memcpy(g_paused_reply, text, sizeof(text));
        g_paused_reply_at = offset;
        g_stop = false;
        ESP_LOGW(TAG, "REPLY_RESUME_FAILED bookmark_preserved=1 offset=%zu", offset);
    }
    return true;
}

/* Idle timers are checked from the main loop and from inside an open
 * dialogue, so a long silent session still gets its reminder and power-off. */
static bool idle_check(void)
{
    if (g_playing || g_speaking || g_media_playing) return false;
    const int64_t now_us = esp_timer_get_time();
    const int64_t idle_us = now_us - g_last_user_us;
    if (g_off_us > 0 && idle_us >= g_off_us) {
        ESP_LOGW(TAG, "POWER_OFF idle_ms=%lld", (long long)(idle_us / 1000));
        power_off();
        return true;
    }
    if (g_talk_open && g_remind_us > 0 && idle_us >= g_remind_us &&
        (g_last_reminder_us == 0 || now_us - g_last_reminder_us >= g_remind_us)) {
        ESP_LOGW(TAG, "REMINDER idle_ms=%lld", (long long)(idle_us / 1000));
        g_last_reminder_us = now_us;
        m31_light_reminder();
        speak(M31_REMINDER_TEXT);
    }
    return false;
}

/* At most one "Please say it again." per dialogue session.  Returns true if
 * the prompt was actually spoken, so the caller can tell a silent capture
 * (go straight back to standby) from a misunderstood one (one retry). */
static bool retry_prompt(void)
{
    const int64_t now = esp_timer_get_time();
    if (!g_talk_open || g_btn_event || (g_retry_spoken && now - g_last_retry_us < 8000000)) return false;
    g_retry_spoken = true;
    g_last_retry_us = now;
    note_activity();
    speak(M31_RETRY_TEXT);
    return true;
}

/* Render the canned phrases while the board is idle, then persist them. */
static void phrase_warm_task(void *arg)
{
    (void)arg;
    for (int i = 0; i < PHRASE_MAX; ++i) {
        phrase_t *phrase = &g_phrases[i];
        int failures = 0;
        while (!phrase->pcm && failures < 3) {
            if (g_playing || g_talk_open) { vTaskDelay(pdMS_TO_TICKS(250)); continue; }
            int16_t *pcm = NULL;
            size_t count = 0;
            if (!phrase_render(phrase->text, &pcm, &count)) {
                ++failures;
                ESP_LOGW(TAG, "PHRASE_WARM_RETRY name=%s attempt=%d", phrase->name, failures);
                vTaskDelay(pdMS_TO_TICKS(800));
                continue;
            }
            phrase->pcm = pcm;
            phrase->count = count;
            ESP_LOGI(TAG, "PHRASE_WARM name=%s samples=%zu", phrase->name, count);
            phrase_save(phrase);
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    int cached = 0;
    for (int i = 0; i < PHRASE_MAX; ++i) if (g_phrases[i].pcm) ++cached;
    ESP_LOGI(TAG, "PHRASE_WARM_DONE cached=%d of=%d", cached, PHRASE_MAX);
    vTaskDelete(NULL);
}

static bool play_wav(const char *path, bool *natural)
{
    if (natural) *natural = false;
    FILE *f = fopen(path, "rb");
    if (!f) { ESP_LOGE(TAG, "WAV_OPEN_FAIL %s", path); return false; }
    uint8_t h[16];
    if (fread(h, 1, 12, f) != 12 || memcmp(h, "RIFF", 4) || memcmp(h + 8, "WAVE", 4)) { fclose(f); return false; }
    bool fmt = false;
    long data = -1;
    uint32_t data_size = 0;
    while (fread(h, 1, 8, f) == 8) {
        uint32_t n = (uint32_t)h[4] | ((uint32_t)h[5] << 8) | ((uint32_t)h[6] << 16) | ((uint32_t)h[7] << 24);
        if (!memcmp(h, "data", 4)) { data = ftell(f); data_size = n; break; }
        if (!memcmp(h, "fmt ", 4)) {
            if (n < 16 || fread(h, 1, 16, f) != 16) { fclose(f); return false; }
            const uint32_t rate = (uint32_t)h[4] | (uint32_t)h[5] << 8 |
                                  (uint32_t)h[6] << 16 | (uint32_t)h[7] << 24;
            fmt = (h[0] == 1 && h[1] == 0 && h[2] == 1 && h[3] == 0 &&
                   h[14] == 16 && h[15] == 0 && rate == SAMPLE_RATE);
            n -= 16;
        }
        if (n >= LONG_MAX || fseek(f, (long)n + (long)(n & 1), SEEK_CUR)) break;
    }
    const size_t start = g_media_position.samples;
    if (!fmt || data < 0 || !data_size || (data_size & 1) ||
        data_size > (uint32_t)(LONG_MAX - data) || start > data_size / 2 ||
        fseek(f, data + (long)(start * 2), SEEK_SET)) {
        fclose(f);
        return false;
    }
    size_t remaining = data_size / 2 - start;
    if (!remaining) {
        if (natural) *natural = true;
        fclose(f);
        return true;
    }
    int16_t mono[CHUNK];
    if (!speaker_start()) { fclose(f); return false; }
    g_playing = true;
    bool ok = true;
    while (remaining && !output_cancelled()) {
        const size_t count = remaining < CHUNK ? remaining : CHUNK;
        if (fread(mono, sizeof(*mono), count, f) != count) { ok = false; break; }
        g_account_media = true;
        ok = write_pcm(mono, count);
        g_account_media = false;
        if (!ok) break;
        remaining -= count;
    }
    const bool finished = !remaining && ok && !output_cancelled();
    if (finished || atomic_load(&g_media_interrupt) == M31_PLAY_CONTROL_PAUSE ||
        media_button_pauses(g_btn_event, g_active_media_kind, g_talk_open)) {
        g_media_drained = drain_media(g_btn_event);
    }
    if (natural) *natural = finished && g_media_drained && !output_cancelled();
    g_playing = false;
    speaker_stop();
    fclose(f);
    return ok;
}


typedef struct {
    m31_tts_prepared_t prepared;
    int pause_ms;
    bool end;
    bool natural;
} story_mel_t;

typedef struct {
    int16_t *samples;
    size_t count;
    size_t capacity;
    bool end;
    bool natural;
    bool first_segment;
    bool segment_end;
} story_pcm_t;

typedef struct {
    FILE *file;
    char *line;
    const char *text;
    QueueHandle_t mel;
    QueueHandle_t pcm;
    uint32_t skip_segments;
} story_pipe_t;

static bool story_cancelled(void)
{
    return output_cancelled();
}

static bool queue_voice_chunk(const int32_t *ids, int count, int pause_ms, void *user)
{
    story_pipe_t *pipe = user;
    if (story_cancelled() || pause_ms < 0 || pause_ms > 5000) return false;
    story_mel_t message = {.pause_ms = pause_ms};
    if (!m31_tts_prepare_ids(ids, count, &message.prepared)) return false;
    xQueueSend(pipe->mel, &message, portMAX_DELAY);
    return true;
}

static void story_front_task(void *arg)
{
    story_pipe_t *pipe = arg;
    bool ok = true;
    if (pipe->text) {
        char *copy = strdup(pipe->text);
        ok = copy != NULL;
        for (char *part = copy; ok && part && *part;) {
            char *bar = strchr(part, '|');
            if (bar) *bar = 0;
            if (*part) ok = m31_tts_visit_chunks(part, queue_voice_chunk, pipe);
            part = bar ? bar + 1 : NULL;
        }
        free(copy);
        const story_mel_t end = {.end = true, .natural = ok && !story_cancelled()};
        xQueueSend(pipe->mel, &end, portMAX_DELAY);
        vTaskDelete(NULL);
        return;
    }
    while (!story_cancelled() && fgets(pipe->line, 65536, pipe->file)) {
        cJSON *entry = cJSON_Parse(pipe->line);
        if (!entry) continue;
        const cJSON *ids = cJSON_GetObjectItem(entry, "phoneme_ids");
        const cJSON *pause = cJSON_GetObjectItem(entry, "pause_ms");
        int32_t tokens[256];
        int count = 0;
        if (cJSON_IsArray(ids)) {
            const int n = cJSON_GetArraySize(ids);
            for (int i = 0; i < n && count < 256; ++i) {
                const cJSON *id = cJSON_GetArrayItem(ids, i);
                if (cJSON_IsNumber(id)) tokens[count++] = id->valueint;
            }
        }
        int pause_ms = cJSON_IsNumber(pause) ? pause->valueint : 100;
        cJSON_Delete(entry);
        if (!count) continue;
        if (pipe->skip_segments) {
            --pipe->skip_segments;
            continue;
        }
        if (pause_ms < 0 || pause_ms > 5000) {
            ESP_LOGE(TAG, "STORY_BAD_PAUSE %d", pause_ms);
            ok = false;
            break;
        }
        if (!queue_voice_chunk(tokens, count, pause_ms, pipe)) {
            ok = false;
            break;
        }
    }
    const story_mel_t end = {.end = true,
        .natural = ok && !pipe->skip_segments && feof(pipe->file) &&
                   !ferror(pipe->file) && !story_cancelled()};
    xQueueSend(pipe->mel, &end, portMAX_DELAY);
    vTaskDelete(NULL);
}

static int story_collect_pcm(const int16_t *samples, size_t count, void *arg)
{
    story_pcm_t *pcm = arg;
    if (!samples || count > pcm->capacity - pcm->count || story_cancelled()) return 1;
    memcpy(pcm->samples + pcm->count, samples, count * sizeof(*samples));
    pcm->count += count;
    return 0;
}

typedef struct {
    QueueHandle_t pcm;
    size_t expected;
    size_t sent;
    size_t chunk_samples;
    story_pcm_t chunk;
} story_start_t;

#define STORY_OPENING_PREFILL_SAMPLES (SAMPLE_RATE * 1600 / 1000)
#define VOICE_CHUNK_SAMPLES (SAMPLE_RATE * 800 / 1000)
/* Text replies answer a question the child is waiting on, so their first block
 * is shorter: half the audio to render before the first sound comes out. */
#define VOICE_TEXT_CHUNK_SAMPLES (SAMPLE_RATE * 400 / 1000)

static int story_stream_start(const int16_t *samples, size_t count, void *arg)
{
    story_start_t *start = arg;
    if (!samples || count > start->expected - start->sent - start->chunk.count)
        return 1;
    while (count) {
        if (story_cancelled()) return 1;
        story_pcm_t *chunk = &start->chunk;
        if (!chunk->samples) {
            const size_t remaining = start->expected - start->sent;
            chunk->capacity = remaining < start->chunk_samples ? remaining : start->chunk_samples;
            chunk->samples = heap_caps_malloc(chunk->capacity * sizeof(*samples),
                                              MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
            if (!chunk->samples) return 1;
            chunk->first_segment = true;
        }
        const size_t room = chunk->capacity - chunk->count;
        const size_t take = count < room ? count : room;
        memcpy(chunk->samples + chunk->count, samples, take * sizeof(*samples));
        chunk->count += take;
        samples += take;
        count -= take;
        if (chunk->count == chunk->capacity) {
            start->sent += chunk->count;
            chunk->segment_end = start->sent == start->expected;
            xQueueSend(start->pcm, chunk, portMAX_DELAY);
            *chunk = (story_pcm_t){0};
        }
    }
    return 0;
}

static void story_dsp_task(void *arg)
{
    story_pipe_t *pipe = arg;
    bool ok = true;
    unsigned streamed = 0;
    for (;;) {
        story_mel_t next;
        xQueueReceive(pipe->mel, &next, portMAX_DELAY);
        if (next.end) {
            const story_pcm_t end = {.end = true, .natural = next.natural && ok && !story_cancelled()};
            xQueueSend(pipe->pcm, &end, portMAX_DELAY);
            break;
        }
        if (ok && !story_cancelled()) {
            const size_t expected = nano_dsp_required_samples(next.prepared.frames) +
                                    (size_t)next.pause_ms * (SAMPLE_RATE / 1000);
            size_t produced = 0;
            if (pipe->text || streamed < 3) {
                const bool story_opening = !pipe->text && streamed == 0;
                ++streamed;
                story_start_t start = {
                    .pcm = pipe->pcm,
                    .expected = expected,
                    .chunk_samples = story_opening ? STORY_OPENING_PREFILL_SAMPLES
                                  : (pipe->text ? VOICE_TEXT_CHUNK_SAMPLES : VOICE_CHUNK_SAMPLES),
                };
                const bool rendered = m31_tts_stream_prepared(
                    &next.prepared, next.pause_ms, story_stream_start, &start);
                produced = start.sent + start.chunk.count;
                ok = rendered && start.sent == expected && !start.chunk.count;
                heap_caps_free(start.chunk.samples);
            } else {
                story_pcm_t output = {
                    .capacity = expected,
                    .segment_end = true,
                };
                output.samples = heap_caps_malloc(output.capacity * sizeof(*output.samples),
                                                  MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
                const bool rendered = output.samples &&
                    m31_tts_speak_prepared(&next.prepared, next.pause_ms, story_collect_pcm, &output);
                produced = output.count;
                ok = rendered && produced == expected;
                if (ok) {
                    xQueueSend(pipe->pcm, &output, portMAX_DELAY);
                } else {
                    heap_caps_free(output.samples);
                }
            }
            if (!ok) {
                if (story_cancelled()) {
                    ESP_LOGI(TAG, "STORY_PCM_CANCELLED samples=%zu expected=%zu", produced, expected);
                } else {
                    ESP_LOGE(TAG, "STORY_PCM_FAILED samples=%zu expected=%zu", produced, expected);
                    g_stop = true;
                }
            }
        }
        m31_tts_release_prepared(&next.prepared);
    }
    vTaskDelete(NULL);
}

static bool play_segment_pcm(const story_pcm_t *next, bool media_story,
                             size_t *prefix_to_skip, bool *playing)
{
    const size_t trim = *prefix_to_skip < next->count ? *prefix_to_skip : next->count;
    *prefix_to_skip -= trim;
    if (next->segment_end && *prefix_to_skip) return false;
    const size_t count = next->count - trim;
    if (count && !*playing) *playing = speaker_start();
    g_account_media = media_story;
    const bool written = !count || (*playing && pcm_cb(next->samples + trim, count, NULL) == 0);
    g_account_media = false;
    if (written && media_story && next->segment_end) {
        ++g_media_position.segment;
        g_media_position.samples = 0;
    }
    return written;
}

static bool play_voice(const char *path, const char *text, bool *natural)
{
    if (natural) *natural = false;
    FILE *f = path ? fopen(path, "rb") : NULL;
    if (path && !f) { ESP_LOGE(TAG, "STORY_OPEN_FAIL %s", path); return false; }
    story_pipe_t pipe = {
        .file = f,
        .line = f ? heap_caps_malloc(65536, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) : NULL,
        .text = text,
        .mel = xQueueCreate(1, sizeof(story_mel_t)),
        .pcm = xQueueCreate(3, sizeof(story_pcm_t)),
        .skip_segments = path && g_media_playing ? g_media_position.segment : 0,
    };
    bool playing = false;
    bool completed = false;
    const bool media_story = path && g_media_playing;
    size_t prefix_to_skip = media_story ? g_media_position.samples : 0;
    const uint32_t initial_segment = pipe.skip_segments;
    int spoken = 0;
    int64_t largest_wait_us = 0;
    int64_t first_segment_wait_us = 0;
    const int64_t began = esp_timer_get_time();
    const UBaseType_t saved_priority = uxTaskPriorityGet(NULL);
    if ((f && !pipe.line) || !pipe.mel || !pipe.pcm) goto done;
    g_playing = true;
    g_first_pcm_us = 0;
    /* I2S writes block when DMA is full, leaving CPU0 available to the DSP.
     * A ready-to-write consumer must preempt the DSP before DMA drains. */
    vTaskPrioritySet(NULL, 6);
    if (xTaskCreatePinnedToCore(story_dsp_task, "story_dsp", 8192, &pipe, 5, NULL, 0) != pdPASS)
        goto done;
    if (xTaskCreatePinnedToCore(story_front_task, "story_front", 8192, &pipe, 5, NULL, 1) != pdPASS) {
        const story_mel_t end = {.end = true};
        xQueueSend(pipe.mel, &end, portMAX_DELAY);
    }
    for (;;) {
        const int64_t wait_start = esp_timer_get_time();
        story_pcm_t next;
        xQueueReceive(pipe.pcm, &next, portMAX_DELAY);
        const int64_t wait_us = esp_timer_get_time() - wait_start;
        if (next.end) {
            completed = next.natural && !story_cancelled() && !prefix_to_skip &&
                        (spoken > 0 || (media_story && initial_segment > 0));
            break;
        }
        if (!story_cancelled()) {
            if (spoken && wait_us > largest_wait_us) largest_wait_us = wait_us;
            if (playing && next.first_segment && wait_us > first_segment_wait_us)
                first_segment_wait_us = wait_us;
            if (!playing && next.first_segment)
                ESP_LOGI(TAG, "STORY_START_PREFILL samples=%zu wait_ms=%lld", next.count,
                         (long long)(wait_us / 1000));
            if (play_segment_pcm(&next, media_story, &prefix_to_skip, &playing)) {
                if (next.segment_end) {
                    ++spoken;
                    ESP_LOGI(TAG, "STORY_PIPE_SEG seg=%d samples=%zu wait_ms=%lld",
                             spoken, next.count, (long long)(wait_us / 1000));
                }
            } else {
                g_stop = true;
            }
        }
        heap_caps_free(next.samples);
    }

done:
    if (media_story && playing &&
        (completed || atomic_load(&g_media_interrupt) == M31_PLAY_CONTROL_PAUSE ||
         media_button_pauses(g_btn_event, g_active_media_kind, g_talk_open))) {
        g_media_drained = drain_media(g_btn_event);
        completed = completed && g_media_drained && !output_cancelled();
    }
    if (text && playing && g_speaking && (completed || (g_talk_open &&
        (g_btn_event == EV_KEY1_SHORT || atomic_load(&g_media_interrupt) == M31_PLAY_CONTROL_PAUSE)))) {
        g_reply_drained = drain_media(g_btn_event);
        completed = completed && g_reply_drained;
    }
    speaker_stop();
    g_playing = false;
    if (pipe.mel) vQueueDelete(pipe.mel);
    if (pipe.pcm) vQueueDelete(pipe.pcm);
    heap_caps_free(pipe.line);
    if (f) fclose(f);
    if (natural) *natural = completed;
    ESP_LOGI(TAG, "STORY_PIPE_DONE spoken=%d natural=%d first_ms=%lld max_wait_ms=%lld first_segment_wait_ms=%lld",
             spoken, (int)completed,
             (long long)(g_first_pcm_us ? (g_first_pcm_us - began) / 1000 : -1),
             (long long)(largest_wait_us / 1000), (long long)(first_segment_wait_us / 1000));
    vTaskPrioritySet(NULL, saved_priority);
    return text ? completed : spoken > 0;
}

static bool play_story(const char *path, bool *natural)
{
    return play_voice(path, NULL, natural);
}

static bool listen_once(void);
static void run_dialogue(const char *source);

static bool media_monitor_cancelled(void *user)
{
    (void)user;
    return !atomic_load(&g_monitor_active) ||
           (!atomic_load(&g_media_audible) && !g_speaking) || output_cancelled();
}

static void media_monitor_task(void *arg)
{
    (void)arg;
    enum { CAPTURE_MS = 2200, CAPTURE_SAMPLES = 16000 * CAPTURE_MS / 1000 };
    int16_t *pcm = heap_caps_malloc(CAPTURE_SAMPLES * sizeof(*pcm),
                                    MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!pcm) ESP_LOGE(TAG, "MEDIA_MONITOR_BUFFER_FAIL");
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        while (pcm && atomic_load(&g_monitor_active) && !output_cancelled()) {
            if (!atomic_load(&g_media_audible) && !g_speaking) {
                vTaskDelay(pdMS_TO_TICKS(20));
                continue;
            }
            bool voiced = false;
            g_mic.short_control = true;
            const int count = m31_mic_capture_cancellable(&g_mic, pcm, CAPTURE_SAMPLES, CAPTURE_MS,
                                                          &voiced, media_monitor_cancelled, NULL);
            g_mic.short_control = false;
            if (count <= 0 || !voiced || media_monitor_cancelled(NULL)) continue;
            char text[160] = {0};
            if (!m31_asr_client_transcribe(pcm, count, text, sizeof(text), NULL) ||
                media_monitor_cancelled(NULL)) continue;
            m31_light_cmd_t light = {0};
            m31_play_control_t command = m31_router_play_control(text, &light);
#ifdef M31_MEDIA_CANDIDATE
            if (command == M31_PLAY_CONTROL_NONE && strlen(text) <= 24 && text[0] &&
                !strstr(text, "not") && !strstr(text, "don") && !strstr(text, "never")) {
                const b3_cmd_result_t guess = m31_asr_b3_command();
                if (guess.valid && guess.score >= -1.2f && guess.margin >= 0.65f) {
                    if (guess.best == B3_CMD_STOP && !strncmp(text, "st", 2)) {
                        command = M31_PLAY_CONTROL_PAUSE;
                    } else if (guess.best == B3_CMD_BYE &&
                               (!strncmp(text, "good", 4) || !strncmp(text, "by", 2))) {
                        command = M31_PLAY_CONTROL_CLOSE;
                    } else if (strstr(text, "light") &&
                               (guess.best == B3_CMD_LIGHTS_ON || guess.best == B3_CMD_LIGHTS_OFF)) {
                        command = M31_PLAY_CONTROL_LIGHT;
                        light.kind = guess.best == B3_CMD_LIGHTS_ON ? M31_LIGHT_CMD_ON : M31_LIGHT_CMD_OFF;
                    }
                }
            }
#endif
            ESP_LOGI(TAG, "PLAYBACK_LISTEN control=%d text=\"%s\"", (int)command, text);
            if (command == M31_PLAY_CONTROL_LIGHT) {
                if (m31_light_apply(&light)) ESP_LOGI(TAG, "PLAYBACK_LIGHT kind=%d", (int)light.kind);
            } else if (command == M31_PLAY_CONTROL_PAUSE || command == M31_PLAY_CONTROL_CLOSE) {
                atomic_store(&g_media_interrupt, command);
                ESP_LOGI(TAG, "PLAYBACK_VOICE_CONTROL command=%d", (int)command);
                break;
            }
        }
        xSemaphoreGive(g_monitor_done);
    }
}

/* One capture/ASR owner across media, ordinary replies and the next listen.
 * Keep the existing low-priority monitor and bounded 2.2-second capture. DSP
 * and frontend scheduling are unchanged; live latency/underruns need checking. */
static void playback_monitor_start(void)
{
    if (!g_monitor_task) return;
    atomic_store(&g_monitor_active, true);
    xTaskNotifyGive(g_monitor_task);
}

static void playback_monitor_stop(void)
{
    if (!g_monitor_task) return;
    atomic_store(&g_monitor_active, false);
    atomic_store(&g_media_audible, false);
    xSemaphoreTake(g_monitor_done, portMAX_DELAY);
}

static bool play_entry(const m31_media_entry_t *e, bool continuous, media_position_t start)
{
    if (!e) return false;
    char path[256];
    snprintf(path, sizeof(path), "%s/%s", TF_ROOT, e->path);
    const m31_light_media_t light = e->kind == M31_KIND_STORY ? M31_MEDIA_STORY : M31_MEDIA_MUSIC;
    ESP_LOGI(TAG, "PLAY kind=%d id=%u path=%s continuous=%d segment=%" PRIu32 " offset=%zu",
             e->kind, e->number, path, (int)continuous, start.segment, start.samples);
    const bool preserve_failed_resume = g_bookmark.valid &&
        g_bookmark.item.kind == e->kind && g_bookmark.item.number == e->number &&
        g_bookmark.position.segment == start.segment && g_bookmark.position.samples == start.samples &&
        g_bookmark.continuous == continuous;
    const bool resume_wait = g_wait_voice_resume;
    g_bookmark.valid = false;
    g_wait_voice_resume = false;
    g_paused_reply[0] = 0;
    g_active_media_kind = e->kind;
    g_media_position = start;
    g_media_drained = false;
    atomic_store(&g_media_interrupt, M31_PLAY_CONTROL_NONE);
    m31_light_media(light, start.segment || start.samples ? M31_MEDIA_RESUME : M31_MEDIA_START);
    g_media_playing = true;
    note_activity();
    playback_monitor_start();
    bool natural = false;
    if (e->kind == M31_KIND_STORY) play_story(path, &natural);
    else play_wav(path, &natural);
    playback_monitor_stop();
    g_media_playing = false;
    note_activity();
    const int interrupt = atomic_exchange(&g_media_interrupt, M31_PLAY_CONTROL_NONE);
    m31_light_event_t event = natural || g_btn_event ? M31_MEDIA_STOP : M31_MEDIA_ERROR;
    const int pause_button = g_btn_event;
    const bool button_pause = media_button_pauses(pause_button, e->kind, g_talk_open);
    if (!natural && (button_pause || (interrupt == M31_PLAY_CONTROL_PAUSE && !pause_button))) {
        if (button_pause) g_pause_button_consumed = pause_button;
        if (g_media_drained || (g_media_position.segment == start.segment &&
                               g_media_position.samples == start.samples)) {
            g_bookmark.item = *e;
            g_bookmark.position = g_media_position;
            g_bookmark.continuous = continuous;
            g_bookmark.valid = true;
            g_wait_voice_resume = !g_talk_open && !button_pause;
            ESP_LOGI(TAG, "MEDIA_BOOKMARK kind=%d id=%u segment=%" PRIu32 " offset=%zu continuous=%d",
                     e->kind, e->number, g_media_position.segment, g_media_position.samples, (int)continuous);
            event = M31_MEDIA_PAUSE;
        } else {
            ESP_LOGW(TAG, "MEDIA_BOOKMARK_DRAIN_FAILED kind=%d id=%u", e->kind, e->number);
        }
        if (g_talk_open) {
            const m31_light_cmd_t auto_light = {.kind = M31_LIGHT_CMD_AUTO};
            m31_light_apply(&auto_light);
            event = M31_MEDIA_STOP;
        }
        g_stop = false;
        m31_router_cancel_pending();
    } else if (interrupt == M31_PLAY_CONTROL_CLOSE && !g_btn_event) {
        g_talk_open = false;
        g_stop = false;
        m31_router_cancel_pending();
        m31_holiday_clear();
        event = M31_MEDIA_STOP;
    } else if (!natural && !g_btn_event && interrupt == M31_PLAY_CONTROL_NONE && preserve_failed_resume) {
        g_bookmark.item = *e;
        g_bookmark.position = start;
        g_bookmark.continuous = continuous;
        g_bookmark.valid = true;
        g_wait_voice_resume = resume_wait;
        g_stop = false;
        event = M31_MEDIA_PAUSE;
        ESP_LOGW(TAG, "MEDIA_RESUME_FAILED bookmark_preserved=1 kind=%d id=%u segment=%" PRIu32 " offset=%zu",
                 e->kind, e->number, start.segment, start.samples);
    }
    m31_light_media(light, event);
    m31_light_dialogue(g_talk_open ? M31_DIALOGUE_IDLE : M31_DIALOGUE_OFF);
    ESP_LOGI(TAG, "PLAY_DONE kind=%d id=%u natural=%d stop=%d ev=%d",
             e->kind, e->number, (int)natural, (int)g_stop, (int)g_btn_event);
    return natural && interrupt == M31_PLAY_CONTROL_NONE && !g_btn_event;
}

static void play_catalog_from(uint8_t kind, uint16_t number, media_position_t start)
{
    m31_media_entry_t e;
    if (!m31_media_find(kind, number, &e)) {
        ESP_LOGW(TAG, "MEDIA_FIND_FAIL kind=%u id=%u", (unsigned)kind, (unsigned)number);
        return;
    }
    while (!g_stop && !g_btn_event) {
        if (kind == M31_KIND_MUSIC) g_current_music = e.number;
        else g_current_story = e.number;
        bool natural = play_entry(&e, true, start);
        start = (media_position_t){0};
        m31_router_note_played(&e);
        if (!natural || g_stop || g_btn_event) return;
        if (!m31_media_next(kind, e.number, &e)) return;
        ESP_LOGI(TAG, "%s_AUTO_NEXT %u", kind == M31_KIND_MUSIC ? "MUSIC" : "STORY", (unsigned)e.number);
    }
}

static bool wait_playback_stopped(void)
{
    g_stop = true;
    for (int i = 0; i < 100 && g_playing; ++i) vTaskDelay(pdMS_TO_TICKS(10));
    g_stop = false;
    return !g_playing;
}

static void play_next_story(void)
{
    if (!wait_playback_stopped()) return;
    uint16_t next = g_current_story ? (uint16_t)(g_current_story + 1) : 1;
    if (next > 1500) next = 1;
    play_catalog_from(M31_KIND_STORY, next, (media_position_t){0});
}

static void play_next_music(void)
{
    if (!wait_playback_stopped()) return;
    uint16_t next = g_current_music ? (uint16_t)(g_current_music + 1) : 1;
    if (next > 150) next = 1;
    play_catalog_from(M31_KIND_MUSIC, next, (media_position_t){0});
}

static void play_voice_item(const m31_media_entry_t *item, media_position_t start)
{
    if (item->kind == M31_KIND_STORY) g_current_story = item->number;
    else g_current_music = item->number;
    const bool natural = play_entry(item, false, start);
    m31_router_note_played(item);
    if (natural && g_talk_open && !g_stop && !g_btn_event) {
        ESP_LOGI(TAG, "VOICE_MEDIA_RETURN_LISTEN kind=%u id=%u",
                 (unsigned)item->kind, (unsigned)item->number);
        speak("I am listening.");
        g_voice_media_finished = true;
    }
}

static void resume_bookmark(void)
{
    if (!g_bookmark.valid || g_btn_event) return;
    const m31_media_entry_t item = g_bookmark.item;
    const media_position_t position = g_bookmark.position;
    const bool continuous = g_bookmark.continuous;
    g_stop = false;
    ESP_LOGI(TAG, "MEDIA_RESUME kind=%d id=%u segment=%" PRIu32 " offset=%zu continuous=%d",
             item.kind, item.number, position.segment, position.samples, (int)continuous);
    if (continuous) play_catalog_from(item.kind, item.number, position);
    else play_voice_item(&item, position);
}

static void handle_route(const m31_route_t *r)
{
    if (!r) return;
    ESP_LOGI(TAG, "ROUTE decision=%s action=%d speak=%s", r->decision ? r->decision : "?", r->action, r->speak);
    if (r->action == M31_ACT_STOP) {
        g_bookmark.valid = false;
        g_paused_reply[0] = 0;
        m31_router_cancel_pending();
        g_stop = true;
        speak(r->speak);
        g_talk_open = false;
        m31_holiday_clear();
        return;
    }
    if (r->action == M31_ACT_SPEAK || r->action == M31_ACT_CONFIRM) {
        speak(r->speak);
        return;
    }
    if (r->action == M31_ACT_LIGHT) {
        m31_light_apply(&r->light);
        return;
    }
    if (r->action == M31_ACT_PLAY && r->has_media) {
        play_voice_item(&r->media, (media_position_t){0});
        return;
    }
}

#ifdef M31_MIC_LOOPBACK
/* Replay for the developer, not for the child: estimate the electrical noise
 * floor (20th percentile of 20 ms frame RMS), soft-gate everything near it and
 * normalise the rest to 22000, so speech is audible above the hiss. */
static void replay_capture_local(const int16_t *pcm, int samples)
{
    if (samples <= 0) return;
    int peak = 0;
    for (int i = 0; i < samples; ++i) {
        const int v = pcm[i];
        const int level = v < 0 ? -v : v;
        if (level > peak) peak = level;
    }
    if (!peak || g_btn_event || !speaker_start()) return;

    enum { FRAME = 320, MAX_FRAMES = 512 };
    static int frames[MAX_FRAMES];
    int nf = 0;
    for (int s = 0; s + FRAME <= samples && nf < MAX_FRAMES; s += FRAME) {
        double sum = 0;
        for (int k = 0; k < FRAME; ++k) {
            const int v = pcm[s + k];
            sum += (double)v * v;
        }
        frames[nf++] = (int)sqrt(sum / FRAME);
    }
    int floor_rms = 0;
    if (nf >= 8) {
        const int want = nf / 5;
        for (int a = 0; a <= want; ++a) {
            int best = a;
            for (int b = a + 1; b < nf; ++b) if (frames[b] < frames[best]) best = b;
            const int t = frames[a]; frames[a] = frames[best]; frames[best] = t;
        }
        floor_rms = frames[want];
    }

    int gain_q8 = 22000 * 256 / peak;
    if (gain_q8 > 4096) gain_q8 = 4096;
    if (gain_q8 < 1) gain_q8 = 1;
    const float gate_lo = (float)floor_rms * 1.5f;
    const float gate_hi = (float)floor_rms * 4.0f;
    ESP_LOGI(TAG, "MIC_LOCAL_REPLAY samples16k=%d gain_q8=%d peak=%d floor=%d gate=%d..%d",
             samples, gain_q8, peak, floor_rms, (int)gate_lo, (int)gate_hi);
    int16_t block[CHUNK];
    float env = 0.0f;
    const int output_samples = samples * 3 / 2;
    for (int i = 0; i < output_samples;) {
        const int count = output_samples - i < CHUNK ? output_samples - i : CHUNK;
        for (int j = 0; j < count; ++j) {
            const int twice = 2 * (i + j);
            const int at = twice / 3;
            const int fraction = twice % 3;
            const int next = at + 1 < samples ? at + 1 : at;
            const int value = (pcm[at] * (3 - fraction) + pcm[next] * fraction) / 3;
            const float a = (float)(value < 0 ? -value : value);
            env = a > env ? a : env * 0.9995f;
            float gate = 1.0f;
            if (env < gate_hi && gate_hi > gate_lo) {
                gate = 0.25f + 0.75f * (env - gate_lo) / (gate_hi - gate_lo);
                if (gate < 0.25f) gate = 0.25f;
            }
            const int scaled = value * gain_q8 / 256;
            const int out = (int)((float)scaled * gate);
            block[j] = (int16_t)(out > 32767 ? 32767 : out < -32768 ? -32768 : out);
        }
        if (!write_pcm(block, count)) break;
        i += count;
    }
    speaker_stop();
}
#endif

#ifdef M31_MIC_DUMP
/* Goertzel band probe: tells hum (50/100/150 Hz) apart from broadband hiss and
 * shows how much of the capture really sits in the 300-3400 Hz speech band. */
static void log_bands(const int16_t *pcm, int samples)
{
    static const int freqs[] = {50, 100, 150, 200, 300, 400, 600, 800, 1200, 1600, 2400, 3200, 4000, 6000};
    const int nf = (int)(sizeof(freqs) / sizeof(freqs[0]));
    char line[320];
    int used = snprintf(line, sizeof(line), "MIC_BANDS n=%d", samples);
    for (int fi = 0; fi < nf; ++fi) {
        const float w = 2.0f * (float)M_PI * (float)freqs[fi] / 16000.0f;
        const float coeff = 2.0f * cosf(w);
        float s1 = 0, s2 = 0;
        for (int i = 0; i < samples; ++i) {
            const float s0 = (float)pcm[i] + coeff * s1 - s2;
            s2 = s1;
            s1 = s0;
        }
        const float power = s1 * s1 + s2 * s2 - coeff * s1 * s2;
        const float amp = sqrtf(power > 0 ? power : 0) * 2.0f / (float)samples;
        used += snprintf(line + used, sizeof(line) - used, " f%d=%d", freqs[fi], (int)amp);
    }
    ESP_LOGI(TAG, "%s", line);
}

static void dump_capture(const int16_t *pcm, int samples)
{
    int64_t sum = 0;
    int peak = 0;
    int zc = 0;
    int prev = 0;
    for (int i = 0; i < samples; ++i) {
        const int v = pcm[i];
        sum += v;
        const int a = v < 0 ? -v : v;
        if (a > peak) peak = a;
        if (i && ((v >= 0) != (prev >= 0))) ++zc;
        prev = v;
    }
    const double mean = samples ? (double)sum / samples : 0.0;
    double ac = 0;
    for (int i = 0; i < samples; ++i) {
        const double d = pcm[i] - mean;
        ac += d * d;
    }
    const int ac_rms = samples ? (int)sqrt(ac / samples) : 0;
    ESP_LOGI(TAG, "MIC_DUMP_STATS samples=%d dc=%d peak=%d ac_rms=%d zc=%d",
             samples, (int)mean, peak, ac_rms, zc);
    log_bands(pcm, samples);
    const int cap = samples > 3 * 16000 ? 3 * 16000 : samples;
    const size_t bytes = (size_t)cap * sizeof(int16_t);
    unsigned char b64[160];
    ESP_LOGI(TAG, "MIC_DUMP_BEGIN samples=%d", cap);
    size_t off = 0;
    while (off < bytes) {
        size_t chunk = bytes - off;
        if (chunk > 96) chunk = 96;
        size_t olen = 0;
        if (mbedtls_base64_encode(b64, sizeof(b64), &olen, (const unsigned char *)pcm + off, chunk) != 0) break;
        b64[olen] = '\0';
        ESP_LOGI(TAG, "MIC_DUMP %04u %s", (unsigned)(off / 96), (const char *)b64);
        off += chunk;
    }
    ESP_LOGI(TAG, "MIC_DUMP_END");
}
#endif

#if defined(M31_MIC_GAIN_SWEEP) || defined(M31_MIC_SWEEP_AUTO) || defined(M31_MIC_TONE_SWEEP)
static const audio_codec_ctrl_if_t *g_ctrl_if;
#endif

#ifdef M31_MIC_GAIN_SWEEP

/* 0..7 -> 0/6/12/18/24/30/36/42 dB.  Bit 5 is the ADC LRCK-sync bit that the
 * driver's own init also sets; keep it and only touch the 3 scale bits. */
static void set_adc_gain_code(int code)
{
    if (!g_ctrl_if) return;
    int v = 0;
    if (g_ctrl_if->read_reg(g_ctrl_if, 0x16, 1, &v, 1) != ESP_CODEC_DEV_OK) return;
    v = (v & ~7) | (code & 7) | (1 << 5);
    if (g_ctrl_if->write_reg(g_ctrl_if, 0x16, 1, &v, 1) != ESP_CODEC_DEV_OK) return;
    ESP_LOGI(TAG, "MIC_GAIN_SET code=%d reg16=0x%02X", code & 7, v & 0xFF);
}
#endif

#if defined(M31_MIC_SWEEP_AUTO) || defined(M31_MIC_TONE_SWEEP)
/* Register-only noise sweep: no human speech needed.  For every (analog PGA,
 * digital ADC gain, DAC mute) combination we record 1.5 s of silence and log
 * rms/peak/block-rms spread, so the source of the board hiss can be located
 * from the serial log alone. */
static void sweep_reg(uint8_t reg, uint8_t mask, uint8_t value)
{
    if (!g_ctrl_if) return;
    int v = 0;
    if (g_ctrl_if->read_reg(g_ctrl_if, reg, 1, &v, 1) != ESP_CODEC_DEV_OK) {
        ESP_LOGW(TAG, "SWEEP_REG_READ_FAIL reg=0x%02X", reg);
        return;
    }
    v = (v & ~(int)mask) | (value & mask);
    if (g_ctrl_if->write_reg(g_ctrl_if, reg, 1, &v, 1) != ESP_CODEC_DEV_OK) {
        ESP_LOGW(TAG, "SWEEP_REG_WRITE_FAIL reg=0x%02X val=0x%02X", reg, v & 0xFF);
        return;
    }
    int back = 0;
    if (g_ctrl_if->read_reg(g_ctrl_if, reg, 1, &back, 1) == ESP_CODEC_DEV_OK)
        ESP_LOGI(TAG, "SWEEP_REG reg=0x%02X val=0x%02X", reg, back & 0xFF);
}
#endif

#ifdef M31_MIC_SWEEP_AUTO
static void mic_sweep_auto(void)
{
    enum { SWEEP_SAMPLES = 16000 * 3 / 2 };
    int16_t *buf = heap_caps_malloc(SWEEP_SAMPLES * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!buf) { ESP_LOGE(TAG, "SWEEP_NOBUF"); return; }
    static const struct { uint8_t pga; uint8_t code; bool mute; const char *name; } cfgs[] = {
        {0x00, 0, false, "A_min_pga_min_dig"},
        {0x00, 7, false, "B_min_pga_max_dig"},
        {0x1A, 0, false, "C_pga_default_dig0"},
        {0x1A, 7, false, "D_pga_default_dig42"},
        {0x1F, 0, false, "E_pga_max_dig0"},
        {0x1A, 7, true,  "F_baseline_dac_muted"},
    };
    ESP_LOGW(TAG, "SWEEP_BEGIN cfgs=%d samples=%d", (int)(sizeof(cfgs) / sizeof(cfgs[0])), SWEEP_SAMPLES);
    speaker_stop();
    for (size_t i = 0; i < sizeof(cfgs) / sizeof(cfgs[0]); ++i) {
        sweep_reg(0x14, 0x1F, cfgs[i].pga);
        sweep_reg(0x16, 0x07, cfgs[i].code);
        sweep_reg(0x31, 0x60, cfgs[i].mute ? 0x60 : 0x00);
        vTaskDelay(pdMS_TO_TICKS(400));
        bool voiced = false;
        int n = m31_mic_capture(&g_mic, buf, SWEEP_SAMPLES, 1500, &voiced);
        if (n <= 0) {
            ESP_LOGW(TAG, "SWEEP cfg=%s pga=0x%02X code=%d mute=%d samples=0",
                     cfgs[i].name, cfgs[i].pga, cfgs[i].code, (int)cfgs[i].mute);
            continue;
        }
        int peak = 0;
        double sum = 0;
        for (int k = 0; k < n; ++k) {
            const int a = buf[k] < 0 ? -buf[k] : buf[k];
            if (a > peak) peak = a;
            sum += (double)buf[k] * buf[k];
        }
        int bmin = -1, bmax = 0;
        for (int f = 0; f + 240 <= n; f += 240) {
            double bs = 0;
            for (int k = 0; k < 240; ++k) bs += (double)buf[f + k] * buf[f + k];
            const int br = (int)sqrt(bs / 240.0);
            if (bmin < 0 || br < bmin) bmin = br;
            if (br > bmax) bmax = br;
        }
        ESP_LOGW(TAG, "SWEEP cfg=%s pga=0x%02X code=%d mute=%d samples=%d rms=%d peak=%d blk_min=%d blk_max=%d",
                 cfgs[i].name, cfgs[i].pga, cfgs[i].code, (int)cfgs[i].mute, n,
                 (int)sqrt(sum / n), peak, bmin, bmax);
    }
    sweep_reg(0x14, 0x1F, 0x1A);
    sweep_reg(0x16, 0x07, 7);
    sweep_reg(0x31, 0x60, 0x00);
    heap_caps_free(buf);
    ESP_LOGW(TAG, "SWEEP_DONE (restored pga=0x1A code=7 dac=on)");
}
#endif

#ifdef M31_MIC_TONE_SWEEP
/* Acoustic gain sweep: play a 1 kHz tone through the speaker and record it with
 * different analog PGA settings while the digital ADC gain stays at 0 dB.  This
 * separates "analog PGA works" from "digital gain only" and gives the real
 * capsule sensitivity, without asking a human to speak. */
static void tone_sweep(void)
{
    int16_t tone[CHUNK];
    int16_t cap[2 * CHUNK];
    int16_t *quiet = heap_caps_malloc(16000 * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!quiet) { ESP_LOGE(TAG, "TONESWEEP_NOBUF"); return; }
    for (int i = 0; i < CHUNK; ++i) {
        const double ph = 2.0 * 3.14159265358979323846 * 1000.0 * (double)i / (double)SAMPLE_RATE;
        tone[i] = (int16_t)lrint(6000.0 * sin(ph));
    }
    static const struct { uint8_t pga; uint8_t code; const char *name; } cfgs[] = {
        {0x00, 0, "pga00_dig0"},
        {0x0A, 0, "pga0A_dig0"},
        {0x14, 0, "pga14_dig0"},
        {0x1A, 0, "pga1A_dig0"},
        {0x1F, 0, "pga1F_dig0"},
        {0x1A, 7, "pga1A_dig42"},
    };
    ESP_LOGW(TAG, "TONESWEEP_BEGIN cfgs=%d", (int)(sizeof(cfgs) / sizeof(cfgs[0])));
    for (size_t c = 0; c < sizeof(cfgs) / sizeof(cfgs[0]); ++c) {
        sweep_reg(0x14, 0x1F, cfgs[c].pga);
        sweep_reg(0x16, 0x07, cfgs[c].code);
        speaker_stop();
        vTaskDelay(pdMS_TO_TICKS(150));
        bool voiced = false;
        const int qn = m31_mic_capture(&g_mic, quiet, 16000, 800, &voiced);
        int qpeak = 0;
        double qsum = 0;
        for (int i = 0; i < qn; ++i) {
            const int a = quiet[i] < 0 ? -quiet[i] : quiet[i];
            if (a > qpeak) qpeak = a;
            qsum += (double)quiet[i] * quiet[i];
        }
        const int qrms = qn > 0 ? (int)sqrt(qsum / qn) : 0;
        if (!speaker_start()) { ESP_LOGE(TAG, "TONESWEEP_PA_FAIL"); break; }
        for (int k = 0; k < 6; ++k) if (!write_pcm(tone, CHUNK)) break;
        double sum = 0;
        int peak = 0;
        long frames_total = 0;
        for (int k = 0; k < 16; ++k) {
            if (!write_pcm(tone, CHUNK)) break;
            size_t got = 0;
            if (i2s_channel_read(g_rx, cap, sizeof(cap), &got, 250) != ESP_OK) continue;
            const int frames = (int)(got / 4);
            for (int i = 0; i < frames; ++i) {
                const int v = cap[2 * i];
                const int a = v < 0 ? -v : v;
                if (a > peak) peak = a;
                sum += (double)v * v;
                ++frames_total;
            }
        }
        speaker_stop();
        const int rms = frames_total > 0 ? (int)sqrt(sum / frames_total) : 0;
        ESP_LOGW(TAG, "TONESWEEP cfg=%s pga=0x%02X code=%d quiet_rms=%d quiet_peak=%d tone_rms=%d tone_peak=%d frames=%ld",
                 cfgs[c].name, cfgs[c].pga, cfgs[c].code, qrms, qpeak, rms, peak, frames_total);
        vTaskDelay(pdMS_TO_TICKS(150));
    }
    sweep_reg(0x14, 0x1F, 0x1A);
    sweep_reg(0x16, 0x07, 7);
    heap_caps_free(quiet);
    ESP_LOGW(TAG, "TONESWEEP_DONE (restored pga=0x1A code=7)");
}
#endif

/* Conservative gate for the constrained re-scoring: the phrase must explain
 * most of the utterance, fit almost as well as the model's own best path, and
 * clearly beat every other command before it is allowed to replace the text.
 * A level gate comes first: on near-silent logits every phrase scores close to
 * zero and short words such as "no" used to win by accident. */
#ifndef M31_MEDIA_CANDIDATE
static bool kws_accept(const m31_kws_result_t *k)
{
    if (!k || !k->valid) return false;
    const int level = m31_asr_input_peak();
    if (level < 2500) {
        ESP_LOGW(TAG, "KWS_REJECT reason=level peak=%d kws=%s", level, k->text);
        return false;
    }
    if (k->coverage < 0.55f || k->per < -1.2f || k->margin < 0.45f) {
        ESP_LOGW(TAG, "KWS_REJECT reason=score kws=%s per=%.3f cov=%.2f margin=%.3f",
                 k->text, (double)k->per, (double)k->coverage, (double)k->margin);
        return false;
    }
    return true;
}
#endif

#ifdef M31_CAPTURE_SAVE
/* Diagnostic: keep the exact 16 kHz mono samples the ASR consumed, so a 1 m
 * human sample can be pulled off the TF card and replayed on the PC. */
static void capture_save(const int16_t *pcm, int samples)
{
    if (!g_sd_ok) { ESP_LOGW(TAG, "CAP_SAVE skip sd=0 samples=%d", samples); return; }
    if (!pcm || samples <= 0) { ESP_LOGW(TAG, "CAP_SAVE skip samples=%d", samples); return; }
    const char *path = TF_ROOT "/cap_last.pcm";
    FILE *f = fopen(path, "wb");
    if (!f) { ESP_LOGW(TAG, "CAP_SAVE_OPEN_FAIL path=%s", path); return; }
    const size_t wrote = fwrite(pcm, sizeof(*pcm), (size_t)samples, f);
    const int err = ferror(f);
    fclose(f);
    if (err || wrote != (size_t)samples) {
        ESP_LOGW(TAG, "CAP_SAVE_WRITE_FAIL wrote=%u samples=%d", (unsigned)wrote, samples);
        return;
    }
    ESP_LOGI(TAG, "CAP_SAVE path=%s samples=%d bytes=%u", path, samples, (unsigned)(wrote * sizeof(*pcm)));
}
#endif

#ifdef M31_MEDIA_CANDIDATE
static bool b3_media_words(const char *n)
{
    return strstr(n, "play") || strstr(n, "lay") || strstr(n, "music") ||
           strstr(n, "song") || strstr(n, "track") || strstr(n, "story") ||
           strstr(n, "tell") || strstr(n, "read") || strstr(n, "number");
}

static bool b3_negated(const char *text)
{
    char words[516];
    snprintf(words, sizeof(words), " %s ", text);
    return strstr(words, " no ") || strstr(words, " not ") || strstr(words, " never ") ||
           strstr(words, " dont ") || strstr(words, " don t ") || strstr(words, " cannot ");
}

static bool text_wants_music(const char *text)
{
    char n[256];
    m31_media_normalize(text ? text : "", n, sizeof(n));
    return strstr(n, "music") || strstr(n, "musi") || strstr(n, "musy") ||
           strstr(n, "song") || strstr(n, "tune");
}

static bool text_wants_story(const char *text)
{
    char n[256];
    m31_media_normalize(text ? text : "", n, sizeof(n));
    return strstr(n, "story") || strstr(n, "stori") || strstr(n, "stary") ||
           strstr(n, "tale");
}

/* Canonical text for B3 commands that the text router already understands.
 * Media commands (story/music) stay out: those must go through the offer and
 * confirmation flow, never straight to playback. */
static const char *b3_cmd_text(b3_cmd_t c)
{
    switch (c) {
    case B3_CMD_HELLO: return "hello";
    case B3_CMD_CAPS: return "what can you do";
    case B3_CMD_RIDDLE: return "play a riddle";
    case B3_CMD_STOP: return "stop";
    case B3_CMD_BYE: return "goodbye";
    case B3_CMD_LIGHTS_ON: return "turn on the lights";
    case B3_CMD_LIGHTS_OFF: return "turn off the lights";
    case B3_CMD_THANKS: return "thank you";
    case B3_CMD_CONTINUE: return "continue";
    default: return NULL;
    }
}

/* Acoustic fallback may only propose media, never execute playback controls,
 * lights, generic replies or knowledge answers. */
static bool b3_rescue(const char *text, bool music_context, uint64_t now_ms,
                      const b3_cmd_result_t *cmd, m31_route_t *out)
{
    char n[512];
    m31_media_normalize(text ? text : "", n, sizeof(n));
    if (!n[0] || b3_negated(n)) return false;
    const bool by = strstr(n, " by ") != NULL;
    const bool story_ctx = strstr(n, "story") != NULL;
    const bool media_ctx = music_context || b3_media_words(n) || by;
    b3_cmd_result_t c = {0};
    if (cmd) c = *cmd;
    if (c.denial_gap < 0.55f) return false;
    /* The B3 command rescorer already logged why a command was rejected.  A
     * music-class win with a weak margin is still allowed to open a yes/no
     * offer (never to play): that is what recovers far-field "play a song"
     * without risking an immediate false playback. */
    const bool weak_music = !c.valid && c.best == B3_CMD_MUSIC &&
                            c.score <= -1.5f && c.margin >= 0.20f &&
                            c.denial_gap >= 0.55f && m31_asr_input_peak() >= 2500;
    if (!c.valid && !weak_music) return false;
    b3_title_result_t t;
    b3_author_result_t a;
    memset(&t, 0, sizeof(t));
    memset(&a, 0, sizeof(a));
    /* A story class wins over titles: "play a story" must never be rescued as
     * a music title just because the transcript lost the word story. */
    const bool story_class = c.valid && c.best == B3_CMD_STORY;
    if (media_ctx && !story_ctx && !story_class) t = m31_asr_b3_title();
    if (by) a = m31_asr_b3_author();
    if (t.valid && (!a.valid || t.author == a.index)) {
        if (m31_router_offer_acoustic_title(M31_KIND_MUSIC, t.number, now_ms, out)) {
            ESP_LOGI(TAG, "KWS_B3_ACCEPT kind=title number=%u name=\"%s\" score=%.3f",
                     t.number, t.name, (double)t.score);
            return true;
        }
    }
    if (a.valid && m31_router_offer_acoustic_author(a.name, now_ms, out)) {
        ESP_LOGI(TAG, "KWS_B3_ACCEPT kind=author idx=%u name=\"%s\" score=%.3f",
                 a.index, a.name, (double)a.score);
        return true;
    }
    if (music_context && !weak_music) return false;
    if (c.best == B3_CMD_MUSIC || c.best == B3_CMD_STORY) {
        if (!media_ctx && !weak_music && c.score < -1.5f) return false;
        const uint8_t kind = c.best == B3_CMD_MUSIC ? M31_KIND_MUSIC : M31_KIND_STORY;
        if (!m31_router_offer_acoustic_media_rescued(kind, now_ms, out)) return false;
        ESP_LOGI(TAG, "KWS_B3_ACCEPT kind=%s class=%d score=%.3f weak=%d",
                 kind == M31_KIND_MUSIC ? "music" : "story", (int)c.best, (double)c.score,
                 (int)weak_music);
        return true;
    }
    return false;
}
#endif

#ifdef M31_PCM_AB
enum { PCM_AB_PER_PHASE = 6, PCM_AB_TURNS = 2 * PCM_AB_PER_PHASE };
static unsigned pcm_ab_turn;

static void pcm_ab_export(const int16_t *pcm, int raw_samples, int start, int cropped)
{
    const unsigned turn = pcm_ab_turn + 1;
    const size_t bytes = (size_t)raw_samples * sizeof(*pcm);
    unsigned char b64[257];
    ESP_LOGI(TAG, "PCM_AB_BEGIN turn=%u raw=%d start=%d cropped=%d", turn, raw_samples, start, cropped);
    for (size_t off = 0; off < bytes; off += 192) {
        const size_t remaining = bytes - off;
        const size_t chunk = remaining < 192 ? remaining : 192;
        size_t written = 0;
        if (mbedtls_base64_encode(b64, sizeof(b64), &written, (const unsigned char *)pcm + off, chunk)) {
            ESP_LOGE(TAG, "PCM_AB_EXPORT_FAIL turn=%u", turn);
            return;
        }
        ESP_LOGI(TAG, "PCM_AB_DATA %u %u %.*s", turn, (unsigned)off, (int)written, (const char *)b64);
    }
    ESP_LOGI(TAG, "PCM_AB_END turn=%u", turn);
}

static bool listen_pcm_ab(int16_t *pcm)
{
    static const char *const prompts[PCM_AB_PER_PHASE] = {
        "silence", "play some music", "play a story",
        "do not play music", "hello", "what can you do"
    };
    const unsigned index = pcm_ab_turn % PCM_AB_PER_PHASE;
    const bool ring_on = pcm_ab_turn >= PCM_AB_PER_PHASE;
    if (index == 0) {
        const m31_light_cmd_t light = { .kind = ring_on ? M31_LIGHT_CMD_AUTO : M31_LIGHT_CMD_OFF };
        m31_light_apply(&light);
        m31_light_bench_set(M31_LIGHT_BENCH_NORMAL);
        vTaskDelay(pdMS_TO_TICKS(160));
        if (!ring_on) {
            m31_light_bench_set(M31_LIGHT_BENCH_STOP);
            vTaskDelay(pdMS_TO_TICKS(80));
        }
    }
    m31_light_dialogue(M31_DIALOGUE_LISTEN);
    ESP_LOGI(TAG, "PCM_AB_READY turn=%u ring=%s prompt=%s", pcm_ab_turn + 1,
             ring_on ? "on" : "off", prompts[index]);
    g_mic.keep_uncropped = true;
    bool voiced = false;
    const int samples = m31_mic_capture_cancellable(&g_mic, pcm, 16000 * 8, 8000, &voiced,
                                                    tts_cancel_requested, NULL);
    g_mic.keep_uncropped = false;
    if (g_btn_event || g_mic.capture_samples <= 0) return false;
    m31_light_dialogue(M31_DIALOGUE_THINK);
    char text[256] = {0};
    const bool ok = voiced && samples > 0 &&
        m31_asr_client_transcribe(pcm + g_mic.crop_start, samples, text, sizeof(text), NULL);
    m31_route_t route = {0};
    m31_router_init();
    const bool handled = ok && m31_router_handle(text, esp_timer_get_time() / 1000, &route);
    ESP_LOGI(TAG, "PCM_AB_RESULT turn=%u asr_ok=%d route=%s text=%s", pcm_ab_turn + 1,
             (int)ok, handled ? route.decision : "-", text);
    pcm_ab_export(pcm, g_mic.capture_samples, g_mic.crop_start, samples);
    ++pcm_ab_turn;
    if (pcm_ab_turn == PCM_AB_TURNS) ESP_LOGI(TAG, "PCM_AB_DONE turns=%u", pcm_ab_turn);
    return true;
}
#endif

static bool listen_once(void)
{
    int16_t *pcm = heap_caps_malloc(16000 * 8 * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!pcm) { ESP_LOGE(TAG, "MIC_BUF_FAIL"); return false; }
    bool voiced = false;
    speaker_stop();
#ifdef M31_PCM_AB
    const bool captured = pcm_ab_turn < PCM_AB_TURNS && listen_pcm_ab(pcm);
    heap_caps_free(pcm);
    return captured;
#endif
#ifdef M31_MIC_GAIN_SWEEP
    /* Rotate 42/18/6 dB so the same words can be compared across gains. */
    static const int gain_codes[3] = {7, 3, 1};
    static int gain_cycle = 0;
    set_adc_gain_code(gain_codes[gain_cycle % 3]);
    gain_cycle++;
#endif
    ESP_LOGI(TAG, "MIC_START max_samples=%d max_ms=%d", 16000 * 8, 8000);
    m31_light_dialogue(M31_DIALOGUE_LISTEN);
    int n = m31_mic_capture_cancellable(&g_mic, pcm, 16000 * 8, 8000, &voiced,
                                        tts_cancel_requested, NULL);
    m31_light_dialogue(M31_DIALOGUE_THINK);
    ESP_LOGI(TAG, "LISTEN_END samples=%d voiced=%d", n, (int)voiced);
#ifdef M31_CAPTURE_SAVE
    capture_save(pcm, n);
#endif
    if (g_btn_event) {
        heap_caps_free(pcm);
        ESP_LOGI(TAG, "LISTEN_INTERRUPTED ev=%d", (int)g_btn_event);
        return false;
    }
#ifdef M31_MIC_DUMP
    if (n > 0) dump_capture(pcm, n);
#endif
    if (n <= 0 || !voiced) {
        ESP_LOGI(TAG, "LISTEN_SILENT standby=1");
        heap_caps_free(pcm);
        return false;
    }
#ifdef M31_MIC_LOOPBACK
    replay_capture_local(pcm, n);
    g_talk_open = false;
#endif
    char text[256] = {0};
    m31_asr_stats_t st = {0};
    if (!m31_asr_client_transcribe(pcm, n, text, sizeof(text), &st)) {
        ESP_LOGW(TAG, "LISTEN_ASR_FAIL");
        retry_prompt();
        heap_caps_free(pcm);
        return false;
    }
    heap_caps_free(pcm);
    if (g_btn_event) {
        ESP_LOGI(TAG, "LISTEN_INTERRUPTED ev=%d", (int)g_btn_event);
        return false;
    }
    ESP_LOGI(TAG, "LISTEN_TEXT \"%s\"", text);
#ifdef M31_MIC_LOOPBACK
    return text[0] != 0;
#endif
    m31_light_cmd_t transport_light = {0};
    const m31_play_control_t transport = m31_router_play_control(text, &transport_light);
    if (g_wait_voice_resume && !g_talk_open) {
        if (transport != M31_PLAY_CONTROL_NONE) note_activity();
        if (transport == M31_PLAY_CONTROL_RESUME) resume_bookmark();
        else if (transport == M31_PLAY_CONTROL_LIGHT) m31_light_apply(&transport_light);
        else if (transport == M31_PLAY_CONTROL_CLOSE) {
            g_bookmark.valid = false;
            g_wait_voice_resume = false;
            m31_light_media(M31_MEDIA_NONE, M31_MEDIA_STOP);
        }
        return transport != M31_PLAY_CONTROL_NONE;
    }
    if (transport == M31_PLAY_CONTROL_RESUME) {
        note_activity();
        if (resume_reply()) return true;
        if (g_bookmark.valid) resume_bookmark();
        else ESP_LOGI(TAG, "MEDIA_CONTINUE_IGNORED no_bookmark=1");
        return true;
    }
    if (transport == M31_PLAY_CONTROL_PAUSE && (g_bookmark.valid || g_paused_reply[0])) return true;
#ifdef M31_MEDIA_CANDIDATE
    const bool had_pending = m31_router_pending();
    const bool pending_music = m31_router_pending_music();
    const uint64_t now_ms = (uint64_t)(esp_timer_get_time() / 1000);
    m31_route_t r = {0};
    if (!text[0]) {
        ESP_LOGW(TAG, "LISTEN_ASR_BLANK");
        retry_prompt();
        return false;
    }
    bool handled = m31_router_handle(text, now_ms, &r);
    bool unclear = !handled || (r.decision && !strcmp(r.decision, "fallback.unclear"));
    if (unclear && (strstr(text, "number ") || strstr(text, "numb ") ||
                    strstr(text, "nunber "))) {
        ESP_LOGI(TAG, "MEDIA_NUMBER_UNRESOLVED");
        retry_prompt();
        return false;
    }
    /* Run the B3 command rescorer once per utterance.  Its result is also used
     * by b3_rescue() below, so the Viterbi pass is not repeated. */
    const b3_cmd_result_t b3cmd = m31_asr_b3_command();
    if (unclear && !had_pending && g_bookmark.valid &&
        b3cmd.valid && b3cmd.best == B3_CMD_CONTINUE &&
        b3cmd.score >= -1.2f && b3cmd.margin >= 0.65f && !b3_negated(text) &&
        (!strncmp(text, "cont", 4) || !strncmp(text, "conin", 5) || !strcmp(text, "cantiu"))) {
        ESP_LOGI(TAG, "MEDIA_ACOUSTIC_CONTINUE score=%.3f margin=%.3f", (double)b3cmd.score, (double)b3cmd.margin);
        resume_bookmark();
        return true;
    }
    /* Single-word commands ("hello", "stop", "lights off") never reached the
     * old multi-word guard.  Route a confident B3 command through the normal
     * text router; media classes (story/music) are deliberately absent from
     * b3_cmd_text() and still go through an offer + confirmation. */
    if (g_talk_open && !g_btn_event && unclear && !had_pending && !b3_negated(text)) {
        const char *canon = b3cmd.valid ? b3_cmd_text(b3cmd.best) : NULL;
        const bool light = b3cmd.best == B3_CMD_LIGHTS_OFF || b3cmd.best == B3_CMD_LIGHTS_ON;
        const bool harmless = b3cmd.best == B3_CMD_HELLO || b3cmd.best == B3_CMD_CAPS ||
                              b3cmd.best == B3_CMD_THANKS;
        if (canon && ((light && strstr(text, "light")) || (harmless && b3cmd.score >= -1.2f))) {
            m31_route_t rr = {0};
            if (m31_router_handle(canon, now_ms, &rr)) {
                r = rr;
                handled = true;
                unclear = false;
                ESP_LOGI(TAG, "KWS_B3_ACCEPT kind=cmd best=%d phrase=\"%s\" canon=[%s] score=%.3f margin=%.3f cov=%.2f",
                         (int)b3cmd.best, b3cmd.phrase ? b3cmd.phrase : "", canon,
                         (double)b3cmd.score, (double)b3cmd.margin, (double)b3cmd.coverage);
            }
        }
    }
    if (g_talk_open && !g_btn_event && unclear && !had_pending) {
        uint8_t kind = 0;
        if (text_wants_music(text)) kind = M31_KIND_MUSIC;
        else if (text_wants_story(text) && !strstr(text, " by ")) kind = M31_KIND_STORY;
        if (kind && m31_router_offer_acoustic_media(kind, text, now_ms, &r)) {
            ESP_LOGI(TAG, "MEDIA_WORD_RESCUE kind=%d text=[%s]", (int)kind, text);
            unclear = false;
        }
    }
    if (g_talk_open && !g_btn_event && unclear && (!had_pending || pending_music)) {
        const m31_acoustic_class_t offer = had_pending ? M31_ACOUSTIC_NONE : m31_asr_media_offer();
        if (!g_btn_event && offer != M31_ACOUSTIC_NONE) {
            const uint64_t offer_ms = (uint64_t)(esp_timer_get_time() / 1000);
            if (offer == M31_ACOUSTIC_CHOICE) {
                if (m31_router_ask_media_choice(text, offer_ms, &r)) unclear = false;
            } else {
                const uint8_t kind = offer == M31_ACOUSTIC_MUSIC ? M31_KIND_MUSIC : M31_KIND_STORY;
                if (m31_router_offer_acoustic_media(kind, text, offer_ms, &r)) unclear = false;
            }
        }
        if (!g_btn_event && unclear && b3_rescue(text, pending_music, now_ms, &b3cmd, &r)) unclear = false;
    }
    if (g_btn_event) return false;
    if (unclear) {
        retry_prompt();
        return false;
    }
    handle_route(&r);
    note_activity();
    g_retry_spoken = false;
    return true;
#else
    if (!text[0]) {
        const m31_kws_result_t *k = m31_asr_kws_result();
        if (kws_accept(k)) {
            ESP_LOGI(TAG, "KWS_ACCEPT asr=[%s] kws=%s per=%.3f cov=%.2f margin=%.3f", "", k->text,
                     (double)k->per, (double)k->coverage, (double)k->margin);
            snprintf(text, sizeof(text), "%s", k->text);
        } else {
            ESP_LOGW(TAG, "LISTEN_ASR_BLANK");
            retry_prompt();
            return false;
        }
    }
    const uint64_t now_ms = (uint64_t)(esp_timer_get_time() / 1000);
    m31_route_t r;
    bool handled = m31_router_handle(text, now_ms, &r);
    if (!handled || (r.decision && !strncmp(r.decision, "fallback", 8))) {
        const m31_kws_result_t *k = m31_asr_kws_result();
        if (kws_accept(k)) {
            ESP_LOGI(TAG, "KWS_ACCEPT asr=[%s] kws=%s per=%.3f cov=%.2f margin=%.3f", text, k->text,
                     (double)k->per, (double)k->coverage, (double)k->margin);
            snprintf(text, sizeof(text), "%s", k->text);
            handled = m31_router_handle(text, now_ms, &r);
        }
    }
    if (handled) handle_route(&r);
    return handled;
#endif
}

static void button_task(void *arg)
{
    (void)arg;
    bool p1 = false, p2 = false;
    int64_t t1 = 0, t2 = 0;
    for (;;) {
        int64_t now = esp_timer_get_time() / 1000;
        bool d1 = gpio_get_level(M31_KEY1_GPIO) == 0;
        bool d2 = gpio_get_level(M31_KEY2_GPIO) == 0;
        if (d1 && !p1) { p1 = true; t1 = now; }
        if (!d1 && p1) {
            p1 = false;
            g_btn_event = (now - t1 >= 600) ? EV_KEY1_LONG : EV_KEY1_SHORT;
        }
        if (d2 && !p2) { p2 = true; t2 = now; }
        if (!d2 && p2) {
            p2 = false;
            if (g_talk_open) {
                const m31_light_cmd_t light = {
                    .kind = now - t2 >= 600 ? M31_LIGHT_CMD_TOGGLE : M31_LIGHT_CMD_CYCLE,
                };
                m31_light_apply(&light);
            } else {
                g_btn_event = (now - t2 >= 600) ? EV_KEY2_LONG : EV_KEY2_SHORT;
            }
        }
        vTaskDelay(pdMS_TO_TICKS(10));
    }
}

static void run_dialogue(const char *source)
{
    g_retry_spoken = false;
    g_voice_media_finished = false;
    g_dialogue_running = true;
    m31_light_dialogue(M31_DIALOGUE_IDLE);
    ESP_LOGI(TAG, "DIALOGUE_RUN source=%s", source);
    /* Stay open across silent or misunderstood turns.  The retry
     * prompt is still enforced by retry_prompt(); the 2/5 minute idle timers
     * end the session or power the board down. */
    for (;;) {
        if (!g_talk_open || g_btn_event) break;
        if (idle_check()) break;
        if (listen_once()) {
            g_voice_media_finished = false;
        } else if (g_talk_open) {
            m31_light_dialogue(M31_DIALOGUE_IDLE);
        }
    }
    g_dialogue_running = false;
    m31_light_dialogue(g_talk_open ? M31_DIALOGUE_IDLE : M31_DIALOGUE_OFF);
    ESP_LOGI(TAG, "DIALOGUE_RUN_END source=%s talk=%d ev=%d", source,
             (int)g_talk_open, (int)g_btn_event);
}

static void handle_button(int ev)
{
    note_activity();
    if (ev == g_pause_button_consumed) {
        g_pause_button_consumed = EV_NONE;
        if (g_talk_open) run_dialogue("button_pause");
        return;
    }
    g_pause_button_consumed = EV_NONE;
    if (ev == EV_KEY1_LONG) {
        g_bookmark.valid = false;
        g_paused_reply[0] = 0;
        m31_router_cancel_pending();
        ESP_LOGI(TAG, "KEY1_LONG talk=%d playing=%d story=%u music=%u",
                 (int)g_talk_open, (int)g_playing, (unsigned)g_current_story, (unsigned)g_current_music);
        wait_playback_stopped();
        g_talk_open = !g_talk_open;
        if (g_talk_open) {
            g_retry_spoken = false;
            g_last_reminder_us = 0;
        }
#ifdef M31_PCM_AB
        ESP_LOGI(TAG, "PCM_AB_ARMED enabled=%d", (int)g_talk_open);
        if (!g_talk_open) m31_light_dialogue(M31_DIALOGUE_OFF);
#else
        if (g_talk_open) {
            speak("Hello! I am ready to chat.");
            run_dialogue("key_long");
        } else {
            speak("Goodbye. See you next time.");
            m31_light_dialogue(M31_DIALOGUE_OFF);
        }
#endif
        return;
    }
    if (g_talk_open && ev == EV_KEY1_SHORT) {
        if (!resume_reply()) {
            if (g_bookmark.valid) resume_bookmark();
            else m31_light_dialogue(M31_DIALOGUE_IDLE);
        }
        if (g_talk_open && !g_btn_event) run_dialogue("key_short");
        return;
    }
    if (ev == EV_KEY1_SHORT || ev == EV_KEY2_SHORT) {
        const uint8_t kind = ev == EV_KEY1_SHORT ? M31_KIND_STORY : M31_KIND_MUSIC;
        m31_router_cancel_pending();
        if (g_bookmark.valid && g_bookmark.item.kind == kind) resume_bookmark();
        else {
            g_bookmark.valid = false;
            if (kind == M31_KIND_STORY) play_next_story();
            else play_next_music();
        }
        while (g_wait_voice_resume && g_bookmark.valid && !g_talk_open && !g_btn_event) {
            if (idle_check()) break;
            listen_once();
        }
        return;
    }
    if (ev == EV_KEY2_LONG) {
        g_bookmark.valid = false;
        g_paused_reply[0] = 0;
        m31_router_cancel_pending();
        ESP_LOGI(TAG, "KEY2_LONG talk=%d playing=%d story=%u music=%u",
                 (int)g_talk_open, (int)g_playing, (unsigned)g_current_story, (unsigned)g_current_music);
        g_stop = true;
        return;
    }
}

static esp_err_t open_audio(void)
{
    i2c_master_bus_handle_t bus;
    const i2c_master_bus_config_t bc = {
        .i2c_port = I2C_NUM_0, .sda_io_num = M31_I2C_SDA_GPIO,
        .scl_io_num = M31_I2C_SCL_GPIO, .clk_source = I2C_CLK_SRC_DEFAULT, .glitch_ignore_cnt = 7,
    };
    ESP_RETURN_ON_ERROR(i2c_new_master_bus(&bc, &bus), TAG, "i2c");
    /* Probe takes the 7-bit address (0x18); esp_codec_dev expects the 8-bit
     * form (0x30) and shifts it right internally. */
    ESP_RETURN_ON_ERROR(i2c_master_probe(bus, M31_ES8311_I2C_ADDR, 100), TAG, "es8311");
    const i2s_chan_config_t cc = {
        .id = I2S_NUM_0, .role = I2S_ROLE_MASTER, .dma_desc_num = 6,
        .dma_frame_num = CHUNK, .auto_clear_after_cb = true,
    };
    ESP_RETURN_ON_ERROR(i2s_new_channel(&cc, &g_tx, &g_rx), TAG, "i2s");
    /* Full duplex: both channels share MCLK/BCLK/WS and one std config that
     * carries both DIN and DOUT, matching the IDF i2s_es8311 example. */
    const i2s_std_config_t std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(SAMPLE_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {.mclk = M31_I2S_MCLK_GPIO, .bclk = M31_I2S_BCLK_GPIO, .ws = M31_I2S_WS_GPIO,
                     .dout = M31_I2S_DOUT_GPIO, .din = M31_I2S_DIN_GPIO},
    };
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(g_tx, &std_cfg), TAG, "tx");
    ESP_RETURN_ON_ERROR(i2s_channel_init_std_mode(g_rx, &std_cfg), TAG, "rx");
    ESP_RETURN_ON_ERROR(i2s_channel_enable(g_rx), TAG, "rx en");
    ESP_RETURN_ON_ERROR(i2s_channel_enable(g_tx), TAG, "tx en");
    audio_codec_i2c_cfg_t ctrl_cfg = {.port = I2C_NUM_0, .addr = (M31_ES8311_I2C_ADDR << 1), .bus_handle = bus};
    audio_codec_i2s_cfg_t data_cfg = {.port = I2S_NUM_0, .tx_handle = g_tx, .rx_handle = g_rx};
    const audio_codec_ctrl_if_t *ctrl = audio_codec_new_i2c_ctrl(&ctrl_cfg);
    const audio_codec_data_if_t *data = audio_codec_new_i2s_data(&data_cfg);
#if defined(M31_MIC_GAIN_SWEEP) || defined(M31_MIC_SWEEP_AUTO) || defined(M31_MIC_TONE_SWEEP)
    g_ctrl_if = ctrl;
#endif
    ESP_RETURN_ON_FALSE(ctrl && data, ESP_ERR_NO_MEM, TAG, "codec if");
    es8311_codec_cfg_t ec = {.ctrl_if = ctrl, .codec_mode = ESP_CODEC_DEV_WORK_MODE_BOTH,
                             .use_mclk = true, .pa_pin = -1, .mclk_div = 256};
    const audio_codec_if_t *codec = es8311_codec_new(&ec);
    ESP_RETURN_ON_FALSE(codec, ESP_FAIL, TAG, "es8311 new");
    esp_codec_dev_cfg_t dc = {.dev_type = ESP_CODEC_DEV_TYPE_IN_OUT, .codec_if = codec, .data_if = data};
    esp_codec_dev_handle_t dev = esp_codec_dev_new(&dc);
    ESP_RETURN_ON_FALSE(dev, ESP_ERR_NO_MEM, TAG, "codec dev");
    esp_codec_dev_sample_info_t si = {.bits_per_sample = 16, .channel = 2, .channel_mask = 3, .sample_rate = SAMPLE_RATE};
    ESP_RETURN_ON_FALSE(esp_codec_dev_open(dev, &si) == ESP_CODEC_DEV_OK, ESP_FAIL, TAG, "codec open");
    ESP_RETURN_ON_FALSE(esp_codec_dev_set_out_vol(dev, 100) == ESP_CODEC_DEV_OK, ESP_FAIL, TAG, "vol");
    /* ES8311 ADC register 0x16: keep polarity and RAM bits, select standard
     * LRCK sync and 42 dB ADC scaling for the weak board microphone signal. */
    const int adc_reg = 0x16;
    const int adc_sync = 1 << 5;
    const int adc_scale_mask = 7;
#ifdef M31_MIC_FRONTEND_ALT
    /* 1 m variant: more analog PGA, less digital ADC gain.  The board's weak
       far-field signal used to be quantised at ~5 LSB before the converter;
       30 dB analog gain lifts it in front of the ADC, while cutting the digital
       stage to 18 dB keeps the total below the old 60 dB so close speech does
       not clip. */
    const int adc_code = 3;
#else
    const int adc_code = adc_scale_mask;
#endif
    int gain = 0;
    int g = ctrl->read_reg(ctrl, adc_reg, 1, &gain, 1);
    if (g == ESP_CODEC_DEV_OK) {
        gain = (gain & ~adc_scale_mask) | adc_sync | adc_code;
        g = ctrl->write_reg(ctrl, adc_reg, 1, &gain, 1);
    }
    if (g == ESP_CODEC_DEV_OK) g = ctrl->read_reg(ctrl, adc_reg, 1, &gain, 1);
    int pga = 0;
    if (ctrl->read_reg(ctrl, 0x14, 1, &pga, 1) == ESP_CODEC_DEV_OK) {
#ifdef M31_MIC_FRONTEND_ALT
        pga = (pga & ~0x1F) | 0x1F;
        if (ctrl->write_reg(ctrl, 0x14, 1, &pga, 1) != ESP_CODEC_DEV_OK)
            ESP_LOGW(TAG, "CODEC_PGA_ALT_FAIL");
        else ctrl->read_reg(ctrl, 0x14, 1, &pga, 1);
#endif
        ESP_LOGI(TAG, "CODEC_PGA reg14=0x%02X (analog mic input + PGA select)", pga & 0xFF);
    }
#ifdef M31_MIC_FRONTEND_ALT
    ESP_LOGW(TAG, "MIC_FRONTEND_ALT pga=0x1F adc_code=3");
#endif
    ESP_LOGI(TAG, "CODEC_BOTH 24k in_gain_rc=%d adc_reg16=0x%02x", g, gain);
    return ESP_OK;
}

static bool mount_sd(void)
{
    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
#ifdef M31_SD_1BIT
    host.max_freq_khz = 10000;
#else
    host.max_freq_khz = 20000;
#endif
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
#ifdef M31_SD_1BIT
    slot.width = 1;
#else
    slot.width = 4;
#endif
    slot.clk = M31_SD_CLK_GPIO; slot.cmd = M31_SD_CMD_GPIO;
    slot.d0 = M31_SD_D0_GPIO;
#ifndef M31_SD_1BIT
    slot.d1 = M31_SD_D1_GPIO; slot.d2 = M31_SD_D2_GPIO; slot.d3 = M31_SD_D3_GPIO;
#endif
    esp_vfs_fat_sdmmc_mount_config_t mc = {
        .format_if_mount_failed = false, .max_files = 8, .allocation_unit_size = 32 * 1024,
    };
    sdmmc_card_t *card = NULL;
    esp_err_t e = esp_vfs_fat_sdmmc_mount(TF_ROOT, &host, &slot, &mc, &card);
    if (e != ESP_OK) { ESP_LOGE(TAG, "SD_MOUNT_FAIL %s", esp_err_to_name(e)); return false; }
    ESP_LOGI(TAG, "SD_MOUNT ok name=%s size=%" PRIu64, card->cid.name, (uint64_t)card->csd.capacity * card->csd.sector_size);
    g_sd_card = card;
    return true;
}

#ifdef M31_MIC_FIXED_REPLAY
static void fixed_mic_replay(void)
{
    const size_t capacity = 4u * SAMPLE_RATE;
    int16_t *mono = heap_caps_malloc(capacity * sizeof(*mono),
                                   MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!mono) { ESP_LOGE(TAG, "MIC_FIXED_ALLOC_FAIL"); return; }
    int16_t stereo[2 * CHUNK];
    speaker_stop();
    g_stop = false;
    /* Discard queued I2S data from before the button release. */
    for (int i = 0; i < 12 && !g_btn_event; ++i) {
        size_t got = 0;
        if (i2s_channel_read(g_rx, stereo, sizeof(stereo), &got, 20) != ESP_OK &&
            got == 0) break;
    }
    ESP_LOGI(TAG, "MIC_FIXED_BEGIN seconds=4");
    const int64_t deadline = esp_timer_get_time() + 4500000;
    size_t n = 0;
    int peak = 0;
    uint64_t squares = 0;
    while (n < capacity && !g_btn_event && esp_timer_get_time() < deadline) {
        size_t got = 0;
        const esp_err_t rc = i2s_channel_read(g_rx, stereo, sizeof(stereo), &got, 50);
        if (rc != ESP_OK && rc != ESP_ERR_TIMEOUT) {
            ESP_LOGE(TAG, "MIC_FIXED_RX_FAIL %s", esp_err_to_name(rc));
            break;
        }
        const size_t frames = got / (2 * sizeof(*stereo));
        for (size_t i = 0; i < frames && n < capacity; ++i) {
            const int value = stereo[2 * i];
            const int level = value < 0 ? -value : value;
            if (level > peak) peak = level;
            squares += (uint64_t)(value * value);
            mono[n++] = (int16_t)value;
        }
    }
    ESP_LOGI(TAG, "MIC_FIXED_END samples=%zu peak=%d rms=%d",
             n, peak, n ? (int)sqrt((double)squares / n) : 0);
    if (n && !g_btn_event && speaker_start()) {
        ESP_LOGI(TAG, "MIC_FIXED_REPLAY samples=%zu", n);
        const bool ok = write_pcm(mono, n);
        /* Give the last DMA descriptors time to finish before muting. */
        if (ok) write_pcm(NULL, CHUNK * 6);
        ESP_LOGI(TAG, "MIC_FIXED_REPLAY_DONE ok=%d", (int)ok);
    }
    speaker_stop();
    heap_caps_free(mono);
}

static void fixed_mic_session(void)
{
    if (open_audio() != ESP_OK) { ESP_LOGE(TAG, "AUDIO_INIT_FAIL"); return; }
    if (xTaskCreate(button_task, "buttons", 4096, NULL, 10, NULL) != pdPASS) return;
    ESP_LOGI(TAG, "MIC_FIXED_READY key=U9_short");
    for (;;) {
        int ev = g_btn_event;
        if (ev) {
            g_btn_event = EV_NONE;
            if (ev == EV_KEY1_SHORT) fixed_mic_replay();
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}
#endif

/* Idle power-down: amp muted, ring dark, both keys wake the chip.  The
 * board's Type-C reset circuit does not assert EN from USB, so the button
 * is the only wake source we rely on. */
static void power_off(void)
{
    const uint64_t mask = (1ULL << M31_KEY1_GPIO) | (1ULL << M31_KEY2_GPIO);
    const esp_err_t wake = esp_sleep_enable_ext1_wakeup(mask, ESP_EXT1_WAKEUP_ANY_LOW);
    if (wake != ESP_OK) {
        ESP_LOGE(TAG, "POWER_OFF_WAKE_FAIL %s", esp_err_to_name(wake));
        note_activity();
        return;
    }
    speaker_stop();
    m31_light_cmd_t off = { .kind = M31_LIGHT_CMD_OFF };
    m31_light_apply(&off);
    vTaskDelay(pdMS_TO_TICKS(300));
    if (g_sd_card) {
        const esp_err_t unmount = esp_vfs_fat_sdcard_unmount(TF_ROOT, g_sd_card);
        if (unmount != ESP_OK) ESP_LOGW(TAG, "SD_UNMOUNT_FAIL %s", esp_err_to_name(unmount));
        g_sd_card = NULL;
        g_sd_ok = false;
    }
    ESP_LOGW(TAG, "POWER_OFF_ENTER");
    esp_deep_sleep_start();
}

void app_main(void)
{
    ESP_LOGI(TAG, "M31_FULL boot");
    gpio_config_t pa = {.pin_bit_mask = 1ULL << M31_PA_EN_GPIO, .mode = GPIO_MODE_OUTPUT};
    gpio_config(&pa);
    gpio_set_level(M31_PA_EN_GPIO, M31_PA_MUTE_LEVEL);
    gpio_config_t keys = {.pin_bit_mask = (1ULL << M31_KEY1_GPIO) | (1ULL << M31_KEY2_GPIO),
                          .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    gpio_config(&keys);
    ESP_LOGI(TAG, "KEY_LEVELS key1=%d key2=%d (1=released)",
             gpio_get_level(M31_KEY1_GPIO), gpio_get_level(M31_KEY2_GPIO));
#ifdef M31_MIC_FIXED_REPLAY
    fixed_mic_session();
    return;
#endif
#ifdef M31_I2C_SCAN_TEST
    /* Bench-only: no SD/ASR/audio. Read idle I2C levels, then scan 0x08..0x77. */
    gpio_config_t i2c_io = {
        .pin_bit_mask = (1ULL << M31_I2C_SDA_GPIO) | (1ULL << M31_I2C_SCL_GPIO),
        .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE,
    };
    gpio_config(&i2c_io);
    vTaskDelay(pdMS_TO_TICKS(10));
    ESP_LOGW(TAG, "I2C_SCAN levels sda=%d scl=%d (expect 1/1)",
             gpio_get_level(M31_I2C_SDA_GPIO), gpio_get_level(M31_I2C_SCL_GPIO));
    i2c_master_bus_handle_t scan_bus;
    const i2c_master_bus_config_t scan_cfg = {
        .i2c_port = I2C_NUM_0, .sda_io_num = M31_I2C_SDA_GPIO,
        .scl_io_num = M31_I2C_SCL_GPIO, .clk_source = I2C_CLK_SRC_DEFAULT,
        .glitch_ignore_cnt = 7,
    };
    esp_err_t se = i2c_new_master_bus(&scan_cfg, &scan_bus);
    if (se != ESP_OK) {
        ESP_LOGE(TAG, "I2C_SCAN_BUS_FAIL %s", esp_err_to_name(se));
    } else {
        int found = 0;
        for (int a = 0x08; a < 0x78; ++a) {
            if (i2c_master_probe(scan_bus, a, 50) == ESP_OK) {
                ESP_LOGW(TAG, "I2C_ACK 0x%02x", a);
                ++found;
            }
        }
        ESP_LOGW(TAG, "I2C_SCAN done found=%d", found);
    }
    for (;;) vTaskDelay(pdMS_TO_TICKS(1000));
#endif
#ifdef M31_LIGHT_RING_TEST
    /* Bench-only: drive all 8 pixels fixed red at the default low duty,
     * bypassing SD, ASR, audio and every playback state. */
    if (!m31_light_init()) { ESP_LOGE(TAG, "RING_TEST_LIGHT_INIT_FAIL"); }
    m31_light_cmd_t ring = { .kind = M31_LIGHT_CMD_COLOR, .color1 = M31_LIGHT_RED };
    if (!m31_light_apply(&ring)) { ESP_LOGE(TAG, "RING_TEST_APPLY_FAIL"); }
    ESP_LOGW(TAG, "RING_TEST fixed red 8px default_pct");
    for (;;) vTaskDelay(pdMS_TO_TICKS(1000));
#endif
#ifdef M31_LIGHT_DIAG_BOOT
    bool light_diag = gpio_get_level(M31_KEY1_GPIO) == 0;
#else
    const bool light_diag = false;
#endif

    bool sd = mount_sd();
    g_sd_ok = sd;
    phrase_load_all();
    size_t msz = (size_t)(media_index_end - media_index_start);
    if (!m31_media_init(media_index_start, msz)) { ESP_LOGE(TAG, "MEDIA_INIT_FAIL"); return; }
    ESP_LOGI(TAG, "MEDIA entries=%zu", m31_media_count());
    if (sd) {
        if (!m31_holiday_init()) ESP_LOGE(TAG, "HOLIDAY_INIT_FAIL");
        if (!m31_qa_init()) ESP_LOGE(TAG, "QA_INIT_FAIL");
        if (!m31_tts_init(holiday_table_start, (size_t)(holiday_table_end - holiday_table_start))) ESP_LOGE(TAG, "TTS_INIT_FAIL");
        else {
            m31_tts_set_cancel_cb(tts_cancel_requested, NULL);
            if (!m31_tts_enable_runtime_pronunciation()) ESP_LOGE(TAG, "TTS_RUNTIME_G2P_INIT_FAIL");
        }
    }
    if (!m31_light_init()) ESP_LOGE(TAG, "LIGHT_INIT_FAIL");
#ifdef M31_R8_BENCH
    /* Bench-only: no ASR/audio/mic, no key press.  Runs the fixed greeting
     * and the first three S001 segments under three light-ring states. */
    m31_r8_bench_start();
    return;
#endif
#ifdef M31_LIGHT_DIAG_BOOT
    if (light_diag) {
        m31_light_diagnostic_cycle();
        ESP_LOGW(TAG, "LIGHT_DIAG_MODE reset to leave");
        return;
    }
#else
    (void)light_diag;
#endif
    const bool asr_ready = m31_asr_client_init();
    if (!asr_ready) ESP_LOGE(TAG, "ASR_INIT_FAIL");
#ifdef M31_ASR_SELFTEST
    if (asr_ready) {
        extern const uint8_t sample_start[] asm("_binary_asr_check_raw_start");
        extern const uint8_t sample_end[] asm("_binary_asr_check_raw_end");
        const size_t bytes = (size_t)(sample_end - sample_start);
        int16_t *fixture = heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (fixture && bytes == 44580 * sizeof(*fixture)) {
            memcpy(fixture, sample_start, bytes);
            char result[128] = {0};
            const bool recognized = m31_asr_client_transcribe(fixture, 44580,
                                                              result, sizeof(result), NULL);
            ESP_LOGW(TAG, "ASR_SELFTEST match=%d text=%s",
                     recognized && !strcmp(result, "go forward ten meters"), result);
        } else {
            ESP_LOGE(TAG, "ASR_SELFTEST_FIXTURE_FAIL");
        }
        heap_caps_free(fixture);
    }
#endif
    if (open_audio() != ESP_OK) { ESP_LOGE(TAG, "AUDIO_INIT_FAIL"); return; }
    if (m31_mic_init(&g_mic, g_rx) != ESP_OK) { ESP_LOGE(TAG, "MIC_INIT_FAIL"); return; }
    if (asr_ready) {
        g_monitor_done = xSemaphoreCreateBinary();
        if (g_monitor_done &&
            xTaskCreatePinnedToCore(media_monitor_task, "media_mic", 8192, NULL, 3, &g_monitor_task, 1) != pdPASS) {
            vSemaphoreDelete(g_monitor_done);
            g_monitor_done = NULL;
        }
        if (!g_monitor_task) ESP_LOGE(TAG, "MEDIA_MONITOR_START_FAIL");
    }
#ifdef M31_MIC_SWEEP_AUTO
    mic_sweep_auto();
#endif
#ifdef M31_MIC_TONE_SWEEP
    tone_sweep();
#endif
    xTaskCreate(button_task, "buttons", 4096, NULL, 10, NULL);
    if (sd) xTaskCreate(phrase_warm_task, "phrase_warm", 6144, NULL, 3, NULL);
    ESP_LOGI(TAG, "READY sd=%d psram=%zu internal=%zu", sd,
             heap_caps_get_free_size(MALLOC_CAP_SPIRAM), heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
    note_activity();
#ifdef M31_IDLE_TEST
    g_remind_us = 30LL * 1000 * 1000;      /* 30 s for wiring tests */
    g_off_us = 60LL * 1000 * 1000;         /* 60 s for wiring tests */
#else
    g_remind_us = 2LL * 60 * 1000 * 1000;
    g_off_us = 5LL * 60 * 1000 * 1000;
#endif
    for (;;) {
        int ev = g_btn_event;
        if (ev) { g_btn_event = EV_NONE; g_stop = false; note_activity(); handle_button(ev); }
        if (g_media_playing) note_activity();
        if (!g_dialogue_running && !g_playing && !g_speaking && !g_media_playing) {
            if (idle_check()) continue;
        }
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}
