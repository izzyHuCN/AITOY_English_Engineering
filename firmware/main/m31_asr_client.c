#include "m31_asr_client.h"
#include <inttypes.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "citrinet_tables.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_partition.h"
#include "esp_timer.h"
#include "mbedtls/sha256.h"
#include "mmrt.h"
#include "mmrt_s3.h"
#include "kws.h"
#include "m31_kws_b3.h"
#include "stt_core.h"

#define MODEL_BYTES 9776448
#define OUT_VALID (VOCAB_N + 1)  // model out_valid/channels row stride: 257
static const char *TAG = "m31_asr";
static const char HASH[] = "99557ef7b790b824552e9bbbf5b2feb054ff20c7e90c5a521229b28d295191a1";
static mmrt_model_t g_model;
static int g_last_input_peak;   /* post-gain peak of the last utterance */

int m31_asr_input_peak(void)
{
    return g_last_input_peak;
}

#ifdef M31_MEDIA_CANDIDATE
/* B3 keeps its own handle on the last logits so the command/title/author
 * rescorers can run after m31_asr_media_offer() has consumed g_pending_logits.
 * MMRT owns the buffer until the next inference, which is inside this turn. */
static const int8_t *g_b3_logits;
static int g_b3_frames, g_b3_stride, g_b3_exp;
#endif
static const void *g_map;
static esp_partition_mmap_handle_t g_handle;

#ifdef M31_MEDIA_CANDIDATE
typedef struct {
    m31_acoustic_class_t group;
    const char *phrase;
} media_phrase_t;

static const media_phrase_t MEDIA_PHRASES[] = {
    {M31_ACOUSTIC_MUSIC, "play some music"}, {M31_ACOUSTIC_MUSIC, "play music"},
    {M31_ACOUSTIC_STORY, "play a story"}, {M31_ACOUSTIC_STORY, "tell me a story"},
    {M31_ACOUSTIC_DENIAL, "do not play music"}, {M31_ACOUSTIC_DENIAL, "don't play music"},
    {M31_ACOUSTIC_DENIAL, "do not play a story"}, {M31_ACOUSTIC_GREETING, "hello"},
    {M31_ACOUSTIC_CAPABILITIES, "what can you do"}, {M31_ACOUSTIC_STOP, "stop"},
    {M31_ACOUSTIC_CONTINUE, "continue"}, {M31_ACOUSTIC_GOODBYE, "goodbye"},
};
enum { MEDIA_PHRASE_COUNT = sizeof(MEDIA_PHRASES) / sizeof(MEDIA_PHRASES[0]) };
static kws_phrase_t *g_media_phrases;
static int g_media_letters[MEDIA_PHRASE_COUNT];
static const int8_t *g_pending_logits;
static int g_pending_frames;

static void kws_setup(void)
{
    g_media_phrases = heap_caps_calloc(MEDIA_PHRASE_COUNT, sizeof(*g_media_phrases),
                                       MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!g_media_phrases) {
        ESP_LOGW(TAG, "MEDIA_KWS_ALLOC_FAIL");
        return;
    }
    kws_init(VOCAB, VOCAB_N);
    for (int i = 0; i < MEDIA_PHRASE_COUNT; ++i) {
        const char *phrase = MEDIA_PHRASES[i].phrase;
        for (const char *p = phrase; *p; ++p) {
            if (*p >= 'a' && *p <= 'z') ++g_media_letters[i];
        }
        kws_add_spelling(&g_media_phrases[i], phrase, 64);
    }
}

/* Diagnostic mirror of m31_media_offer_gate(): names the first condition that
 * rejected an offer so a captured turn explains itself. Thresholds must stay in
 * sync with m31_media_gate.h; the verdict itself always comes from the gate. */
