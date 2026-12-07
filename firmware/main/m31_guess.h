#ifndef M31_GUESS_H
#define M31_GUESS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

bool m31_guess_handle(const char *text, uint64_t now_ms, char *out, size_t cap);
void m31_guess_clear(void);

#endif
