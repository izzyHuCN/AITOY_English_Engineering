#include "m31_kws_b3.h"
#include "m31_kws_b3_tables.h"
#include "citrinet_tables.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include <inttypes.h>
#include <math.h>
#include <string.h>

#define B3_MAX_LEN 40
#define B3_MIN_PEAK 2500
#define B3_MIN_FRAMES 8
#define B3_MAX_FRAMES 48
#define B3_START_MAX 4
#define B3_CMD_MIN_COV 0.40f
#define B3_CMD_MIN_SCORE (-2.20f)
#define B3_CMD_MIN_MARGIN 0.45f
#define B3_CMD_MIN_DENIAL 0.50f
#define B3_CTRL_MIN_MARGIN 0.60f
#define B3_LIGHTS_MIN_SCORE (-2.30f)
#define B3_LIGHTS_MIN_GAP 1.00f
#define B3_LIGHTS_MIN_COV 0.45f
#define B3_TITLE_MIN_SCORE (-2.20f)
#define B3_TITLE_MIN_MARGIN 0.60f
#define B3_TITLE_MIN_COV 0.30f
#define B3_AUTHOR_MIN_SCORE (-2.00f)
#define B3_AUTHOR_MIN_MARGIN 0.60f
#define B3_AUTHOR_MIN_COV 0.10f

static const char *TAG = "m31_kws_b3";

#define B3_SEQ_COUNT ((int)(sizeof(B3_SEQ_LEN) / sizeof(B3_SEQ_LEN[0])))
static uint16_t g_seq_base[B3_SEQ_COUNT + 1];

/* Exact mirror of babytalk kws_init()'s piece table: the generated tables are
 * indexed by the order in which kws_init creates distinct piece strings. */
static char g_piece[256][8];
static int16_t g_ids[256][2];
static int g_npieces;

static float *g_em;
static int g_T, g_V, g_stride_out, g_exp_out, g_peak;
static const int8_t *g_logits;
static bool g_ready;

static const char *CLASS_NAME[B3_CMD_COUNT] = {
    "none", "hello", "caps", "story", "music", "riddle", "yes", "no",
    "stop", "bye", "lights_on", "lights_off", "thanks", "continue", "denial",
};

void m31_kws_b3_init(void)
{
    g_npieces = 0;
    for (int i = 0; i < VOCAB_N; ++i) {
        const char *t = VOCAB[i];
        if (t[0] == '[' || !strcmp(t, "'")) continue;
        const char *core = (t[0] == '#' && t[1] == '#') ? t + 2 : t;
        int k = 0;
        while (k < g_npieces && strcmp(g_piece[k], core)) k++;
        if (k == g_npieces) {
            if (g_npieces == 256 || strlen(core) >= sizeof(g_piece[0])) continue;
            strcpy(g_piece[k], core);
            g_ids[k][0] = g_ids[k][1] = -1;
            g_npieces++;
        }
        g_ids[k][g_ids[k][0] < 0 ? 0 : 1] = (int16_t)i;
    }
    g_ready = false;
    g_em = NULL;
    for (int i = 0; i < B3_SEQ_COUNT; ++i)
        g_seq_base[i + 1] = (uint16_t)(g_seq_base[i] + B3_SEQ_LEN[i]);
    ESP_LOGI(TAG, "KWS_B3_INIT pieces=%d seqs=%d pool=%d cmd_phrases=%d music_titles=%d authors=%d",
             g_npieces, B3_SEQ_COUNT, (int)g_seq_base[B3_SEQ_COUNT],
             B3_CMD_PHRASE_COUNT, B3_MUSIC_TITLE_COUNT, B3_AUTHOR_COUNT);
}

void m31_kws_b3_reset(void)
{
    if (g_em) heap_caps_free(g_em);
    g_em = NULL;
    g_ready = false;
    g_logits = NULL;
}

static bool b3_prepare(const int8_t *logits, int T, int stride, int out_exp, int peak)
{
    if (!logits || T < 1 || stride < VOCAB_N + 1) return false;
    if (g_ready && g_logits == logits && g_T == T && g_stride_out == stride && g_exp_out == out_exp)
        return true;
    m31_kws_b3_reset();
    const int V = g_npieces + 1;
    float *em = heap_caps_malloc((size_t)T * (size_t)V * sizeof(float),
                                 MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!em) { ESP_LOGW(TAG, "KWS_B3_EM_ALLOC_FAIL T=%d V=%d", T, V); return false; }
    const float scale = ldexpf(1.0f, out_exp);
    for (int t = 0; t < T; ++t) {
        const int8_t *q = logits + (size_t)t * stride;
        int qmax = -128;
        for (int k = 0; k <= VOCAB_N; ++k)
            if (q[k] > qmax) qmax = q[k];
        float *row = em + (size_t)t * V;
        for (int k = 0; k < g_npieces; ++k) {
            int v = q[g_ids[k][0]];
            if (g_ids[k][1] >= 0 && q[g_ids[k][1]] > v) v = q[g_ids[k][1]];
            row[k] = (float)(v - qmax) * scale;
        }
        row[V - 1] = (float)(q[VOCAB_N] - qmax) * scale;
    }
    g_em = em;
    g_T = T;
    g_V = V;
    g_stride_out = stride;
    g_exp_out = out_exp;
    g_peak = peak;
    g_logits = logits;
    g_ready = true;
    return true;
}

