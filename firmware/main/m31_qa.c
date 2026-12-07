#include "m31_qa.h"
#include "m31_media.h"
#include <stdio.h>
#include <string.h>
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_log.h"

#ifndef M31_SD_ROOT
#define M31_SD_ROOT "/sdcard"
#endif

static const char *TAG = "m31_qa";
static cJSON *g_root;
static cJSON *g_active;
static int g_turn;
static uint64_t g_last_ms;
static char g_decision[96];

static void *ps_malloc(size_t n) { return heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT); }
static void ps_free(void *p) { heap_caps_free(p); }

static cJSON *load_json(const char *path)
{
    FILE *f = fopen(path, "rb");
    if (!f) { ESP_LOGE(TAG, "OPEN_FAIL %s", path); return NULL; }
    if (fseek(f, 0, SEEK_END) != 0) { fclose(f); return NULL; }
    long n = ftell(f);
    if (n <= 0 || n > 512 * 1024) { fclose(f); return NULL; }
    rewind(f);
    char *buf = ps_malloc((size_t)n + 1);
    if (!buf) { fclose(f); return NULL; }
    size_t got = fread(buf, 1, (size_t)n, f);
    fclose(f);
    buf[got] = 0;
    cJSON *j = cJSON_Parse(buf);
    heap_caps_free(buf);
    if (!j) ESP_LOGE(TAG, "JSON_FAIL %s", path);
    return j;
}

static bool stopword(const char *t)
{
    static const char *const words[] = {
        "what","why","how","who","when","where","which","the","and","for","you","your",
        "does","did","can","could","would","should","tell","about","please","this","that","with",
        "all","are","was","were","has","have","had","from","me","my","i","is","it","a","an",
    };
    for (size_t i = 0; i < sizeof(words)/sizeof(words[0]); ++i) if (strcmp(t, words[i]) == 0) return true;
    return false;
}

static int common_tokens(const char *a, const char *b)
{
    char na[256], nb[256];
    m31_media_normalize(a, na, sizeof(na));
    m31_media_normalize(b, nb, sizeof(nb));
    int hit = 0;
    char target[260];
    snprintf(target, sizeof(target), " %s ", nb);
    for (char *save = NULL, *tok = strtok_r(na, " ", &save); tok; tok = strtok_r(NULL, " ", &save)) {
        const size_t len = strlen(tok);
        if (len < 3 || len > 60 || stopword(tok)) continue;
        char padded[64];
        snprintf(padded, sizeof(padded), " %s ", tok);
        char *found = strstr(target, padded);
        if (!found) continue;
        ++hit;
        while (found) {
            memset(found + 1, '_', len);
            found = strstr(found + len + 1, padded);
        }
    }
    return hit;
}

static bool read_answer(const char *rel, char *out, size_t cap)
{
    char path[256];
    snprintf(path, sizeof(path), "%s/common/qa/%s", M31_SD_ROOT, rel);
    FILE *f = fopen(path, "rb");
    if (!f) return false;
    size_t n = fread(out, 1, cap - 1, f);
    fclose(f);
    out[n] = 0;
    while (n && (out[n - 1] == '\n' || out[n - 1] == '\r' || out[n - 1] == ' ')) out[--n] = 0;
    return n > 0;
}

bool m31_qa_init(void)
{
    cJSON_Hooks hooks = { .malloc_fn = ps_malloc, .free_fn = ps_free };
    cJSON_InitHooks(&hooks);
    g_root = load_json(M31_SD_ROOT "/common/qa/index.json");
    if (!g_root) return false;
    ESP_LOGI(TAG, "QA_INDEX entries=%d", cJSON_GetArraySize(cJSON_GetObjectItem(g_root, "entries")));
    return true;
}

const char *m31_qa_decision(void) { return g_decision; }

bool m31_qa_reply(const char *text, uint64_t now_ms, char *out, size_t cap)
{
    if (!g_root || !text || !out || cap == 0) return false;
    char input[256];
    m31_media_normalize(text, input, sizeof(input));
    if (!input[0]) return false;
    cJSON *entries = cJSON_GetObjectItem(g_root, "entries");
    int best = 0;
    cJSON *best_entry = NULL;
    bool tied = false;
    for (int i = 0; i < cJSON_GetArraySize(entries); ++i) {
        cJSON *entry = cJSON_GetArrayItem(entries, i);
        cJSON *questions = cJSON_GetObjectItem(entry, "questions");
        for (int j = 0; j < cJSON_GetArraySize(questions); ++j) {
            const cJSON *q = cJSON_GetArrayItem(questions, j);
            if (!cJSON_IsString(q) || !q->valuestring) continue;
            char normalized[256];
            m31_media_normalize(q->valuestring, normalized, sizeof(normalized));
            if (!strcmp(input, normalized)) {
                best_entry = entry;
                best = 1000;
                tied = false;
                goto matched;
            }
            const int common = common_tokens(input, normalized);
            if (common >= 2 && common > best) {
                best = common;
                best_entry = entry;
                tied = false;
            } else if (common >= 2 && common == best && best_entry != entry) {
                tied = true;
            }
        }
    }
matched:
    if (!best_entry || tied) return false;
    const cJSON *id = cJSON_GetObjectItem(best_entry, "answer_id");
    const cJSON *turns = cJSON_GetObjectItem(best_entry, "turns");
    if (cJSON_IsArray(turns) && cJSON_GetArraySize(turns) > 0) {
        const cJSON *t0 = cJSON_GetArrayItem(turns, 0);
        if (cJSON_IsString(t0) && t0->valuestring[0]) {
            snprintf(out, cap, "%s", t0->valuestring);
            g_active = best_entry;
            g_turn = 0;
            g_last_ms = now_ms;
            snprintf(g_decision, sizeof(g_decision), "qa.%s", cJSON_IsString(id) ? id->valuestring : "common");
            return true;
        }
    }
    const char *rel = cJSON_GetObjectItem(best_entry, "path") &&
                      cJSON_IsString(cJSON_GetObjectItem(best_entry, "path"))
                          ? cJSON_GetObjectItem(best_entry, "path")->valuestring : "";
    if (!rel[0] || !read_answer(rel, out, cap)) return false;
    g_active = NULL;
    snprintf(g_decision, sizeof(g_decision), "qa.%s", cJSON_IsString(id) ? id->valuestring : "common");
    return true;
}

void m31_qa_clear(void) { g_active = NULL; g_turn = 0; }

bool m31_qa_more(uint64_t now_ms, char *out, size_t cap)
{
    if (!g_active || !out || cap == 0) return false;
    if (now_ms - g_last_ms > 120000) { m31_qa_clear(); return false; }
    const cJSON *turns = cJSON_GetObjectItem(g_active, "turns");
    const int next = g_turn + 1;
    if (!cJSON_IsArray(turns) || next >= cJSON_GetArraySize(turns)) { m31_qa_clear(); return false; }
    const cJSON *t = cJSON_GetArrayItem(turns, next);
    if (!cJSON_IsString(t) || !t->valuestring[0]) { m31_qa_clear(); return false; }
    snprintf(out, cap, "%s", t->valuestring);
    g_turn = next;
    g_last_ms = now_ms;
    const cJSON *id = cJSON_GetObjectItem(g_active, "answer_id");
    snprintf(g_decision, sizeof(g_decision), "qa.%s", cJSON_IsString(id) ? id->valuestring : "common");
    return true;
}
