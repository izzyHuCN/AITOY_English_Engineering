#include "m31_media.h"
#include <ctype.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint16_t number;
    uint8_t kind;
    uint8_t flags;
    uint32_t call_name_off;
    uint32_t title_off;
    uint32_t author_off;
    uint32_t path_off;
    uint32_t aliases_off;
    uint32_t duration_ms;
} __attribute__((packed)) raw_entry_t;

static const uint8_t *g_base;
static size_t g_size;
static const raw_entry_t *g_entries;
static uint32_t g_count;
static const char *g_pool;

static uint32_t le32(const void *p)
{
    const uint8_t *b = p;
    return (uint32_t)b[0] | ((uint32_t)b[1] << 8) | ((uint32_t)b[2] << 16) | ((uint32_t)b[3] << 24);
}

bool m31_media_init(const void *blob, size_t size)
{
    if (!blob || size < 12) return false;
    const uint8_t *b = blob;
    if (memcmp(b, M31_MEDIA_MAGIC, 8) != 0) return false;
    const uint32_t count = le32(b + 8);
    if (count == 0 || count > 4000) return false;
    const size_t entries = (size_t)count * sizeof(raw_entry_t);
    if (12 + entries > size) return false;
    g_base = b; g_size = size; g_count = count;
    g_entries = (const raw_entry_t *)(b + 12);
    g_pool = (const char *)(b + 12 + entries);
    return true;
}

size_t m31_media_count(void) { return g_count; }

static const char *str_at(uint32_t off)
{
    if (!g_pool || off >= g_size) return "";
    const char *p = g_pool + off;
    const char *end = (const char *)g_base + g_size;
    if (p >= end) return "";
    if (!memchr(p, 0, (size_t)(end - p))) return "";
    return p;
}

bool m31_media_get(size_t index, m31_media_entry_t *out)
{
    if (!out || index >= g_count) return false;
    const raw_entry_t *r = &g_entries[index];
    out->number = r->number;
    out->kind = r->kind;
    out->flags = r->flags;
    out->call_name = str_at(r->call_name_off);
    out->title = str_at(r->title_off);
    out->author = str_at(r->author_off);
    out->path = str_at(r->path_off);
    out->aliases = str_at(r->aliases_off);
    out->duration_ms = r->duration_ms;
    return out->number > 0 && out->path[0];
}

bool m31_media_find(uint8_t kind, uint16_t number, m31_media_entry_t *out)
{
    for (uint32_t i = 0; i < g_count; ++i) {
        if (g_entries[i].kind == kind && g_entries[i].number == number) {
            return m31_media_get(i, out);
        }
    }
    return false;
}

bool m31_media_next(uint8_t kind, uint16_t current, m31_media_entry_t *out)
{
    uint16_t max_number = 0;
    for (uint32_t i = 0; i < g_count; ++i) {
        if (g_entries[i].kind == kind && g_entries[i].number > max_number) max_number = g_entries[i].number;
    }
    if (max_number == 0) return false;
    for (uint16_t step = 1; step <= max_number; ++step) {
        uint16_t n = (uint16_t)(current + step);
        if (n > max_number) n = (uint16_t)(n - max_number);
        if (m31_media_find(kind, n, out)) return true;
    }
    return false;
}

void m31_media_normalize(const char *in, char *out, size_t cap)
{
    if (!out || cap == 0) return;
    size_t n = 0;
    bool space = false;
    for (const unsigned char *p = (const unsigned char *)(in ? in : ""); *p; ++p) {
        unsigned char c = *p;
        if (c >= 0x80) continue;
        if (isalnum(c)) {
            if (space && n + 1 < cap) out[n++] = ' ';
            space = false;
            if (n + 1 < cap) out[n++] = (char)tolower(c);
        } else if (c == '\'' || c == '-' || c == '_') {
            space = true;
        } else {
            space = true;
        }
    }
    out[n] = 0;
}

static const char *skip_article(const char *name)
{
    return strncmp(name, "the ", 4) == 0 ? name + 4 : name;
}

static float alias_score(const char *aliases, const char *query)
{
    if (!aliases || !*aliases) return 0.0f;
    float best = 0.0f;
    const char *p = aliases;
    while (*p) {
        char one[96];
        size_t n = 0;
        while (*p && n + 1 < sizeof(one)) one[n++] = *p++;
        one[n] = 0;
        if (*p) ++p;
        char norm[96];
        m31_media_normalize(one, norm, sizeof(norm));
        if (norm[0] && strcmp(norm, query) == 0) return 1.0f;
        if (norm[0] && strstr(query, norm) && strlen(norm) >= 4) {
            float s = 0.90f;
            if (s > best) best = s;
        }
    }
    return best;
}