static const char *media_gate_label(m31_acoustic_class_t winner, float score,
                                    int start, int end, int frames, int input_peak,
                                    float denial_gap, m31_acoustic_class_t offer)
{
    if (offer == M31_ACOUSTIC_CHOICE) return "choice";
    if (offer != M31_ACOUSTIC_NONE) return "offer";
    if (winner != M31_ACOUSTIC_MUSIC && winner != M31_ACOUSTIC_STORY) return "winner";
    if (frames < 8 || frames > 45) return "frames";
    if (input_peak < 2500) return "peak";
    if (start < 0 || start > 4 || end < start || end >= frames) return "span";
    if ((end - start + 1) * 20 < frames * 9) return "coverage";
    if (!(score >= -2.45f && denial_gap >= 0.50f)) return "score";
    return "margin";
}

m31_acoustic_class_t m31_asr_media_offer(void)
{
    const int8_t *logits = g_pending_logits;
    const int frames = g_pending_frames;
    g_pending_logits = NULL;
    if (!logits || !g_media_phrases || frames < 8 || frames > 45 || g_last_input_peak < 2500) {
        return M31_ACOUSTIC_NONE;
    }
    float scores[M31_ACOUSTIC_CLASSES];
    int starts[M31_ACOUSTIC_CLASSES] = {0}, ends[M31_ACOUSTIC_CLASSES] = {0};
    for (int i = 0; i < M31_ACOUSTIC_CLASSES; ++i) scores[i] = -1e30f;
    const int channels = g_model.tensors[g_model.hdr->output].channels;
    const int exponent = g_model.tensors[g_model.hdr->output].exp;
    const int64_t started = esp_timer_get_time();
    for (int i = 0; i < MEDIA_PHRASE_COUNT; ++i) {
        if (!g_media_phrases[i].n_seqs) continue;
        int start = 0, end = 0;
        float score = kws_score(&g_media_phrases[i], logits, frames, channels, exponent, &start, &end);
        if (score <= -1e29f) continue;
        score /= g_media_letters[i];
        const m31_acoustic_class_t group = MEDIA_PHRASES[i].group;
        if (score > scores[group]) {
            scores[group] = score;
            starts[group] = start;
            ends[group] = end;
        }
    }
    m31_acoustic_class_t best = M31_ACOUSTIC_NONE;
    float second = -1e30f;
    for (int i = 1; i < M31_ACOUSTIC_CLASSES; ++i) {
        if (scores[i] > scores[best]) {
            second = scores[best];
            best = (m31_acoustic_class_t)i;
        } else if (scores[i] > second) {
            second = scores[i];
        }
    }
    const float margin = scores[best] - second;
    const float denial_gap = scores[M31_ACOUSTIC_DENIAL] <= -1e29f ? 0.0f : scores[best] - scores[M31_ACOUSTIC_DENIAL];
    const int span_len = starts[best] >= 0 && ends[best] >= starts[best]
                             ? ends[best] - starts[best] + 1 : 0;
    const m31_acoustic_class_t offer = m31_media_offer_gate(
        best, scores[best], margin, starts[best], ends[best], frames, g_last_input_peak, denial_gap);
    /* Coverage in per mille next to the 0.45 floor m31_media_gate.h applies. */
    const int coverage_pm = frames > 0 ? span_len * 1000 / frames : 0;
    ESP_LOGI(TAG, "MEDIA_RESCORING best=%d score=%.3f margin=%.3f denial_gap=%.3f span=%d-%d span_len=%d frames=%d cov_pm=%d min_cov_pm=450 input_peak=%d gate=%s offer=%d time_us=%" PRId64,
             best, (double)scores[best], (double)margin, (double)denial_gap,
             starts[best], ends[best], span_len, frames, coverage_pm, g_last_input_peak,
             media_gate_label(best, scores[best], starts[best], ends[best], frames,
                              g_last_input_peak, denial_gap, offer),
             offer, esp_timer_get_time() - started);
    return offer;
}
#else
/* ---- Domain re-scoring ---------------------------------------------------
 * The int4 CTC model turns quiet or sloppy speech into plausible-looking but
 * wrong words ("at their sory" for "tell me a story"). On the same logits we
 * score the handful of commands the dialog actually understands and, when the
 * CTC text routes nowhere, let the best constrained match take over. Every
 * score is logged so the acceptance gate can be tuned from real captures. */
