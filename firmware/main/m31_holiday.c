#include "m31_holiday.h"
#include "m31_media.h"
#include <ctype.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
#include "esp_heap_caps.h"
#include "esp_log.h"

#ifndef M31_SD_ROOT
#define M31_SD_ROOT "/sdcard"
#endif

static const char *TAG = "m31_holiday";
#define PACK_MAX 2

typedef struct {
    char holiday[16];
    cJSON *root;
    cJSON *dialogue_root;
    cJSON *scenario;
    cJSON *game;
    cJSON *qa;
    cJSON *dialogue;
    int scenario_pos;
    int game_pos;
    int game_round;
    int dialogue_turn;
    bool game_wait_next;
    char game_answer[64];
    char last_toy[768];
} pack_t;

static pack_t g_packs[PACK_MAX];
static int g_pack_count;
static pack_t *g_active;
static char g_decision[96];

static void set_decision(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g_decision, sizeof(g_decision), fmt, ap);
    va_end(ap);
}

static void decision_for(pack_t *p, const char *kind, const char *id)
{
    if (p && id && id[0]) set_decision("expansion.%s.%s.%s", p->holiday, kind, id);
    else if (p) set_decision("expansion.%s.%s", p->holiday, kind);
}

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

bool m31_holiday_init(void)
{
    cJSON_Hooks hooks = { .malloc_fn = ps_malloc, .free_fn = ps_free };
    cJSON_InitHooks(&hooks);
    const struct { const char *name, *path, *dialogue_path; } packs[] = {
        {"christmas", M31_SD_ROOT "/common/holiday_expansion/christmas.json",
         M31_SD_ROOT "/christmas/dialogue.json"},
        {"halloween", M31_SD_ROOT "/common/holiday_expansion/halloween.json",
         M31_SD_ROOT "/halloween/dialogue.json"},
    };
    g_pack_count = 0;
    g_decision[0] = 0;
    for (size_t i = 0; i < sizeof(packs)/sizeof(packs[0]); ++i) {
        cJSON *root = load_json(packs[i].path);
        if (!root) continue;
        pack_t *p = &g_packs[g_pack_count++];
        memset(p, 0, sizeof(*p));
        snprintf(p->holiday, sizeof(p->holiday), "%s", packs[i].name);
        p->root = root;
        p->dialogue_root = load_json(packs[i].dialogue_path);
        ESP_LOGI(TAG, "PACK %s scenarios=%d games=%d qa=%d dialogue_groups=%d", p->holiday,
                 cJSON_GetArraySize(cJSON_GetObjectItem(root, "scenarios")),
                 cJSON_GetArraySize(cJSON_GetObjectItem(root, "games")),
                 cJSON_GetArraySize(cJSON_GetObjectItem(root, "qa")),
                 cJSON_GetArraySize(cJSON_GetObjectItem(p->dialogue_root, "groups")));
    }
    return g_pack_count > 0;
}

bool m31_holiday_active(void) { return g_active != NULL; }
const char *m31_holiday_name(void) { return g_active ? g_active->holiday : ""; }
const char *m31_holiday_decision(void) { return g_decision; }

void m31_holiday_clear(void)
{
    if (g_active) {
        g_active->scenario = NULL;
        g_active->game = NULL;
        g_active->qa = NULL;
        g_active->dialogue = NULL;
        g_active->dialogue_turn = 0;
        g_active->last_toy[0] = 0;
        g_active->scenario_pos = 0;
        g_active->game_pos = 0;
        g_active->game_round = 0;
        g_active->game_wait_next = false;
    }
    g_active = NULL;
}

static const char *js(cJSON *o, const char *k)
{
    cJSON *v = cJSON_GetObjectItemCaseSensitive(o, k);
    return cJSON_IsString(v) ? v->valuestring : "";
}

static cJSON *turns(cJSON *o) { return cJSON_GetObjectItemCaseSensitive(o, "turns"); }

static const char *toy_at(cJSON *t, int idx)
{
    cJSON *item = cJSON_GetArrayItem(t, idx);
    if (!cJSON_IsObject(item)) return NULL;
    if (strcmp(js(item, "speaker"), "toy") != 0) return NULL;
    const char *text = js(item, "text");
    return text[0] ? text : NULL;
}

static void set_last(pack_t *p, const char *text)
{
    if (text) snprintf(p->last_toy, sizeof(p->last_toy), "%s", text);
}