static const char *author_key(const char *author, char *buffer, size_t cap)
{
    m31_media_normalize(author, buffer, cap);
    const char *key = skip_article(buffer);
    if (!strcmp(key, "mj")) return "michael jackson";
    if (!strcmp(key, "brothers grimm") || !strcmp(key, "grimm brothers")) {
        return "jacob grimm and wilhelm grimm";
    }
    return key;
}

bool m31_media_matches_author(const m31_media_entry_t *entry, const char *author)
{
    if (!entry || !author || !*author) return false;
    char actual[128], requested[128];
    const char *a = author_key(entry->author, actual, sizeof(actual));
    const char *q = author_key(author, requested, sizeof(requested));
    return *a && *q && !strcmp(a, q);
}

size_t m31_media_author_pick(uint8_t kind, const char *author, size_t index, m31_media_entry_t *out)
{
    char actual[128], requested[128];
    const char *query = author_key(author, requested, sizeof(requested));
    if (!*query) return 0;
    size_t count = 0;
    uint32_t previous_offset = UINT32_MAX;
    bool match = false;
    for (size_t i = 0; i < g_count; ++i) {
        if (g_entries[i].kind != kind) continue;
        const uint32_t offset = g_entries[i].author_off;
        if (offset != previous_offset) {
            match = !strcmp(author_key(str_at(offset), actual, sizeof(actual)), query);
            previous_offset = offset;
        }
        if (!match || !g_entries[i].number || !str_at(g_entries[i].path_off)[0]) continue;
        if (out && count == index) m31_media_get(i, out);
        ++count;
    }
    return count;
}

bool m31_media_find_exact_name(uint8_t kind, const char *query, const char *author, m31_media_entry_t *out)
{
    char n[192];
    m31_media_normalize(query, n, sizeof(n));
    if (!n[0]) return false;
    bool matched = false;
    for (size_t i = 0; i < g_count; ++i) {
        m31_media_entry_t entry;
        char name[192], title[192];
        if (g_entries[i].kind != kind || !m31_media_get(i, &entry) ||
            (author && !m31_media_matches_author(&entry, author))) continue;
        m31_media_normalize(entry.call_name, name, sizeof(name));
        m31_media_normalize(entry.title, title, sizeof(title));
        if (strcmp(n, name) && strcmp(n, title) && alias_score(entry.aliases, n) < 1.0f) continue;
        if (matched) return false;
        if (out) *out = entry;
        matched = true;
    }
    return matched;
}

static int levenshtein(const char *a, const char *b)
{
    size_t la = strlen(a), lb = strlen(b);
    if (la > 80 || lb > 80) return 999;
    int prev[81], cur[81];
    for (size_t j = 0; j <= lb; ++j) prev[j] = (int)j;
    for (size_t i = 1; i <= la; ++i) {
        cur[0] = (int)i;
        for (size_t j = 1; j <= lb; ++j) {
            int cost = a[i - 1] == b[j - 1] ? 0 : 1;
            int v = prev[j] + 1;
            if (cur[j - 1] + 1 < v) v = cur[j - 1] + 1;
            if (prev[j - 1] + cost < v) v = prev[j - 1] + cost;
            cur[j] = v;
        }
        memcpy(prev, cur, (lb + 1) * sizeof(int));
    }
    return prev[lb];
}

static float name_score(const char *name, const char *query)
{
    if (!name || !*name) return 0.0f;
    char norm[96];
    m31_media_normalize(name, norm, sizeof(norm));
    if (!norm[0]) return 0.0f;
    if (strcmp(norm, query) == 0) return 1.0f;
    if (strlen(norm) >= 4 && strstr(query, norm)) return 0.95f;
    if (strlen(query) >= 4 && strstr(norm, query)) return 0.90f;
    size_t hit = 0, total = 0;
    char tmp[96];
    strncpy(tmp, norm, sizeof(tmp) - 1); tmp[sizeof(tmp) - 1] = 0;
    for (char *save = NULL, *tok = strtok_r(tmp, " ", &save); tok; tok = strtok_r(NULL, " ", &save)) {
        ++total;
        char needle[96];
        snprintf(needle, sizeof(needle), " %s ", query);
        char padded[128];
        snprintf(padded, sizeof(padded), " %s ", tok);
        if (strstr(needle, padded)) ++hit;
    }
    if (total && (float)hit / (float)total >= 0.66f) return 0.70f + 0.20f * (float)hit / (float)total;
    if (strlen(norm) <= 40 && strlen(query) <= 40) {
        int d = levenshtein(norm, query);
        int m = (int)(strlen(norm) > strlen(query) ? strlen(norm) : strlen(query));
        float s = m ? 1.0f - (float)d / (float)m : 0.0f;
        if (s >= 0.72f) return s * 0.85f;
    }
    return 0.0f;
}

