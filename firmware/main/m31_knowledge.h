#ifndef M31_KNOWLEDGE_H
#define M31_KNOWLEDGE_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

void m31_knowledge_clear(void);
bool m31_knowledge_reply(const char *text, uint64_t now_ms, char *answer, size_t cap);

#endif
