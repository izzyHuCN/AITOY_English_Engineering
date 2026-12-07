#ifndef M31_LIGHT_H
#define M31_LIGHT_H

#include <stdbool.h>
#include <stdint.h>

/* 8-pixel WS2812 ring on GPIO47 (U15 DATA, 330R).  This module owns the RMT
 * peripheral and one low-priority animation task; callers only enqueue state
 * changes.  The first board revision is hard-capped at 10% duty. */

#define M31_LIGHT_LED_COUNT 8
#define M31_LIGHT_GPIO 47
#define M31_LIGHT_MAX_PERCENT 10
#define M31_LIGHT_DEFAULT_PERCENT 8

typedef enum {
    M31_LIGHT_NONE = 0,
    M31_LIGHT_RED,
    M31_LIGHT_GREEN,
    M31_LIGHT_BLUE,
    M31_LIGHT_YELLOW,
    M31_LIGHT_PURPLE,
    M31_LIGHT_WHITE,
    M31_LIGHT_WARM_WHITE,
    M31_LIGHT_ORANGE,
    M31_LIGHT_PINK,
    M31_LIGHT_CYAN,
    M31_LIGHT_AMBER,
} m31_light_color_t;

typedef enum {
    M31_EFFECT_SOLID = 0,
    M31_EFFECT_BREATHING,
    M31_EFFECT_RAINBOW,
    M31_EFFECT_CHASE,
    M31_EFFECT_CHASE_REVERSE,
    M31_EFFECT_ALTERNATE,
    M31_EFFECT_SPLIT,
} m31_light_effect_t;

typedef enum {
    M31_LIGHT_CMD_NONE = 0,
    M31_LIGHT_CMD_OFF,
    M31_LIGHT_CMD_ON,
    M31_LIGHT_CMD_AUTO,
    M31_LIGHT_CMD_COLOR,
    M31_LIGHT_CMD_EFFECT,
    M31_LIGHT_CMD_BRIGHTER,
    M31_LIGHT_CMD_DIMMER,
    M31_LIGHT_CMD_FASTER,
    M31_LIGHT_CMD_SLOWER,
    M31_LIGHT_CMD_CYCLE,
    M31_LIGHT_CMD_TOGGLE,
} m31_light_cmd_kind_t;

typedef struct {
    m31_light_cmd_kind_t kind;
    m31_light_color_t color1;
    m31_light_color_t color2;
    m31_light_effect_t effect;
} m31_light_cmd_t;

typedef enum {
    M31_MEDIA_NONE = 0,
    M31_MEDIA_STORY,
    M31_MEDIA_MUSIC,
} m31_light_media_t;

/* Dialogue ring states: ice blue, four phases (idle / listen / think / speak). */
typedef enum {
    M31_DIALOGUE_OFF = 0,
    M31_DIALOGUE_IDLE,
    M31_DIALOGUE_LISTEN,
    M31_DIALOGUE_THINK,
    M31_DIALOGUE_SPEAK,
} m31_light_dialogue_t;

typedef enum {
    M31_MEDIA_START = 0,
    M31_MEDIA_PAUSE,
    M31_MEDIA_RESUME,
    M31_MEDIA_STOP,
    M31_MEDIA_ERROR,
} m31_light_event_t;

typedef enum {
    M31_LIGHT_BENCH_NORMAL = 0,
    M31_LIGHT_BENCH_FREEZE = 1,  /* keep last pixels, stop render/transmit */
    M31_LIGHT_BENCH_STOP = 2,    /* stop render/transmit and disable RMT */
} m31_light_bench_mode_t;

bool m31_light_init(void);
bool m31_light_apply(const m31_light_cmd_t *cmd);
/* Bench-only: compare normal animation against a frozen or disabled ring.
 * The caller is responsible for restoring M31_LIGHT_BENCH_NORMAL. */
bool m31_light_bench_set(int mode);
/* Bench-only: hold KEY1 at reset to test LED0 at 1% through all colors. */
bool m31_light_diagnostic_cycle(void);
void m31_light_media(m31_light_media_t media, m31_light_event_t event);
/* Drives the ice-blue dialogue ring; M31_DIALOGUE_OFF returns to the plain
 * idle state.  Story/music playback and explicit colour commands still win. */
void m31_light_dialogue(m31_light_dialogue_t phase);
/* Three short red flashes used by the idle reminder; overrides other states
 * for ~1.5 s without changing them. */
void m31_light_reminder(void);

#endif