static int next_toy(cJSON *t, int from)
{
    for (int i = from; i < cJSON_GetArraySize(t); ++i) {
        if (toy_at(t, i)) return i;
    }
    return -1;
}

static bool qa_stopword(const char *t)
{
    static const char *const words[] = {
        "what","why","how","who","when","where","which","the","and","for","you","your",
        "does","did","can","could","would","should","tell","about","please","this","that","with",
        "all","are","was","were","has","have","had","from",
    };
    for (size_t i = 0; i < sizeof(words)/sizeof(words[0]); ++i) if (strcmp(t, words[i]) == 0) return true;
    return false;
}

static int tokens_common(const char *a, const char *b)
{
    char na[256], nb[256];
    m31_media_normalize(a, na, sizeof(na));
    m31_media_normalize(b, nb, sizeof(nb));
    int hit = 0;
    char target[260];
    snprintf(target, sizeof(target), " %s ", nb);
    for (char *save = NULL, *tok = strtok_r(na, " ", &save); tok; tok = strtok_r(NULL, " ", &save)) {
        const size_t len = strlen(tok);
        if (len < 3 || len > 60 || qa_stopword(tok)) continue;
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

static bool wants_stop(const char *text)
{
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    if (!n[0]) return false;
    if (strstr(n, "want to stop") || strstr(n, "stop now") || strcmp(n, "stop") == 0 ||
        strcmp(n, "stop please") == 0 || strcmp(n, "please stop") == 0 ||
        strcmp(n, "let s stop here") == 0 || strcmp(n, "lets stop here") == 0 ||
        strncmp(n, "no ", 3) == 0 || strcmp(n, "no") == 0 || strcmp(n, "nope") == 0) return true;
    if (strncmp(n, "goodbye", 7) == 0 || strncmp(n, "good bye", 8) == 0) return true;
    return false;
}

static bool wants_repeat(const char *text)
{
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    return strstr(n, "repeat") || strstr(n, "say that again") || strstr(n, "one more time");
}

static bool wants_skip(const char *text)
{
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    return strstr(n, "skip") || strstr(n, "another") || strstr(n, "different");
}

static bool contains_answer_phrase(const char *text, const char *answer)
{
    const size_t length = strlen(answer);
    if (!length) return false;
    for (const char *at = strstr(text, answer); at; at = strstr(at + length, answer)) {
        if ((at == text || at[-1] == ' ') && (!at[length] || at[length] == ' ')) return true;
    }
    return false;
}

static bool answer_matches(const char *text, const char *answer)
{
    char n[256], a[128];
    m31_media_normalize(text, n, sizeof(n));
    m31_media_normalize(answer, a, sizeof(a));
    if (contains_answer_phrase(n, a)) return true;
    if (strcmp(a, "socks") == 0 &&
        (contains_answer_phrase(n, "sock") || contains_answer_phrase(n, "sox"))) return true;
    if (strcmp(a, "pumpkin") == 0 && contains_answer_phrase(n, "punkin")) return true;
    return false;
}

static bool qa_match(pack_t *p, const char *text, cJSON **out, const char **answer)
{
    char input[256];
    m31_media_normalize(text, input, sizeof(input));
    if (!strchr(input, ' ')) return false;
    cJSON *qa = cJSON_GetObjectItemCaseSensitive(p->root, "qa");
    int best = 0;
    cJSON *best_item = NULL;
    bool tied = false;
    for (int i = 0; i < cJSON_GetArraySize(qa); ++i) {
        cJSON *item = cJSON_GetArrayItem(qa, i);
        cJSON *qs = cJSON_GetObjectItemCaseSensitive(item, "questions");
        for (int j = 0; j < cJSON_GetArraySize(qs); ++j) {
            const cJSON *question = cJSON_GetArrayItem(qs, j);
            if (!cJSON_IsString(question) || !question->valuestring) continue;
            char normalized[256];
            m31_media_normalize(question->valuestring, normalized, sizeof(normalized));
            if (!strcmp(input, normalized)) {
                *out = item;
                *answer = js(item, "answer");
                return (*answer)[0];
            }
            const int common = tokens_common(input, normalized);
            if (common >= 2 && common > best) {
                best = common;
                best_item = item;
                tied = false;
            } else if (common >= 2 && common == best && best_item != item) {
                tied = true;
            }
        }
    }
    if (!best_item || tied) return false;
    *out = best_item;
    *answer = js(best_item, "answer");
    return (*answer)[0];
}

/* 014 christmas/halloween dialogue.json: groups[topic].triggers -> turns[1..4].
   The first version matches exact normalized triggers and, for ASR variants, a
   unique two-token overlap; follow-up cues advance one turn. */
static bool dialogue_match(pack_t *p, const char *text, cJSON **out)
{
    if (!p->dialogue_root) return false;
    char input[256];
    m31_media_normalize(text, input, sizeof(input));
    if (!input[0]) return false;
    cJSON *groups = cJSON_GetObjectItemCaseSensitive(p->dialogue_root, "groups");
    int best = 0;
    cJSON *best_group = NULL;
    bool tied = false;
    for (int i = 0; i < cJSON_GetArraySize(groups); ++i) {
        cJSON *g = cJSON_GetArrayItem(groups, i);
        cJSON *triggers = cJSON_GetObjectItemCaseSensitive(g, "triggers");
        for (int j = 0; j < cJSON_GetArraySize(triggers); ++j) {
            const cJSON *trigger = cJSON_GetArrayItem(triggers, j);
            if (!cJSON_IsString(trigger) || !trigger->valuestring) continue;
            char normalized[256];
            m31_media_normalize(trigger->valuestring, normalized, sizeof(normalized));
            if (!strcmp(input, normalized)) { *out = g; return true; }
            const int common = tokens_common(input, normalized);
            if (common >= 2 && common > best) {
                best = common;
                best_group = g;
                tied = false;
            } else if (common >= 2 && common == best && best_group != g) {
                tied = true;
            }
        }
    }
    if (!best_group || tied) return false;
    *out = best_group;
    return true;
}

static const char *dialogue_text(cJSON *group, int idx)
{
    cJSON *turns = cJSON_GetObjectItemCaseSensitive(group, "turns");
    cJSON *item = cJSON_GetArrayItem(turns, idx);
    return cJSON_IsObject(item) ? js(item, "text") : "";
}

static bool start_dialogue(pack_t *p, const char *text, char *out, size_t cap)
{
    cJSON *group = NULL;
    if (!dialogue_match(p, text, &group)) return false;
    const char *first = dialogue_text(group, 0);
    if (!first[0]) return false;
    p->dialogue = group;
    p->dialogue_turn = 0;
    p->scenario = NULL;
    p->game = NULL;
    p->qa = NULL;
    g_active = p;
    snprintf(out, cap, "%s", first);
    decision_for(p, "dialogue", js(group, "topic"));
    return true;
}

static bool handle_dialogue(pack_t *p, const char *text, char *out, size_t cap)
{
    if (!p->dialogue) return false;
    cJSON *group = NULL;
    if (dialogue_match(p, text, &group) && group != p->dialogue) {
        const char *first = dialogue_text(group, 0);
        if (first[0]) {
            p->dialogue = group;
            p->dialogue_turn = 0;
            snprintf(out, cap, "%s", first);
            decision_for(p, "dialogue", js(group, "topic"));
            return true;
        }
    }
    if (wants_stop(text)) return false;  /* the router's stop path clears the holiday state */
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    const bool more = strstr(n, "more") || strstr(n, "why") || strstr(n, "what else") ||
                      strstr(n, "tell me more") || strstr(n, "and then") || strstr(n, "go on") ||
                      strstr(n, "really");
    if (!more) return false;
    const int next = p->dialogue_turn + 1;
    const char *t = dialogue_text(p->dialogue, next);
    if (t[0]) {
        p->dialogue_turn = next;
        snprintf(out, cap, "%s", t);
        return true;
    }
    p->dialogue = NULL;
    snprintf(out, cap, "That is what I know about that. You can ask me another %s question.", p->holiday);
    return true;
}

static bool start_scenario(pack_t *p, cJSON *s, char *out, size_t cap)
{
    p->scenario = s;
    p->game = NULL;
    p->qa = NULL;
    p->scenario_pos = 1;
    cJSON *t = turns(s);
    const char *text = toy_at(t, 1);
    if (!text) { p->scenario = NULL; return false; }
    set_last(p, text);
    snprintf(out, cap, "%s", text);
    g_active = p;
    decision_for(p, "scenario", js(s, "id"));
    return true;
}

static bool detect_scenario(pack_t *p, const char *text, cJSON **out)
{
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    cJSON *scenarios = cJSON_GetObjectItemCaseSensitive(p->root, "scenarios");
    const bool waiting = contains_answer_phrase(n, "christmas") &&
                         (contains_answer_phrase(n, "waiting") || contains_answer_phrase(n, "wait") ||
                          contains_answer_phrase(n, "days away") || contains_answer_phrase(n, "looking forward"));
    if (strcmp(p->holiday, "christmas") == 0 && waiting) {
        for (int i = 0; i < cJSON_GetArraySize(scenarios); ++i) {
            cJSON *s = cJSON_GetArrayItem(scenarios, i);
            if (!strcmp(js(s, "id"), "CH-S06")) { *out = s; return true; }
        }
    }
    if (strcmp(p->holiday, "christmas") == 0 &&
        (strstr(n, "miss") || strstr(n, "sad")) &&
        (strstr(n, "dad") || strstr(n, "mom") || strstr(n, "christmas"))) {
        for (int i = 0; i < cJSON_GetArraySize(scenarios); ++i) {
            cJSON *s = cJSON_GetArrayItem(scenarios, i);
            if (strcmp(js(s, "id"), "CH-S01") == 0) { *out = s; return true; }
        }
    }
    if (strcmp(p->holiday, "halloween") == 0 &&
        strstr(n, "halloween") && (strstr(n, "scare") || strstr(n, "loud") || strstr(n, "sound"))) {
        for (int i = 0; i < cJSON_GetArraySize(scenarios); ++i) {
            cJSON *s = cJSON_GetArrayItem(scenarios, i);
            if (strcmp(js(s, "id"), "hwd-s01-loud-hallway") == 0) { *out = s; return true; }
        }
    }
    int best = 0;
    cJSON *best_s = NULL;
    for (int i = 0; i < cJSON_GetArraySize(scenarios); ++i) {
        cJSON *s = cJSON_GetArrayItem(scenarios, i);
        int c = tokens_common(text, js(s, "child_opening"));
        const char *title = js(s, "title");
        if (*title && strstr(n, title)) c += 2;
        if (c > best) { best = c; best_s = s; }
    }
    if (best >= 3) { *out = best_s; return true; }
    return false;
}

static bool start_game(pack_t *p, const char *text, char *out, size_t cap);

bool m31_holiday_start(const char *text, char *out, size_t cap)
{
    if (!text || !out || cap == 0) return false;
    char req[256];
    m31_media_normalize(text, req, sizeof(req));
    if (strstr(req, "riddle") || strstr(req, "game")) {
        for (int i = 0; i < g_pack_count; ++i) {
            if (contains_answer_phrase(req, "halloween") && strcmp(g_packs[i].holiday, "halloween")) continue;
            if (contains_answer_phrase(req, "christmas") && strcmp(g_packs[i].holiday, "christmas")) continue;
            if (start_game(&g_packs[i], text, out, cap)) return true;
        }
    }
    for (int pass = 0; pass < 2; ++pass) {
        for (int i = 0; i < g_pack_count; ++i) {
            pack_t *p = &g_packs[i];
            if (pass == 0) {
                cJSON *s = NULL;
                if (detect_scenario(p, text, &s)) {
                    if (start_scenario(p, s, out, cap)) return true;
                }
            } else {
                cJSON *qa = NULL;
                const char *answer = NULL;
                if (qa_match(p, text, &qa, &answer)) {
                    p->qa = qa; p->scenario = NULL; p->game = NULL;
                    snprintf(out, cap, "%s", answer);
                    g_active = p;
                    decision_for(p, "qa", js(qa, "id"));
                    return true;
                }
            }
        }
    }
    for (int i = 0; i < g_pack_count; ++i) {
        pack_t *p = &g_packs[i];
        if (contains_answer_phrase(req, "halloween") && strcmp(p->holiday, "halloween")) continue;
        if (contains_answer_phrase(req, "christmas") && strcmp(p->holiday, "christmas")) continue;
        if (start_dialogue(p, text, out, cap)) return true;
    }
    return false;
}

static bool start_game(pack_t *p, const char *text, char *out, size_t cap)
{
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    cJSON *games = cJSON_GetObjectItemCaseSensitive(p->root, "games");
    cJSON *g = NULL;
    for (int i = 0; i < cJSON_GetArraySize(games); ++i) {
        cJSON *item = cJSON_GetArrayItem(games, i);
        const char *title = js(item, "title");
        if (strstr(n, "winter") && strstr(title, "window")) { g = item; break; }
        if (strstr(n, "costume") && strstr(title, "costume")) { g = item; break; }
        if (!g) g = item;
    }
    if (!g) return false;
    p->game = g; p->scenario = NULL; p->qa = NULL;
    p->game_wait_next = false;
    cJSON *t = turns(g);
    p->game_pos = 0;
    const char *first = toy_at(t, 0);
    if (!first) return false;
    const char *second = toy_at(t, 1);
    if (second) {
        snprintf(out, cap, "%s|%s", first, second);
        p->game_pos = 1;
    } else snprintf(out, cap, "%s", first);
    set_last(p, out);
    g_active = p;
    decision_for(p, "game", js(g, "id"));
    return true;
}

static bool handle_game(pack_t *p, const char *text, char *out, size_t cap)
{
    cJSON *t = turns(p->game);
    char n[256];
    m31_media_normalize(text, n, sizeof(n));
    if (wants_stop(text)) {
        decision_for(p, "game", "exit");
        snprintf(out, cap, "Okay. We can stop here. You can talk to a grown-up anytime.");
        m31_holiday_clear();
        return true;
    }
    if (wants_skip(text)) {
        decision_for(p, "game", "exit");
        m31_holiday_clear();
        snprintf(out, cap, "Okay. We can stop here. You can talk to a grown-up anytime.");
        return true;
    }
    if (wants_repeat(text)) { snprintf(out, cap, "%s", p->last_toy); return true; }
    const char *id = js(p->game, "id");
    const bool sequence = !strncmp(id, "hwd-g0", 6) && id[6] >= '1' && id[6] <= '3';
    if (sequence) {
        decision_for(p, "game", id);
        if (p->game_wait_next) {
            if (!contains_answer_phrase(n, "yes") && !contains_answer_phrase(n, "one more")) {
                snprintf(out, cap, "Would you like another clue, or shall we stop?");
                return true;
            }
            const int next = next_toy(t, p->game_pos + 1);
            if (next < 0) { m31_holiday_clear(); snprintf(out, cap, "Good job."); return true; }
            p->game_pos = next;
            p->game_wait_next = false;
            set_last(p, toy_at(t, next));
            snprintf(out, cap, "%s", p->last_toy);
            return true;
        }
        char expected[160];
        m31_media_normalize(js(cJSON_GetArrayItem(t, p->game_pos + 1), "text"), expected, sizeof(expected));
        const char *word = expected;
        if (!strncmp(word, "an ", 3)) word += 3;
        else if (!strncmp(word, "a ", 2)) word += 2;
        if (!answer_matches(text, word) || contains_answer_phrase(n, "not")) {
            snprintf(out, cap, "Let's try that clue again.|%s", p->last_toy);
            return true;
        }
        const int feedback = next_toy(t, p->game_pos + 1);
        if (feedback < 0) { m31_holiday_clear(); snprintf(out, cap, "Good job."); return true; }
        p->game_pos = feedback;
        set_last(p, toy_at(t, feedback));
        snprintf(out, cap, "%s", p->last_toy);
        if (next_toy(t, feedback + 1) >= 0) p->game_wait_next = true;
        else m31_holiday_clear();
        return true;
    }
    if (answer_matches(text, js(p->game, "answer"))) {
        decision_for(p, "game", js(p->game, "id"));
        int idx = -1;
        for (int i = p->game_pos + 1; i < cJSON_GetArraySize(t); ++i) {
            const char *s = toy_at(t, i);
            if (!s) continue;
            char sn[768];
            m31_media_normalize(s, sn, sizeof(sn));
            if (strstr(sn, "yes") || strstr(sn, "you found") || strstr(sn, "that is right") || strstr(sn, "correct")) {
                idx = i;
                break;
            }
        }
        if (idx < 0) idx = next_toy(t, p->game_pos + 1);
        if (idx >= 0) {
            const char *s = toy_at(t, idx);
            set_last(p, s);
            p->game_pos = idx;
            snprintf(out, cap, "%s", s);
            m31_holiday_clear();
            g_active = p;
            return true;
        }
        m31_holiday_clear();
        snprintf(out, cap, "Good job.");
        return true;
    }
    int hint = next_toy(t, p->game_pos + 1);
    if (hint >= 0) {
        decision_for(p, "game", js(p->game, "id"));
        const char *s = toy_at(t, hint);
        set_last(p, s);
        p->game_pos = hint;
        snprintf(out, cap, "%s", s);
        return true;
    }
    snprintf(out, cap, "I did not catch that. Please say it again.");
    return true;
}

static bool handle_scenario(pack_t *p, const char *text, char *out, size_t cap)
{
    cJSON *t = turns(p->scenario);
    if (wants_repeat(text)) { snprintf(out, cap, "%s", p->last_toy); return true; }
    if (wants_stop(text)) {
        decision_for(p, "scenario", "exit");
        snprintf(out, cap, "Okay. We can stop here. Your grown-up is nearby if you want to talk more.");
        m31_holiday_clear();
        return true;
    }
    char response[256], expected[256];
    m31_media_normalize(text, response, sizeof(response));
    m31_media_normalize(js(cJSON_GetArrayItem(t, p->scenario_pos + 1), "text"), expected, sizeof(expected));
    const int idx = next_toy(t, p->scenario_pos + 1);
    if (idx >= 0 && !strcmp(js(p->scenario, "id"), "CH-S01") && !strcmp(expected, "draw") &&
        !contains_answer_phrase(response, "not") &&
        (contains_answer_phrase(response, "say it") || contains_answer_phrase(response, "say it out loud"))) {
        p->scenario_pos = idx;
        snprintf(out, cap, "You can say it out loud when you feel ready. Try saying, I was thinking of you today. Would you like to stop here?");
        set_last(p, out);
        decision_for(p, "scenario", js(p->scenario, "id"));
        return true;
    }
    if (idx >= 0 && (!expected[0] || contains_answer_phrase(response, "not") ||
        (!contains_answer_phrase(response, expected) &&
         tokens_common(response, expected) < (strchr(expected, ' ') ? 2 : 1)))) {
        decision_for(p, "scenario", js(p->scenario, "id"));
        snprintf(out, cap, "We can take our time.|%s", p->last_toy);
        return true;
    }
    if (idx >= 0) {
        const char *s = toy_at(t, idx);
        set_last(p, s);
        p->scenario_pos = idx;
        snprintf(out, cap, "%s", s);
        return true;
    }
    decision_for(p, "scenario", "exit");
    m31_holiday_clear();
    snprintf(out, cap, "Okay. We can stop here. Your grown-up is nearby if you want to talk more.");
    return true;
}

bool m31_holiday_handle(const char *text, char *out, size_t cap)
{
    if (!g_active || !text || !out || cap == 0) return false;
    if (g_active->dialogue) return handle_dialogue(g_active, text, out, cap);
    if (g_active->qa) {
        if (wants_repeat(text)) { snprintf(out, cap, "%s", js(g_active->qa, "answer")); return true; }
        m31_holiday_clear();
        return false;
    }
    if (g_active->game) return handle_game(g_active, text, out, cap);
    if (g_active->scenario) return handle_scenario(g_active, text, out, cap);
    return false;
}

bool m31_holiday_qa(const char *text, char *out, size_t cap)
{
    for (int i = 0; i < g_pack_count; ++i) {
        cJSON *qa = NULL;
        const char *answer = NULL;
        if (qa_match(&g_packs[i], text, &qa, &answer)) {
            m31_holiday_clear();
            g_packs[i].qa = qa;
            g_active = &g_packs[i];
            snprintf(out, cap, "%s", answer);
            decision_for(&g_packs[i], "qa", js(qa, "id"));
            return true;
        }
    }
    return false;
}
bool m31_holiday_start_qa_id(const char *holiday, const char *qa_id, char *out, size_t cap)
{
    if (!holiday || !qa_id || !out || cap == 0) return false;
    for (int i = 0; i < g_pack_count; ++i) {
        pack_t *p = &g_packs[i];
        if (strcmp(p->holiday, holiday) != 0) continue;
        cJSON *qa = cJSON_GetObjectItemCaseSensitive(p->root, "qa");
        for (int j = 0; j < cJSON_GetArraySize(qa); ++j) {
            cJSON *item = cJSON_GetArrayItem(qa, j);
            if (strcmp(js(item, "id"), qa_id) != 0) continue;
            const char *answer = js(item, "answer");
            if (!answer[0]) return false;
            m31_holiday_clear();
            p->qa = item;
            p->scenario = NULL;
            p->game = NULL;
            g_active = p;
            snprintf(out, cap, "%s", answer);
            decision_for(p, "qa", qa_id);
            return true;
        }
    }
    return false;
}