size_t m31_media_rank_names(uint8_t kind, const char *query, m31_media_entry_t out[2], float scores[2])
{
    char q[96];
    m31_media_normalize(query, q, sizeof(q));
    scores[0] = scores[1] = 0.0f;
    if (!q[0]) return 0;
    for (uint32_t i = 0; i < g_count; ++i) {
        if (g_entries[i].kind != kind) continue;
        m31_media_entry_t e;
        if (!m31_media_get(i, &e)) continue;
        float s = name_score(e.call_name, q);
        float t = name_score(e.title, q);
        if (t > s) s = t;
        float a = alias_score(e.aliases, q);
        if (a > s) s = a;
        if (s > scores[0]) {
            scores[1] = scores[0];
            if (scores[1] > 0) out[1] = out[0];
            scores[0] = s;
            out[0] = e;
        } else if (s > scores[1]) {
            scores[1] = s;
            out[1] = e;
        }
    }
    return scores[1] >= 0.62f ? 2 : scores[0] >= 0.62f ? 1 : 0;
}

bool m31_media_find_name(uint8_t kind, const char *query, m31_media_entry_t *out, float *score_out)
{
    m31_media_entry_t ranked[2];
    float scores[2];
    if (!m31_media_rank_names(kind, query, ranked, scores)) return false;
    if (out) *out = ranked[0];
    if (score_out) *score_out = scores[0];
    return true;
}

static const char *const ONES[] = {"zero","one","two","three","four","five","six","seven","eight","nine","ten",
    "eleven","twelve","thirteen","fourteen","fifteen","sixteen","seventeen","eighteen","nineteen"};
static const char *const TENS[] = {"","","twenty","thirty","forty","fifty","sixty","seventy","eighty","ninety"};

static int word_value(const char *w)
{
    for (int i = 0; i < 20; ++i) if (strcmp(w, ONES[i]) == 0) return i;
    for (int i = 2; i < 10; ++i) if (strcmp(w, TENS[i]) == 0) return i * 10;
    return -1;
}

static int final_number_word(const char *word)
{
    const int cardinal = word_value(word);
    if (cardinal >= 0) return cardinal;
    static const char *const ordinals[] = {
        "zeroth", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth",
        "ninth", "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
        "sixteenth", "seventeenth", "eighteenth", "nineteenth",
    };
    static const char *const tens[] = {
        "twentieth", "thirtieth", "fortieth", "fiftieth", "sixtieth", "seventieth", "eightieth", "ninetieth",
    };
    for (int i = 1; i < 20; ++i) if (!strcmp(word, ordinals[i])) return i;
    for (int i = 0; i < 8; ++i) if (!strcmp(word, tens[i])) return 20 + i * 10;
    return -1;
}

int m31_media_repair_number_words(const char *in, char *out, size_t cap)
{
    if (!out || cap == 0) return -1;
    size_t n = 0;
    char tmp[256];
    snprintf(tmp, sizeof(tmp), "%s", in ? in : "");
    for (char *p = tmp; *p; ++p) *p = (char)tolower((unsigned char)*p);
    static const struct { const char *bad; const char *good; } fixes[] = {
        {"handdre","hundred"},{"handred","hundred"},{"hundur","hundred"},{"hundr","hundred"},
        {"hunderd","hundred"},{"hundered","hundred"},{"anddur","hundred"},
        {"fiften","fifteen"},{"fivety","fifty"},{"for ty","forty"},{"fourty","forty"},
    };
    for (size_t i = 0; i < sizeof(fixes)/sizeof(fixes[0]); ++i) {
        char *at = tmp;
        const size_t bl = strlen(fixes[i].bad), gl = strlen(fixes[i].good);
        while ((at = strstr(at, fixes[i].bad)) != NULL) {
            bool whole = (at == tmp || at[-1] == ' ') && (at[bl] == 0 || at[bl] == ' ');
            if (!whole) { at += bl; continue; }
            if (strlen(tmp) - bl + gl + 1 > sizeof(tmp)) break;
            memmove(at + gl, at + bl, strlen(at + bl) + 1);
            memcpy(at, fixes[i].good, gl);
            at += gl;
        }
    }
    char norm[256];
    m31_media_normalize(tmp, norm, sizeof(norm));
    for (char *save = NULL, *tok = strtok_r(norm, " ", &save); tok; tok = strtok_r(NULL, " ", &save)) {
        int v = word_value(tok);
        if (v >= 0 || strcmp(tok,"hundred")==0 || strcmp(tok,"thousand")==0 || strcmp(tok,"and")==0) {
            int w = snprintf(out + n, cap > n ? cap - n : 0, "%s%s", n ? " " : "", tok);
            if (w < 0 || (size_t)w >= (cap > n ? cap - n : 0)) return -1;
            n += (size_t)w;
        }
    }
    if (n == 0) {
        snprintf(out, cap, "%s", in ? in : "");
    }
    return (int)n;
}