typedef struct {
    const char *name;
    const char *spelling;
    /* One-word replies are too easy for the rescoring to match by accident;
       they are still scored for the log but never replace the ASR text. */
    bool weak;
} kws_entry_t;

static const kws_entry_t KWS_ENTRIES[] = {
    {"hello", "hello", false},
    {"caps", "what can you do", false},
    {"story", "tell me a story", false},
    {"music", "play some music", false},
    {"riddle", "play a riddle", false},
    {"yes", "yes", true},
    {"no", "no", true},
    {"stop", "stop", false},
    {"bye", "goodbye", false},
    {"lights_on", "turn on the lights", false},
    {"lights_off", "turn off the lights", false},
    {"thanks", "thank you", false},
};
#define KWS_ENTRIES_N (int)(sizeof(KWS_ENTRIES) / sizeof(KWS_ENTRIES[0]))
#define KWS_SEQ_CAP 8

static kws_phrase_t *g_kws;
static m31_kws_result_t g_kws_res;

static void kws_setup(void)
{
    g_kws = heap_caps_calloc(KWS_ENTRIES_N, sizeof(*g_kws), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!g_kws) { ESP_LOGW(TAG, "KWS_ALLOC_FAIL"); return; }
    kws_init(VOCAB, VOCAB_N);
    for (int i = 0; i < KWS_ENTRIES_N; ++i) {
        memset(&g_kws[i], 0, sizeof(g_kws[i]));
        const int added = kws_add_spelling(&g_kws[i], KWS_ENTRIES[i].spelling, KWS_SEQ_CAP);
        ESP_LOGI(TAG, "KWS_SETUP name=%s seqs=%d", KWS_ENTRIES[i].name, added);
    }
}

/* Score every phrase on one utterance and remember the winner. The CTC
 * decoder allows a free start, so a short word can match a whole sentence by
 * accident if its cost is averaged over all frames. Score per matched frame
 * instead, and only let a phrase start near the beginning: a command spoken
 * alone starts at frame 0, while the stray "no" in "plays on music" never
 * does. */
#define KWS_START_MAX 4
#define KWS_MIN_COVERAGE 0.50f

static void kws_eval(const int8_t *logits, int frames, int stride, int out_exp)
{
    memset(&g_kws_res, 0, sizeof(g_kws_res));
    if (!g_kws || frames < 4) return;
    float best = -1e30f, second = -1e30f;
    int best_i = -1, best_s = 0, best_e = 0;
    for (int i = 0; i < KWS_ENTRIES_N; ++i) {
        if (!g_kws[i].n_seqs) continue;
        int start = 0, end = 0;
        const float llr = kws_score(&g_kws[i], logits, frames, stride, out_exp, &start, &end);
        if (llr <= -1e29f || end < start) continue;
        const int span = end - start + 1;
        const float cov = (float)span / (float)frames;
        const float per = llr / (float)span;
        const float per_frame = llr / (float)frames;
        ESP_LOGI(TAG, "KWS name=%s llr=%.2f per=%.3f perf=%.3f cov=%.2f span=%d-%d", KWS_ENTRIES[i].name,
                 (double)llr, (double)per, (double)per_frame, (double)cov, start, end);
        if (KWS_ENTRIES[i].weak) continue;
        if (start > KWS_START_MAX || cov < KWS_MIN_COVERAGE) continue;
        if (per > best) {
            second = best; best = per; best_i = i; best_s = start; best_e = end;
        } else if (per > second) {
            second = per;
        }
    }
    if (best_i < 0) return;
    g_kws_res.valid = true;
    g_kws_res.text = KWS_ENTRIES[best_i].spelling;
    g_kws_res.llr = best * (float)(best_e - best_s + 1);
    g_kws_res.per = best;
    g_kws_res.margin = second > -1e29f ? best - second : 1.0f;
    g_kws_res.coverage = (float)(best_e - best_s + 1) / (float)frames;
    g_kws_res.start = best_s;
    g_kws_res.end = best_e;
    g_kws_res.frames = frames;
    ESP_LOGI(TAG, "KWS_BEST name=%s per=%.3f cov=%.2f margin=%.3f span=%d-%d frames=%d",
             KWS_ENTRIES[best_i].name, (double)best, (double)g_kws_res.coverage,
             (double)g_kws_res.margin, best_s, best_e, frames);
}

