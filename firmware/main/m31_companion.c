#include "m31_companion.h"
#include <stdio.h>
#include <string.h>

typedef enum { WAIT_NONE, WAIT_CHOICE, WAIT_DETAIL, WAIT_CLOSE } stage_t;
static stage_t stage;
static uint64_t last_ms;

void m31_companion_clear(void) { stage = WAIT_NONE; }

static bool token(const char *s, const char *word)
{
    const size_t n = strlen(word);
    for (const char *p = strstr(s, word); p; p = strstr(p + n, word)) {
        if ((p == s || p[-1] == ' ') && (p[n] == 0 || p[n] == ' ')) return true;
    }
    return false;
}

static bool head(const char *s, const char *prefix)
{
    return !strncmp(s, prefix, strlen(prefix));
}

static bool respond(stage_t next, uint64_t now, const char *reply, char *out, size_t cap)
{
    stage = next;
    last_ms = now;
    snprintf(out, cap, "%s", reply);
    return true;
}

bool m31_companion_reply(const char *text, uint64_t now, char *out, size_t cap)
{
    if (now - last_ms > 120000) m31_companion_clear();
    if (!strcmp(text, "i don t want a story i just want to talk") ||
        (head(text, "i don t want a story ") && token(text, "want to talk"))) {
        return respond(WAIT_DETAIL, now, "Okay. We can talk. What is on your mind?", out, cap);
    }
    const bool self_feeling = head(text, "i feel ") || head(text, "i am ") || head(text, "i m ") ||
                              head(text, "i get ") || head(text, "i have been feeling ") ||
                              head(text, "i felt ") || head(text, "i was ") || head(text, "i heard ") ||
                              head(text, "is it okay to be ") || strstr(text, "makes me ");
    if (self_feeling && !token(text, "not") && !token(text, "never")) {
        const char *ack = NULL;
        if (token(text, "scared") || token(text, "afraid") || token(text, "worried") ||
            token(text, "nervous") || token(text, "wobbly") || token(text, "uneasy") ||
            token(text, "unsafe") || token(text, "bang")) {
            ack = "That sounds scary. You can stay near a grown-up you trust.";
        } else if (token(text, "sad") || token(text, "blue") || token(text, "lonely") ||
                   token(text, "unhappy") || token(text, "down") || token(text, "hurt") ||
                   strstr(text, "left out") || token(text, "leftout")) {
            ack = "That sounds hard. Thank you for telling me.";
        } else if (token(text, "angry") || token(text, "mad") || token(text, "upset") ||
                   token(text, "frustrated") || token(text, "grumpy") || token(text, "annoyed") ||
                   token(text, "cross")) {
            ack = "It makes sense to need a moment when you feel upset.";
        } else if (token(text, "happy") || token(text, "excited") || token(text, "proud") ||
                   token(text, "glad") || token(text, "cheerful")) {
            return respond(WAIT_DETAIL, now, "That sounds wonderful. What was the best part?", out, cap);
        }
        if (ack) {
            stage = WAIT_CHOICE;
            last_ms = now;
            snprintf(out, cap, "%s Would you like to tell me about it, or take a slow breath?", ack);
            return true;
        }
    }
    if (stage == WAIT_NONE) return false;
    if (token(text, "no") || token(text, "not now") || token(text, "stop")) {
        return respond(WAIT_NONE, now, "Okay. We can stop here. You can talk to a grown-up you trust whenever you want.", out, cap);
    }
    if (stage == WAIT_CHOICE) {
        if (token(text, "breath") || token(text, "breathe")) {
            return respond(WAIT_CLOSE, now, "Take one slow breath with me. In, and then out. Would you like to talk now?", out, cap);
        }
        if (token(text, "talk") || token(text, "tell you") || token(text, "yes")) {
            return respond(WAIT_DETAIL, now, "I'm listening. What happened?", out, cap);
        }
        if (token(text, "don t know") || token(text, "not sure")) {
            return respond(WAIT_CHOICE, now, "Take your time. We can talk, take a breath, or stop.", out, cap);
        }
    } else if (stage == WAIT_DETAIL && (head(text, "i ") || head(text, "my ") ||
               head(text, "we ") || head(text, "they "))) {
        return respond(WAIT_CLOSE, now, "Thanks for sharing that with me. Would you like to say more?", out, cap);
    } else if (stage == WAIT_CLOSE && (token(text, "yes") || token(text, "talk") || token(text, "more"))) {
        return respond(WAIT_DETAIL, now, "I'm listening. What else would you like me to know?", out, cap);
    }
    return false;
}