/* Same CTC keyword Viterbi as babytalk kws.c score_seq(), but on the emission
 * cache built once per utterance. */
static float b3_score_seq(const float *em, int T, int V, const uint16_t *seq, int L,
                          int *st, int *en)
{
    if (L < 1 || L > B3_MAX_LEN) return -1e30f;
    const int S = 2 * L + 1;
    float alpha[2 * B3_MAX_LEN + 1], nxt[2 * B3_MAX_LEN + 1];
    int start[2 * B3_MAX_LEN + 1], nstart[2 * B3_MAX_LEN + 1];
    for (int s = 0; s < S; ++s) { alpha[s] = -1e30f; start[s] = 0; }
    float best = -1e30f;
    int bs = 0, be = 0;
    for (int t = 0; t < T; ++t) {
        const float *e = em + (size_t)t * V;
        for (int s = 0; s < S; ++s) {
            float v = alpha[s];
            int from = start[s];
            if (s >= 1 && alpha[s - 1] > v) { v = alpha[s - 1]; from = start[s - 1]; }
            if (s >= 2 && (s & 1) && seq[(s - 1) / 2] != seq[(s - 3) / 2] &&
                alpha[s - 2] > v) { v = alpha[s - 2]; from = start[s - 2]; }
            if (s <= 1 && v < 0.0f) { v = 0.0f; from = t; }
            const float emit = (s & 1) ? e[seq[(s - 1) / 2]] : e[V - 1];
            nxt[s] = v + emit;
            nstart[s] = from;
        }
        memcpy(alpha, nxt, sizeof(float) * S);
        memcpy(start, nstart, sizeof(int) * S);
        for (int s = S - 2; s < S; ++s)
            if (alpha[s] > best) { best = alpha[s]; bs = start[s]; be = t; }
    }
    if (st) *st = bs;
    if (en) *en = be;
    return best;
}

/* Best raw (unnormalised) score over the precomputed segmentations of a phrase. */
static float b3_phrase_score(uint16_t off, uint8_t nseq, uint8_t letters,
                             int *st, int *en)
{
    if (!g_ready || !letters || !nseq) return -1e30f;
    float best = -1e30f;
    int bs = 0, be = 0;
    for (int i = 0; i < nseq; ++i) {
        const int idx = off + i;
        if (idx >= B3_SEQ_COUNT) break;
        int s = 0, e = 0;
        const float v = b3_score_seq(g_em, g_T, g_V, B3_SEQ_PIECE + g_seq_base[idx],
                                     B3_SEQ_LEN[idx], &s, &e);
        if (v > best) { best = v; bs = s; be = e; }
    }
    if (st) *st = bs;
    if (en) *en = be;
    return best;
}