const m31_kws_result_t *m31_asr_kws_result(void)
{
    return &g_kws_res;
}
#endif

static void *psram(size_t bytes)
{
    return heap_caps_aligned_alloc(16, bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
}

static bool hash_ok(const void *p)
{
    uint8_t h[32];
    if (mbedtls_sha256(p, MODEL_BYTES, h, 0) != 0) return false;
    char hex[65];
    for (size_t i = 0; i < sizeof(h); ++i) snprintf(hex + i * 2, 3, "%02x", (unsigned)h[i]);
    return strcmp(hex, HASH) == 0;
}

bool m31_asr_client_init(void)
{
    const esp_partition_t *part = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, 0x40, "asr_model");
    if (!part || part->size < MODEL_BYTES) { ESP_LOGE(TAG, "ASR_PARTITION_FAIL"); return false; }
    if (esp_partition_mmap(part, 0, MODEL_BYTES, ESP_PARTITION_MMAP_DATA, &g_map, &g_handle) != ESP_OK) {
        ESP_LOGE(TAG, "ASR_MMAP_FAIL"); return false;
    }
    if (!hash_ok(g_map) || mmrt_open(&g_model, g_map, MODEL_BYTES) != 0) {
        ESP_LOGE(TAG, "ASR_MODEL_FAIL"); esp_partition_munmap(g_handle); g_handle = 0; return false;
    }
    mmrt_s3_cores = 1;
    if (mmrt_s3_init() != 0) { ESP_LOGE(TAG, "ASR_S3_INIT_FAIL"); mmrt_close(&g_model, heap_caps_free); esp_partition_munmap(g_handle); g_handle = 0; return false; }
    ESP_LOGI(TAG, "ASR_MODEL SHA256=%s bytes=%d partition_bytes=%u input_exp=%d out_valid=%d out_channels=%d",
             HASH, (int)MODEL_BYTES, (unsigned)part->size,
             (int)g_model.tensors[g_model.hdr->input].exp,
             (int)g_model.hdr->out_valid,
             (int)g_model.tensors[g_model.hdr->output].channels);
    kws_setup();
#ifdef M31_MEDIA_CANDIDATE
    m31_kws_b3_init();
#endif
    return true;
}

