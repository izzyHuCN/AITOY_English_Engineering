#ifndef M31_MEDIA_H
#define M31_MEDIA_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define M31_MEDIA_MAGIC "M31IDX01"
#define M31_KIND_STORY 0
#define M31_KIND_MUSIC 1

typedef struct {
    uint16_t number;
    uint8_t kind;
    uint8_t flags;
    const char *call_name;
    const char *title;
    const char *author;
    const char *path;
    const char *aliases;
    uint32_t duration_ms;
} m31_media_entry_t;

bool m31_media_init(const void *blob, size_t size);
size_t m31_media_count(void);
bool m31_media_get(size_t index, m31_media_entry_t *out);
bool m31_media_find(uint8_t kind, uint16_t number, m31_media_entry_t *out);
bool m31_media_next(uint8_t kind, uint16_t current, m31_media_entry_t *out);
bool m31_media_find_name(uint8_t kind, const char *query, m31_media_entry_t *out, float *score_out);
size_t m31_media_rank_names(uint8_t kind, const char *query, m31_media_entry_t out[2], float scores[2]);
bool m31_media_find_exact_name(uint8_t kind, const char *query, const char *author, m31_media_entry_t *out);
bool m31_media_matches_author(const m31_media_entry_t *entry, const char *author);
size_t m31_media_author_pick(uint8_t kind, const char *author, size_t index, m31_media_entry_t *out);

void m31_media_normalize(const char *in, char *out, size_t cap);
int m31_media_parse_number(const char *text);
int m31_media_parse_complete_number(const char *text, bool *repaired);
int m31_media_repair_number_words(const char *in, char *out, size_t cap);
bool m31_media_text_has_number(const char *text);

#endif
