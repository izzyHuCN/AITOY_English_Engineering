#ifndef M31_PRON_H
#define M31_PRON_H

#include <stdbool.h>
#include <stdint.h>

/* Project-layer names use the same 62-symbol vocabulary as nano_lex_g2p.
 * Calls share its workspace and must use the caller's pronunciation mutex. */
bool m31_pron_has_names(const char *text);
int m31_pron_name_count(const char *text, bool claus);
int m31_pron_ids_name_count(const int32_t *ids, int count, bool claus);
int m31_pron_text_to_ids(const char *text, int32_t *out, int capacity);

#endif
