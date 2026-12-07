#ifndef M31_QA_H
#define M31_QA_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

bool m31_qa_init(void);
bool m31_qa_reply(const char *text, uint64_t now_ms, char *out, size_t cap);
bool m31_qa_more(uint64_t now_ms, char *out, size_t cap);
void m31_qa_clear(void);
const char *m31_qa_decision(void);

#endif
