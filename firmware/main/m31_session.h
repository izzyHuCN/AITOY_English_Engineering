#ifndef M31_SESSION_H
#define M31_SESSION_H
#include <stdbool.h>
#include <stdint.h>

void m31_session_note(const char *decision, uint64_t now_ms);
void m31_session_clear(void);
bool m31_session_active(uint64_t now_ms);
int m31_session_turns(void);
const char *m31_session_topic(void);
const char *m31_session_entity(void);
const char *m31_session_label(void);

#endif
