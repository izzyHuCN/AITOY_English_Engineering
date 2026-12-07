#ifndef M31_CONTENT_H
#define M31_CONTENT_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
/* Inputs use m31_media_normalize's lowercase, space-separated representation. */
void m31_content_clear(void);
bool m31_content_science_reply(const char *text, uint64_t now_ms, char *answer, size_t cap);
bool m31_content_social_reply(const char *text, uint64_t now_ms, char *answer, size_t cap);
bool m31_content_reply(const char *text, uint64_t now_ms, char *answer, size_t cap);
const char *m31_content_decision(void);
#endif