bool m31_asr_client_transcribe(const int16_t *pcm16k, int samples, char *text, size_t cap, m31_asr_stats_t *stats)
{
#ifdef M31_MEDIA_CANDIDATE
    g_pending_logits = NULL;
    g_b3_logits = NULL;
    m31_kws_b3_reset();
#endif
    if (!pcm16k || samples < 1600 || !text || cap < 2) return false;
    const int frames = stt_num_frames(samples);
    const size_t feat_count = (size_t)frames * MEL_N;
    int16_t *pcm = psram((size_t)samples * sizeof(*pcm));
    float *feats = psram(feat_count * sizeof(*feats));
    float *scratch = heap_caps_malloc(stt_scratch_floats() * sizeof(*scratch), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    int16_t *q16 = psram(feat_count * sizeof(*q16));
    int8_t *q8 = psram(feat_count);
    int16_t *wide = NULL;
    bool ok = false;
    if (!pcm || !feats || !scratch || !q16 || !q8) { ESP_LOGE(TAG, "ASR_ALLOC_FAIL"); goto done; }
    int peak = 0;
    double sum = 0;
    for (int i = 0; i < samples; ++i) {
        const int v = pcm16k[i];
        const int level = v < 0 ? -v : v;
        if (level > peak) peak = level;
        sum += (double)v * v;
    }
    const int rms = (int)sqrt(sum / (double)samples);
    /* Robust speech level: the capture tail holds seconds of trailing silence,
     * so the whole-file RMS badly underestimates the utterance and used to
     * leave the gain at 1.0x (quiet speech reached the model at ~2% FS).
     * Use the mean of the loudest fifth of the 20 ms blocks instead. */
    enum { LEVEL_BLOCK = 320, LEVEL_BUCKETS = 128, LEVEL_STEP = 64 };
    int hist[LEVEL_BUCKETS] = {0};
    int blocks = 0;
    for (int b = 0; b + LEVEL_BLOCK <= samples; b += LEVEL_BLOCK) {
        int64_t acc = 0;
        for (int i = 0; i < LEVEL_BLOCK; ++i) {
            const int v = pcm16k[b + i];
            acc += (int64_t)v * v;
        }
        const int level = (int)sqrt((double)acc / LEVEL_BLOCK);
        int idx = level / LEVEL_STEP;
        if (idx >= LEVEL_BUCKETS) idx = LEVEL_BUCKETS - 1;
        hist[idx]++;
        blocks++;
    }
    int speech_rms = 0;
    if (blocks > 0) {
        int need = (blocks + 4) / 5;   /* loudest 20% of the blocks */
        if (need < 1) need = 1;
        int got = 0;
        int64_t acc = 0;
        for (int i = LEVEL_BUCKETS - 1; i >= 0 && got < need; --i) {
            int take = hist[i];
            if (take > need - got) take = need - got;
            acc += (int64_t)take * (i * LEVEL_STEP + LEVEL_STEP / 2);
            got += take;
        }
        if (got > 0) speech_rms = (int)(acc / got);
    }
    /* Target about -19 dBFS and keep 30000 counts of headroom. */
    const int target_rms = 3500;
    int gain_q8 = 256;
    if (speech_rms > 40 && speech_rms < target_rms) {
        gain_q8 = target_rms * 256 / speech_rms;
        if (gain_q8 > 4096) gain_q8 = 4096;
        const int cap_q8 = peak > 0 ? 30000 * 256 / peak : 4096;
        if (gain_q8 > cap_q8) gain_q8 = cap_q8;
        if (gain_q8 < 256) gain_q8 = 256;
    }
    for (int i = 0; i < samples; ++i) {
        int v = (int)(((int32_t)pcm16k[i] * gain_q8) / 256);
        if (v > 32767) v = 32767;
        if (v < -32768) v = -32768;
        pcm[i] = (int16_t)v;
    }
    g_last_input_peak = (int)((int64_t)peak * gain_q8 / 256);
    if (g_last_input_peak > 32767) g_last_input_peak = 32767;
    ESP_LOGI(TAG, "ASR_INPUT peak=%d rms=%d speech_rms=%d blocks=%d gain_q8=%d samples=%d",
             peak, rms, speech_rms, blocks, gain_q8, samples);
    const int64_t t0 = esp_timer_get_time();
    stt_features(pcm, samples, feats, scratch);
    stt_fill_quant(feats, frames, q16, frames, g_model.tensors[g_model.hdr->input].exp);
    for (size_t i = 0; i < feat_count; ++i) q8[i] = q16[i] > INT8_MAX ? INT8_MAX : q16[i] < INT8_MIN ? INT8_MIN : q16[i];
    heap_caps_free(pcm); pcm = NULL;
    heap_caps_free(feats); feats = NULL;
    heap_caps_free(scratch); scratch = NULL;
    heap_caps_free(q16); q16 = NULL;

    int out_frames = 0;
    const int64_t model_start = esp_timer_get_time();
    const int8_t *logits = mmrt_run(&g_model, q8, frames, &out_frames, psram, heap_caps_free);
    const int64_t model_end = esp_timer_get_time();
    const int channels = g_model.tensors[g_model.hdr->output].channels;
    if (!logits || out_frames < 1 || out_frames != stt_out_frames(frames) ||
        g_model.hdr->out_valid != OUT_VALID || channels < OUT_VALID) {
        ESP_LOGE(TAG, "ASR_INFER_FAIL frames=%d out=%d ch=%d valid=%d", frames, out_frames, channels, g_model.hdr->out_valid);
        goto done;
    }
#ifndef M31_MEDIA_CANDIDATE
    kws_eval(logits, out_frames, channels, g_model.tensors[g_model.hdr->output].exp);
#endif
    wide = psram((size_t)out_frames * OUT_VALID * sizeof(*wide));
    if (!wide) { ESP_LOGE(TAG, "ASR_CTC_ALLOC_FAIL"); goto done; }
    for (int i = 0; i < out_frames; ++i) {
        for (int v = 0; v < OUT_VALID; ++v) wide[(size_t)i * OUT_VALID + v] = logits[(size_t)i * channels + v];
    }
    int blank_frames = 0;
    for (int i = 0; i < out_frames; ++i) {
        const int16_t *row = wide + (size_t)i * OUT_VALID;
        int best = 0;
        for (int j = 1; j < OUT_VALID; ++j)
            if (row[j] > row[best]) best = j;
        blank_frames += best == VOCAB_N;
    }
    ESP_LOGI(TAG, "ASR_CTC frames=%d blank_frames=%d", out_frames, blank_frames);
    stt_ctc_greedy(wide, out_frames, VOCAB_N, VOCAB, text, cap);
#ifdef M31_MEDIA_CANDIDATE
    /* MMRT owns this output until the next inference or close. */
    g_pending_logits = logits;
    g_pending_frames = out_frames;
    g_b3_logits = logits;
    g_b3_frames = out_frames;
    g_b3_stride = channels;
    g_b3_exp = g_model.tensors[g_model.hdr->output].exp;
#endif
    const int64_t dt = esp_timer_get_time() - t0;
    ESP_LOGI(TAG, "ASR_TIMING feature_us=%" PRId64 " model_us=%" PRId64 " ctc_us=%" PRId64,
             model_start - t0, model_end - model_start, dt - (model_end - t0));
    if (stats) {
        stats->samples = samples; stats->frames = frames; stats->elapsed_us = dt;
        stats->psram_min = heap_caps_get_minimum_free_size(MALLOC_CAP_SPIRAM);
        stats->internal_min = heap_caps_get_minimum_free_size(MALLOC_CAP_INTERNAL);
    }
    ESP_LOGI(TAG, "ASR_RESULT samples=%d frames=%d time_us=%" PRId64 " text=%s", samples, frames, dt, text);
    ok = true;
done:
    heap_caps_free(wide);
    heap_caps_free(q8);
    heap_caps_free(q16);
    heap_caps_free(scratch);
    heap_caps_free(feats);
    heap_caps_free(pcm);
    return ok;
}

#ifdef M31_MEDIA_CANDIDATE
b3_cmd_result_t m31_asr_b3_command(void)
{
    b3_cmd_result_t r;
    memset(&r, 0, sizeof(r));
    r.best = B3_CMD_NONE;
    if (!g_b3_logits) return r;
    return m31_kws_b3_commands(g_b3_logits, g_b3_frames, g_b3_stride, g_b3_exp,
                               g_last_input_peak);
}

b3_title_result_t m31_asr_b3_title(void)
{
    return m31_kws_b3_music_title();
}

b3_author_result_t m31_asr_b3_author(void)
{
    return m31_kws_b3_author();
}
#endif

void m31_asr_client_close(void)
{
#ifdef M31_MEDIA_CANDIDATE
    g_pending_logits = NULL;
    g_b3_logits = NULL;
    m31_kws_b3_reset();
    heap_caps_free(g_media_phrases);
    g_media_phrases = NULL;
    memset(g_media_letters, 0, sizeof(g_media_letters));
#endif
    mmrt_close(&g_model, heap_caps_free);
    if (g_handle) { esp_partition_munmap(g_handle); g_handle = 0; }
}