int m31_media_parse_number(const char *text)
{
    if (!text) return 0;
    char repaired[256];
    m31_media_repair_number_words(text, repaired, sizeof(repaired));
    char norm[256];
    m31_media_normalize(repaired, norm, sizeof(norm));
    int total = 0, current = 0, saw = 0;
    for (char *save = NULL, *tok = strtok_r(norm, " ", &save); tok; tok = strtok_r(NULL, " ", &save)) {
        if (strcmp(tok, "and") == 0) continue;
        if (strcmp(tok, "hundred") == 0) {
            if (current == 0) current = 1;
            current *= 100; saw = 1; continue;
        }
        if (strcmp(tok, "thousand") == 0) {
            if (current == 0) current = 1;
            total += current * 1000; current = 0; saw = 1; continue;
        }
        int v = word_value(tok);
        if (v >= 0) { current += v; saw = 1; continue; }
        bool digits = true;
        for (const char *p = tok; *p; ++p) if (!isdigit((unsigned char)*p)) digits = false;
        if (digits) { total += atoi(tok); saw = 1; }
    }
    int n = total + current;
    return saw ? n : 0;
}

int m31_media_parse_complete_number(const char *text, bool *repaired)
{
    char norm[128];
    if (repaired) *repaired = false;
    if (!text || strlen(text) >= sizeof(norm)) return 0;
    m31_media_normalize(text, norm, sizeof(norm));
    if (isdigit((unsigned char)norm[0])) {
        char *end = NULL;
        const long value = strtol(norm, &end, 10);
        if (value < 1 || value > 9999) return 0;
        if (!*end) return (int)value;
        if (*end == ' ') ++end;
        const long tail = value % 100, digit = value % 10;
        const char *suffix = tail >= 11 && tail <= 13 ? "th" :
                             digit == 1 ? "st" : digit == 2 ? "nd" : digit == 3 ? "rd" : "th";
        return !strcmp(end, suffix) ? (int)value : 0;
    }

    /* Keep repaired numbers out of generic fuzzy title matching. */
    size_t damaged_tens = 0;
    if (!strcmp(norm, "nightety") || !strcmp(norm, "nighty")) {
        if (repaired) *repaired = true;
        return 90;
    }
    if (!strcmp(norm, "thive")) {
        if (repaired) *repaired = true;
        return 5;
    }
    if (!strncmp(norm, "nightety ", 9)) damaged_tens = 9;
    else if (!strncmp(norm, "nighty ", 7)) damaged_tens = 7;
    if (damaged_tens) {
        memmove(norm + 7, norm + damaged_tens, strlen(norm + damaged_tens) + 1);
        memcpy(norm, "ninety ", 7);
        if (repaired) *repaired = true;
    }
    char *words[8];
    size_t count = 0;
    char *save = NULL;
    for (char *token = strtok_r(norm, " ", &save); token; token = strtok_r(NULL, " ", &save)) {
        if (count == sizeof(words) / sizeof(words[0])) return 0;
        words[count++] = token;
    }
    size_t i = 0;
    int value = 0;
    if (count == 2 && !strcmp(words[0], "one") && !strcmp(words[1], "thousandth")) return 1000;
    if (count >= 2 && !strcmp(words[0], "one") && !strcmp(words[1], "thousand")) {
        value = 1000;
        i = 2;
        if (i < count && !strcmp(words[i], "and")) ++i;
    }
    if (i + 1 < count && (!strcmp(words[i + 1], "hundred") ||
                         (i + 2 == count && !strcmp(words[i + 1], "hundredth")))) {
        const int hundreds = word_value(words[i]);
        if (hundreds < 1 || hundreds > 9) return 0;
        value += hundreds * 100;
        i += 2;
        if (i < count && !strcmp(words[i], "and")) ++i;
    }
    if (i < count) {
        const int tens = (i + 1 == count) ? final_number_word(words[i]) : word_value(words[i]);
        ++i;
        if (tens < 1) return 0;
        value += tens;
        if (i < count) {
            const int ones = final_number_word(words[i++]);
            if (tens < 20 || ones < 1 || ones > 9) return 0;
            value += ones;
        }
    } else if (count && !strcmp(words[count - 1], "and")) {
        return 0;
    }
    return i == count ? value : 0;
}

bool m31_media_text_has_number(const char *text)
{
    return m31_media_parse_number(text) > 0;
}
