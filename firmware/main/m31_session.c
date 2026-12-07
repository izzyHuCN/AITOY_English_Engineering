#include "m31_session.h"
#include <stdio.h>
#include <string.h>

#define SESSION_TTL_MS 120000
#define TOPIC_MAX 24
#define ENTITY_MAX 96

static char topic[TOPIC_MAX];
static char entity[ENTITY_MAX];
static char label[48];
static int turns;
static uint64_t last_ms;
static bool active;

void m31_session_clear(void)
{
    active = false;
    turns = 0;
    topic[0] = 0;
    entity[0] = 0;
    label[0] = 0;
}

static void set_label(const char *decision)
{
    const char *id = !strncmp(decision, "qa.", 3) ? decision + 3 : "";
    if (!strcmp(id, "space.moon")) snprintf(label, sizeof(label), "%s", "the Moon");
    else if (!strcmp(id, "space.sun")) snprintf(label, sizeof(label), "%s", "the Sun");
    else if (!strcmp(id, "space.mars")) snprintf(label, sizeof(label), "%s", "Mars");
    else if (!strcmp(id, "space.earth")) snprintf(label, sizeof(label), "%s", "Earth");
    else if (strstr(id, "firefly")) snprintf(label, sizeof(label), "%s", "fireflies");
    else if (strstr(id, "clothing")) snprintf(label, sizeof(label), "%s", "what to wear");
    else if (strstr(id, "breath")) snprintf(label, sizeof(label), "%s", "your breath");
    else if (!strncmp(decision, "holiday.", 8)) snprintf(label, sizeof(label), "%s", "the holiday");
    else if (!strncmp(decision, "companion.emotion", 17)) snprintf(label, sizeof(label), "%s", "how you feel");
    else if (!strncmp(decision, "companion.share", 15)) snprintf(label, sizeof(label), "%s", "what you told me");
    else if (!strncmp(decision, "companion.wish", 14)) snprintf(label, sizeof(label), "%s", "your wish");
    else if (!strncmp(decision, "game.", 5)) snprintf(label, sizeof(label), "%s", "our game");
    else if (!strncmp(decision, "media.", 6)) snprintf(label, sizeof(label), "%s", "a story or song");
    else if (!strncmp(decision, "knowledge.", 10)) snprintf(label, sizeof(label), "%s", "something you asked");
    else snprintf(label, sizeof(label), "%s", "that");
}

void m31_session_note(const char *decision, uint64_t now_ms)
{
    if (!decision || !decision[0]) return;
    if (!strncmp(decision, "fallback.", 9) || !strncmp(decision, "boundary.", 9) ||
        !strncmp(decision, "social.", 7) || !strncmp(decision, "control.", 8) ||
        !strncmp(decision, "session.", 8)) return;
    if (active && now_ms - last_ms > SESSION_TTL_MS) m31_session_clear();
    const char *dot = strchr(decision, '.');
    size_t n = dot ? (size_t)(dot - decision) : strlen(decision);
    if (n >= TOPIC_MAX) n = TOPIC_MAX - 1;
    char next[TOPIC_MAX];
    memcpy(next, decision, n);
    next[n] = 0;
    if (active && !strcmp(next, topic)) {
        ++turns;
    } else {
        snprintf(topic, sizeof(topic), "%s", next);
        turns = 1;
    }
    snprintf(entity, sizeof(entity), "%s", decision);
    set_label(decision);
    last_ms = now_ms;
    active = true;
}

bool m31_session_active(uint64_t now_ms)
{
    if (active && now_ms - last_ms > SESSION_TTL_MS) m31_session_clear();
    return active;
}

int m31_session_turns(void) { return turns; }
const char *m31_session_topic(void) { return topic; }
const char *m31_session_entity(void) { return entity; }
const char *m31_session_label(void) { return label; }
