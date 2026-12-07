#ifndef M31_KWS_B3_H
#define M31_KWS_B3_H
#include <stdbool.h>
#include <stdint.h>

/* B3: constrained CTC re-scoring of fixed commands, 150 music titles and 49
 * music authors on the same int8 logits used by the free CTC decoder. Tables
 * are precomputed offline (tools/gen_b3_tables.py) so the board only runs the
 * Viterbi pass. Nothing here plays media directly: a match is an offer that the
 * existing confirmation flow still has to accept. */

typedef enum {
    B3_CMD_NONE = 0,
    B3_CMD_HELLO,
    B3_CMD_CAPS,
    B3_CMD_STORY,
    B3_CMD_MUSIC,
    B3_CMD_RIDDLE,
    B3_CMD_YES,
    B3_CMD_NO,
    B3_CMD_STOP,
    B3_CMD_BYE,
    B3_CMD_LIGHTS_ON,
    B3_CMD_LIGHTS_OFF,
    B3_CMD_THANKS,
    B3_CMD_CONTINUE,
    B3_CMD_DENIAL,
    B3_CMD_COUNT
} b3_cmd_t;

typedef struct {
    bool valid;              /* passed every gate */
    b3_cmd_t best;
    const char *phrase;      /* winning spelling, for logs */
    float score, margin, denial_gap, coverage;
    int start, end, frames;
} b3_cmd_result_t;

typedef struct {
    bool valid;
    uint16_t number;
    uint8_t author;          /* index into the generated author table */
    const char *name;
    float score, margin, coverage;
    int start, end;
} b3_title_result_t;

typedef struct {
    bool valid;
    uint8_t index;
    const char *name;
    float score, margin, coverage;
    int start, end;
} b3_author_result_t;

void m31_kws_b3_init(void);
void m31_kws_b3_reset(void);
b3_cmd_result_t m31_kws_b3_commands(const int8_t *logits, int frames, int stride,
                                    int out_exp, int input_peak);
b3_title_result_t m31_kws_b3_music_title(void);
b3_author_result_t m31_kws_b3_author(void);

#endif
