#include "m31_pron.h"
#include "nano_lex_g2p.h"
#include "nano_lex_tables.h"
#include <ctype.h>
#include <stddef.h>
#include <string.h>

/* These are vocabulary ids, not letter names. The pinned lexicon maps
 * primary stress / s / ae / n / t / schwa to 54 / 30 / 36 / 28 / 31 / 42.
 * The Heart-Nano front end consumes this same 62-symbol vocabulary. */
static const int32_t santa[] = {54, 30, 36, 28, 31, 42};
static const int32_t claus[] = {25, 26, 54, 41, 35};

typedef struct {
    const char *end;
    bool claus;
    bool possessive;
} name_t;

static bool letter(unsigned char c)
{
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
           (c >= '0' && c <= '9') || c == '_' || c >= 128;
}

static size_t apostrophe(const char *p)
{
    if (*p == '\'') return 1;
    if ((unsigned char)p[0] == 0xe2 && (unsigned char)p[1] == 0x80 &&
        ((unsigned char)p[2] == 0x99 || (unsigned char)p[2] == 0x98)) return 3;
    return 0;
}

static bool unicode_punctuation(const char *p)
{
    if ((unsigned char)p[0] != 0xe2 || (unsigned char)p[1] != 0x80) return false;
    const unsigned char last = (unsigned char)p[2];
    return last == 0x93 || last == 0x94 || last == 0x98 || last == 0x99 ||
           last == 0x9c || last == 0x9d;
}

static bool name_at(const char *start, const char *p, name_t *name)
{
    if (p != start && letter((unsigned char)p[-1]) &&
        !(p - start >= 3 && unicode_punctuation(p - 3))) return false;
    /* Apostrophes after names are handled below before the Unicode boundary
     * check, so both straight and typographic possessives are supported. */
    const char *word = NULL;
    if ((p[0] == 's' || p[0] == 'S') &&
        strlen(p) >= 5) word = "santa";
    if ((p[0] == 'c' || p[0] == 'C') &&
        strlen(p) >= 5) word = "claus";
    if (!word) return false;
    for (size_t i = 0; i < 5; ++i) {
        if (tolower((unsigned char)p[i]) != word[i]) return false;
    }
    const char *end = p + 5;
    const size_t quote = apostrophe(end);
    bool possessive = false;
    if (quote) {
        end += quote;
        if (*end == 's' || *end == 'S') ++end;
        if (letter((unsigned char)*end) && !unicode_punctuation(end)) return false;
        possessive = true;
    } else if (letter((unsigned char)*end) && !unicode_punctuation(end)) {
        return false;
    }
    name->end = end;
    name->claus = word[0] == 'c';
    name->possessive = possessive;
    return true;
}

int m31_pron_name_count(const char *text, bool want_claus)
{
    if (!text) return 0;
    int count = 0;
    for (const char *p = text; *p; ++p) {
        name_t name;
        if (name_at(text, p, &name)) {
            if (name.claus == want_claus) ++count;
            p = name.end - 1;
        }
    }
    return count;
}

bool m31_pron_has_names(const char *text)
{
    return m31_pron_name_count(text, false) || m31_pron_name_count(text, true);
}

int m31_pron_ids_name_count(const int32_t *ids, int count, bool want_claus)
{
    const int32_t *pattern = want_claus ? claus : santa;
    const int length = want_claus ? 5 : 6;
    int found = 0;
    for (int i = 0; i + length <= count; ++i) {
        if (!memcmp(ids + i, pattern, (size_t)length * sizeof(*ids))) {
            ++found;
            i += length - 1;
        }
    }
    return found;
}

static int append(int32_t *out, int *count, int capacity, int32_t id)
{
    if (id == 3 && (*count == 1 || out[*count - 1] == 3)) return 0;
    if (*count >= capacity - 1) return NANO_LEX_E_CAP;
    out[(*count)++] = id;
    return 0;
}