b3_cmd_result_t m31_kws_b3_commands(const int8_t *logits, int frames, int stride,
                                    int out_exp, int input_peak)
{
    b3_cmd_result_t r;
    memset(&r, 0, sizeof(r));
    r.best = B3_CMD_NONE;
    r.frames = frames;
    const int64_t t0 = esp_timer_get_time();
    if (!logits || frames < B3_MIN_FRAMES || frames > B3_MAX_FRAMES) {
        ESP_LOGW(TAG, "KWS_B3_CMD gate=frames frames=%d", frames);
        return r;
    }
    if (input_peak < B3_MIN_PEAK) {
        ESP_LOGW(TAG, "KWS_B3_CMD gate=peak peak=%d frames=%d", input_peak, frames);
        return r;
    }
    if (!b3_prepare(logits, frames, stride, out_exp, input_peak)) {
        ESP_LOGW(TAG, "KWS_B3_CMD gate=prepare");
        return r;
    }
    float cls[B3_CMD_COUNT], span_st[B3_CMD_COUNT], span_en[B3_CMD_COUNT];
    const char *phrase[B3_CMD_COUNT];
    for (int i = 0; i < B3_CMD_COUNT; ++i) {
        cls[i] = -1e30f; span_st[i] = 0; span_en[i] = 0; phrase[i] = "";
    }
    for (int i = 0; i < B3_CMD_PHRASE_COUNT; ++i) {
        const b3_cmd_phrase_t *p = &B3_CMD_PHRASES[i];
        int s = 0, e = 0;
        float v = b3_phrase_score(p->off, p->nseq, p->letters, &s, &e);
        if (v <= -1e29f) continue;
        v /= (float)p->letters;
        const int c = p->cls;
        if (c >= 0 && c < B3_CMD_COUNT && v > cls[c]) {
            cls[c] = v; span_st[c] = (float)s; span_en[c] = (float)e; phrase[c] = B3_CMD_TEXT[i];
        }
    }
    /* Pick the best actionable class; yes/no are scored only for the log. */
    int best = -1, second = -1;
    for (int c = 1; c < B3_CMD_COUNT; ++c) {
        if (c == B3_CMD_YES || c == B3_CMD_NO || c == B3_CMD_DENIAL) continue;
        if (best < 0 || cls[c] > cls[best]) { second = best; best = c; }
        else if (second < 0 || cls[c] > cls[second]) second = c;
    }
    if (best < 0) return r;
    const float margin = second >= 0 ? cls[best] - cls[second] : 1.0f;
    const float denial = cls[B3_CMD_DENIAL];
    const float denial_gap = denial <= -1e29f ? 0.0f : cls[best] - denial;
    const int s = (int)span_st[best], e = (int)span_en[best];
    const int span = (e >= s) ? e - s + 1 : 0;
    r.best = (b3_cmd_t)best;
    r.phrase = phrase[best];
    r.score = cls[best];
    r.margin = margin;
    r.denial_gap = denial_gap;
    r.start = s; r.end = e;
    r.coverage = frames > 0 ? (float)span / (float)frames : 0.0f;

    const char *gate = "pass";
    if (denial > cls[best]) gate = "denial_win";
    else if (s < 0 || s > B3_START_MAX || e < s || e >= frames) gate = "span";
    else if (span * 100 < frames * (int)(B3_CMD_MIN_COV * 100)) gate = "coverage";
    else if (cls[best] < B3_CMD_MIN_SCORE) gate = "score";
    else if (margin < B3_CMD_MIN_MARGIN) gate = "margin";
    else if (denial_gap < B3_CMD_MIN_DENIAL) gate = "denial";
    else if ((best == B3_CMD_STOP || best == B3_CMD_BYE || best == B3_CMD_CONTINUE) &&
             margin < B3_CTRL_MIN_MARGIN) gate = "control_margin";
    else if (best == B3_CMD_LIGHTS_ON || best == B3_CMD_LIGHTS_OFF) {
        const float alt = best == B3_CMD_LIGHTS_ON ? cls[B3_CMD_LIGHTS_OFF] : cls[B3_CMD_LIGHTS_ON];
        if (cls[best] < B3_LIGHTS_MIN_SCORE) gate = "lights_score";
        else if (cls[best] - alt < B3_LIGHTS_MIN_GAP) gate = "lights_onoff";
        else if (span * 100 < frames * (int)(B3_LIGHTS_MIN_COV * 100)) gate = "lights_cov";
    }
    r.valid = !strcmp(gate, "pass");
    ESP_LOGI(TAG, "KWS_B3_CMD best=%s score=%.3f margin=%.3f denial_gap=%.3f cov=%.3f span=%d-%d frames=%d peak=%d gate=%s phrase=\"%s\" time_us=%" PRId64,
             CLASS_NAME[best], (double)cls[best], (double)margin, (double)denial_gap,
             (double)r.coverage, s, e, frames, input_peak, gate, phrase[best],
             esp_timer_get_time() - t0);
    ESP_LOGI(TAG, "KWS_B3_SCORES hello=%.2f caps=%.2f story=%.2f music=%.2f riddle=%.2f stop=%.2f bye=%.2f lon=%.2f loff=%.2f thanks=%.2f cont=%.2f deny=%.2f yes=%.2f no=%.2f",
             (double)cls[B3_CMD_HELLO], (double)cls[B3_CMD_CAPS], (double)cls[B3_CMD_STORY],
             (double)cls[B3_CMD_MUSIC], (double)cls[B3_CMD_RIDDLE], (double)cls[B3_CMD_STOP],
             (double)cls[B3_CMD_BYE], (double)cls[B3_CMD_LIGHTS_ON], (double)cls[B3_CMD_LIGHTS_OFF],
             (double)cls[B3_CMD_THANKS], (double)cls[B3_CMD_CONTINUE], (double)denial,
             (double)cls[B3_CMD_YES], (double)cls[B3_CMD_NO]);
    return r;
}

