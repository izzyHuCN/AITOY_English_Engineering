#include "m31_guess.h"
#include <stdio.h>
#include <string.h>

typedef enum { G_NONE = 0, G_SOFT, G_SIZE, G_FINAL } gstage_t;
static gstage_t stage;
static uint64_t last_ms;

void m31_guess_clear(void) { stage = G_NONE; }

bool m31_guess_handle(const char *text, uint64_t now_ms, char *out, size_t cap)
{
    if (!text || !out || cap == 0) return false;
    if (stage != G_NONE && now_ms - last_ms > 120000) m31_guess_clear();
    if (stage == G_NONE) {
        if (!strstr(text, "can you guess") && !strstr(text, "guess what")) return false;
        stage = G_SOFT;
        last_ms = now_ms;
        snprintf(out, cap, "I love guessing. Is it soft or hard?");
        return true;
    }
    if (!strcmp(text, "stop") || !strcmp(text, "no") || !strcmp(text, "not now") ||
        !strcmp(text, "bye") || !strcmp(text, "goodbye") || !strcmp(text, "bye bye") ||
        !strcmp(text, "cancel")) {
        m31_guess_clear();
        snprintf(out, cap, "Okay. We can stop. You can tell me another one later.");
        return true;
    }
    if (stage == G_SOFT) {
        stage = G_SIZE;
        last_ms = now_ms;
        snprintf(out, cap, "Is it big or small?");
        return true;
    }
    if (stage == G_SIZE) {
        stage = G_FINAL;
        last_ms = now_ms;
        snprintf(out, cap, "I guess it is a toy. Am I close?");
        return true;
    }
    if (stage == G_FINAL) {
        m31_guess_clear();
        snprintf(out, cap, "That was fun. You can tell me another one.");
        return true;
    }
    m31_guess_clear();
    return false;
}
