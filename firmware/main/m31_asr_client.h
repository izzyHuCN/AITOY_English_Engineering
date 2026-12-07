#ifndef M31_ASR_CLIENT_H
#define M31_ASR_CLIENT_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "m31_media_gate.h"
#ifdef M31_MEDIA_CANDIDATE
#include "m31_kws_b3.h"
#endif

typedef struct {
    int samples;
    int frames;
    int64_t elapsed_us;
    size_t psram_min;
    size_t internal_min;
} m31_asr_stats_t;

typedef struct {
    bool valid;
    const char *text;
    float llr;
    float per;        /* llr divided by the matched span, not by all frames */
    float margin;     /* best per minus second best eligible per */
    float coverage;   /* matched span length over utterance frames */
    int start;
    int end;
    int frames;
} m31_kws_result_t;

bool m31_asr_client_init(void);
/* Result of the constrained re-scoring of the last utterance's logits. */
const m31_kws_result_t *m31_asr_kws_result(void);
/* Peak of the last utterance after input normalisation (0 before the first). */
int m31_asr_input_peak(void);
m31_acoustic_class_t m31_asr_media_offer(void);
#ifdef M31_MEDIA_CANDIDATE
/* B3 constrained rescorers over the logits of the last utterance. */
b3_cmd_result_t m31_asr_b3_command(void);
b3_title_result_t m31_asr_b3_title(void);
b3_author_result_t m31_asr_b3_author(void);
#endif
bool m31_asr_client_transcribe(const int16_t *pcm16k, int samples, char *text, size_t cap, m31_asr_stats_t *stats);
void m31_asr_client_close(void);

#endif
