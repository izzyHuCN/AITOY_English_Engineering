#ifndef M31_HOLIDAY_H
#define M31_HOLIDAY_H
#include <stdbool.h>
#include <stddef.h>

bool m31_holiday_init(void);
bool m31_holiday_active(void);
void m31_holiday_clear(void);
bool m31_holiday_start(const char *text, char *out, size_t cap);
bool m31_holiday_handle(const char *text, char *out, size_t cap);
bool m31_holiday_qa(const char *text, char *out, size_t cap);
bool m31_holiday_start_qa_id(const char *holiday, const char *qa_id, char *out, size_t cap);
const char *m31_holiday_name(void);
const char *m31_holiday_decision(void);

#endif
