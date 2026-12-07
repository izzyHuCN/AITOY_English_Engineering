#ifndef M31_ROUTER_H
#define M31_ROUTER_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "m31_media.h"
#include "m31_light.h"

#define M31_REMINDER_TEXT "Are you still there? You can talk to me."

#ifdef M31_MEDIA_CANDIDATE
#define M31_RETRY_TEXT "Sorry, I missed that. Could you say it again?"
#define M31_MUSIC_CONFIRM_TEXT "Would you like some music?"
#define M31_STORY_CONFIRM_TEXT "Would you like a story?"
#define M31_MEDIA_CHOICE_TEXT "Music or a story?"
#define M31_CONFIRM_DECLINED_TEXT "Okay."
#define M31_AUTHOR_CHOICE_TEXT "Which one? Say a number, or random."
#define M31_TWELVE_DAYS_CONFIRM_TEXT "Are you asking about the twelve days of Christmas?"
#else
#define M31_RETRY_TEXT "I did not catch that. Please say it again."
#endif

typedef enum {
    M31_ACT_NONE = 0,
    M31_ACT_SPEAK,
    M31_ACT_PLAY,
    M31_ACT_STOP,
    M31_ACT_LISTEN,
    M31_ACT_CONFIRM,
    M31_ACT_LIGHT,
} m31_act_t;

typedef struct {
    m31_act_t action;
    char speak[1024];
    bool has_media;
    m31_media_entry_t media;
    m31_light_cmd_t light;
    const char *decision;
} m31_route_t;

typedef enum {
    M31_PLAY_CONTROL_NONE,
    M31_PLAY_CONTROL_PAUSE,
    M31_PLAY_CONTROL_RESUME,
    M31_PLAY_CONTROL_CLOSE,
    M31_PLAY_CONTROL_LIGHT,
} m31_play_control_t;

m31_play_control_t m31_router_play_control(const char *text, m31_light_cmd_t *light);
void m31_router_init(void);
bool m31_router_handle(const char *text, uint64_t now_ms, m31_route_t *out);
bool m31_router_confirm_yes(uint64_t now_ms, m31_route_t *out);
bool m31_router_confirm_no(uint64_t now_ms, m31_route_t *out);
bool m31_router_pending(void);
bool m31_router_pending_music(void);
bool m31_router_offer_acoustic_media(uint8_t kind, const char *text, uint64_t now_ms, m31_route_t *out);
bool m31_router_ask_media_choice(const char *text, uint64_t now_ms, m31_route_t *out);
/* B3 acoustic rescues: every one of these only opens a confirmation. */
bool m31_router_offer_acoustic_media_rescued(uint8_t kind, uint64_t now_ms, m31_route_t *out);
bool m31_router_offer_acoustic_title(uint8_t kind, uint16_t number, uint64_t now_ms, m31_route_t *out);
bool m31_router_offer_acoustic_author(const char *author, uint64_t now_ms, m31_route_t *out);
void m31_router_cancel_pending(void);
void m31_router_note_played(const m31_media_entry_t *entry);
bool m31_router_repeat_last(m31_route_t *out);

#endif
