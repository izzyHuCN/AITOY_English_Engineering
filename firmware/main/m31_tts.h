#ifndef M31_TTS_H
#define M31_TTS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef int (*m31_pcm_cb)(const int16_t *pcm, size_t count, void *user);
typedef bool (*m31_tts_cancel_cb)(void *user);
typedef bool (*m31_tts_chunk_cb)(const int32_t *ids, int count, int pause_ms, void *user);

void m31_tts_set_cancel_cb(m31_tts_cancel_cb cb, void *user);
bool m31_tts_init(const void *extra_table, size_t extra_size);
bool m31_tts_speak_text(const char *text, m31_pcm_cb cb, void *user);
bool m31_tts_speak_ids(const int32_t *ids, int count, int pause_ms, m31_pcm_cb cb, void *user);
/* A prepared segment owns its mel buffer. Only the producer calls prepare,
 * and only the decoder task calls speak_prepared. */
typedef struct {
    float *mel;
    int frames;
    int ids;
    int64_t duration_us;
    int64_t mel_us;
} m31_tts_prepared_t;

bool m31_tts_prepare_ids(const int32_t *ids, int count, m31_tts_prepared_t *prepared);
bool m31_tts_speak_prepared(const m31_tts_prepared_t *prepared, int pause_ms,
                            m31_pcm_cb cb, void *user);
bool m31_tts_stream_prepared(const m31_tts_prepared_t *prepared, int pause_ms,
                             m31_pcm_cb cb, void *user);
bool m31_tts_visit_chunks(const char *text, m31_tts_chunk_cb cb, void *user);
/* True when the last visit_chunks() failed because the text has no compiled
 * pronunciation entry. Used to substitute a spoken fallback instead of silence. */
bool m31_tts_text_missing(void);
bool m31_tts_enable_runtime_pronunciation(void);
void m31_tts_release_prepared(m31_tts_prepared_t *prepared);
void m31_tts_log_stats(void);

#endif