static int fragment(const char *start, const char *end, int32_t *out,
                    int *count, int capacity)
{
    if (start == end) return 0;
    bool whitespace_only = true;
    for (const char *p = start; p < end; ++p) {
        if (!isspace((unsigned char)*p)) { whitespace_only = false; break; }
    }
    if (whitespace_only) return append(out, count, capacity, 3);
    char text[160];
    const size_t bytes = (size_t)(end - start);
    if (bytes >= sizeof(text)) return NANO_LEX_E_TEXT_LONG;
    memcpy(text, start, bytes);
    text[bytes] = 0;
    int32_t ids[256];
    const int size = nano_lex_g2p_text_to_ids(text, ids, 256);
    nano_lex_g2p_stats_t stats;
    nano_lex_g2p_get_stats(&stats);
    if (size < 0) return size == NANO_LEX_E_EMPTY_TEXT ? 0 : size;
    if (stats.oov_words || stats.dropped) return NANO_LEX_E_NO_SYMBOLS;
    if (isspace((unsigned char)*start) && append(out, count, capacity, 3)) return NANO_LEX_E_CAP;
    for (int i = 1; i < size - 1; ++i) {
        if (ids[i] == 1 || ids[i] == 2) return NANO_LEX_E_TOKENS;
        if (append(out, count, capacity, ids[i])) return NANO_LEX_E_CAP;
    }
    if (isspace((unsigned char)end[-1]) && append(out, count, capacity, 3)) return NANO_LEX_E_CAP;
    return 0;
}

int m31_pron_text_to_ids(const char *text, int32_t *out, int capacity)
{
    if (!text || !out) return NANO_LEX_E_NULL_ARG;
    if (capacity < 2 || capacity > 256) return NANO_LEX_E_BAD_CAP;
    if (!m31_pron_has_names(text)) {
        const int size = nano_lex_g2p_text_to_ids(text, out, capacity);
        nano_lex_g2p_stats_t stats;
        nano_lex_g2p_get_stats(&stats);
        return size > 0 && (stats.oov_words || stats.dropped) ? NANO_LEX_E_NO_SYMBOLS : size;
    }
    /* Check the generated table's ids before using the project-layer names. */
    if (NANO_LEX_PH_ID[NLG_PH_02C8] != 54 || NANO_LEX_PH_ID[NLG_PH_0254] != 41 ||
        NANO_LEX_PH_ID[NLG_PH_026A] != 46 || NANO_LEX_PH_ID[NLG_PH_00E6] != 36 ||
        NANO_LEX_PH_ID[NLG_PH_0073] != 30 || NANO_LEX_PH_ID[NLG_PH_006E] != 28 ||
        NANO_LEX_PH_ID[NLG_PH_0074] != 31 || NANO_LEX_PH_ID[NLG_PH_0259] != 42 ||
        NANO_LEX_PH_ID[NLG_PH_006B] != 25 || NANO_LEX_PH_ID[NLG_PH_006C] != 26 ||
        NANO_LEX_PH_ID[NLG_PH_007A] != 35)
        return NANO_LEX_E_TABLE;
    int count = 1;
    out[0] = 1;
    const char *cursor = text;
    for (const char *p = text; *p; ++p) {
        name_t name;
        if (!name_at(text, p, &name)) continue;
        const int rc = fragment(cursor, p, out, &count, capacity);
        if (rc < 0) return rc;
        const int32_t *ids = name.claus ? claus : santa;
        const int size = name.claus ? 5 : 6;
        for (int i = 0; i < size; ++i) {
            if (append(out, &count, capacity, ids[i])) return NANO_LEX_E_CAP;
        }
        if (name.possessive) {
            if (name.claus && append(out, &count, capacity, 46)) return NANO_LEX_E_CAP;
            if (append(out, &count, capacity, 35)) return NANO_LEX_E_CAP;
        }
        cursor = name.end;
        p = name.end - 1;
    }
    const int rc = fragment(cursor, text + strlen(text), out, &count, capacity);
    if (rc < 0) return rc;
    while (count > 1 && out[count - 1] == 3) --count;
    out[count++] = 2;
    return count;
}