b3_title_result_t m31_kws_b3_music_title(void)
{
    b3_title_result_t r;
    memset(&r, 0, sizeof(r));
    if (!g_ready) return r;
    const int64_t t0 = esp_timer_get_time();
    float best = -1e30f, second = -1e30f;
    int bi = -1, bs = 0, be = 0;
    for (int i = 0; i < B3_MUSIC_TITLE_COUNT; ++i) {
        const b3_music_title_t *t = &B3_MUSIC_TITLES[i];
        int s = 0, e = 0;
        float v = b3_phrase_score(t->off, t->nseq, t->letters, &s, &e);
        if (v <= -1e29f) continue;
        v /= (float)t->letters;
        if (v > best) { second = best; best = v; bi = i; bs = s; be = e; }
        else if (v > second) second = v;
    }
    if (bi < 0) return r;
    const int frames = g_T;
    const int span = be >= bs ? be - bs + 1 : 0;
    r.number = B3_MUSIC_TITLES[bi].number;
    r.author = B3_MUSIC_TITLES[bi].author;
    r.name = B3_MUSIC_TITLE_NAMES[bi];
    r.score = best;
    r.margin = second > -1e29f ? best - second : 1.0f;
    r.coverage = frames > 0 ? (float)span / (float)frames : 0.0f;
    r.start = bs; r.end = be;
    const char *gate = "pass";
    if (frames < B3_MIN_FRAMES || frames > B3_MAX_FRAMES) gate = "frames";
    else if (span * 100 < frames * (int)(B3_TITLE_MIN_COV * 100)) gate = "coverage";
    else if (best < B3_TITLE_MIN_SCORE) gate = "score";
    else if (r.margin < B3_TITLE_MIN_MARGIN) gate = "margin";
    else if (bs < 0 || be < bs || be >= frames || bs > frames * 2 / 3) gate = "span";
    r.valid = !strcmp(gate, "pass");
    ESP_LOGI(TAG, "KWS_B3_TITLE number=%u name=\"%s\" author=%u score=%.3f margin=%.3f cov=%.3f span=%d-%d frames=%d gate=%s time_us=%" PRId64,
             r.number, r.name, r.author, (double)best, (double)r.margin,
             (double)r.coverage, bs, be, frames, gate, esp_timer_get_time() - t0);
    return r;
}

b3_author_result_t m31_kws_b3_author(void)
{
    b3_author_result_t r;
    memset(&r, 0, sizeof(r));
    if (!g_ready) return r;
    const int64_t t0 = esp_timer_get_time();
    float best = -1e30f, second = -1e30f;
    int bi = -1, bs = 0, be = 0;
    for (int i = 0; i < B3_AUTHOR_COUNT; ++i) {
        const b3_author_t *a = &B3_AUTHORS[i];
        int s = 0, e = 0;
        float v = b3_phrase_score(a->off, a->nseq, a->letters, &s, &e);
        if (v <= -1e29f) continue;
        v /= (float)a->letters;
        if (v > best) { second = best; best = v; bi = i; bs = s; be = e; }
        else if (v > second) second = v;
    }
    if (bi < 0) return r;
    const int frames = g_T;
    const int span = be >= bs ? be - bs + 1 : 0;
    r.index = B3_AUTHORS[bi].idx;
    r.name = B3_AUTHOR_NAMES[bi];
    r.score = best;
    r.margin = second > -1e29f ? best - second : 1.0f;
    r.coverage = frames > 0 ? (float)span / (float)frames : 0.0f;
    r.start = bs; r.end = be;
    const char *gate = "pass";
    if (frames < B3_MIN_FRAMES || frames > B3_MAX_FRAMES) gate = "frames";
    else if (span * 100 < frames * (int)(B3_AUTHOR_MIN_COV * 100)) gate = "coverage";
    else if (best < B3_AUTHOR_MIN_SCORE) gate = "score";
    else if (r.margin < B3_AUTHOR_MIN_MARGIN) gate = "margin";
    else if (bs < 0 || be < bs || be >= frames) gate = "span";
    r.valid = !strcmp(gate, "pass");
    ESP_LOGI(TAG, "KWS_B3_AUTHOR idx=%u name=\"%s\" score=%.3f margin=%.3f cov=%.3f span=%d-%d frames=%d gate=%s time_us=%" PRId64,
             r.index, r.name, (double)best, (double)r.margin, (double)r.coverage,
             bs, be, frames, gate, esp_timer_get_time() - t0);
    return r;
}
