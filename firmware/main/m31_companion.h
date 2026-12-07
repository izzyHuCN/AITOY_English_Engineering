#ifndef M31_COMPANION_H
#define M31_COMPANION_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

void m31_companion_clear(void);
bool m31_companion_reply(const char *text, uint64_t now, char *out, size_t cap);

#endif
