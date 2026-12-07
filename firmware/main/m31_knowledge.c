#include "m31_knowledge.h"
#include <stdio.h>
#include <string.h>

typedef struct {
    const char *topic;
    const char *answer;
    const char *more;
} fact_t;

static const fact_t facts[] = {
    {"rainbow","Rainbows form when sunlight bends and reflects inside drops of water.",
     "Look for a rainbow with the sun behind you and rain in front of you."},
    {"bees","Bees carry pollen from flower to flower. This helps many plants make seeds.",
     "Some bees also collect nectar, which honey bees can turn into honey."},
    {"moon","The Moon shines because its surface reflects sunlight.",
     "As the Moon goes around Earth, we see different amounts of its sunlit side."},
    {"sun","The Sun is a star. It gives Earth light and warmth.",
     "The Sun looks larger than other stars because it is much closer to Earth."},
    {"volcano","A volcano is a place where hot rock, gas, or ash can come out of Earth.",
     "Hot melted rock below the ground is called magma. When it comes out, we call it lava."},
    {"ocean","Oceans are large bodies of salty water. They cover most of Earth's surface.",
     "Wind makes many ocean waves. The Moon and the Sun help cause the ocean tides."},
    {"bones","Bones support your body and protect parts of you, like your brain and heart.",
     "Muscles pull on bones to make many of your movements possible."},
    {"seasons","Seasons change because Earth is tilted as it travels around the Sun.",
     "When your half of Earth tilts toward the Sun, the days are longer and the sunlight is more direct."},
    {"thunder","Thunder is the sound made when lightning heats the air very quickly.",
     "We usually see lightning before we hear thunder because light travels faster than sound."},
    {"clouds","Clouds are made of tiny drops of water or tiny pieces of ice.",
     "When moist air cools, some of its water vapor can turn into those tiny drops."},
    {"dinosaurs","Many kinds of dinosaurs lived long before people appeared.",
     "Today's birds are descendants of one group of dinosaurs."},
    {"stars","Stars are huge balls of very hot gas that give off light.",
     "Our Sun is a star. The other stars look small because they are so far away."},
    {"owl","Many owls hunt at night. They use their sharp hearing and good night vision to find food.",
     "Some owls can fly very quietly, which helps them get close to their prey."},
};

static const fact_t *active;
static uint64_t last_ms;

void m31_knowledge_clear(void)
{
    active = NULL;
}

static bool has_topic(const char *text, const char *topic)
{
    const size_t n = strlen(topic);
    for (const char *p = strstr(text, topic); p; p = strstr(p + n, topic)) {
        if ((p == text || p[-1] == ' ') && (!p[n] || p[n] == ' ' ||
            (p[n] == 's' && (!p[n + 1] || p[n + 1] == ' ')))) return true;
    }
    return false;
}

bool m31_knowledge_reply(const char *text, uint64_t now_ms, char *answer, size_t cap)
{
    if (now_ms - last_ms > 45000) active = NULL;
    if (!strcmp(text, "tell me more") || !strcmp(text, "more please") ||
        !strcmp(text, "another fact") || !strcmp(text, "and why")) {
        if (!active) return false;
        snprintf(answer, cap, "%s", active->more);
        active = NULL;
        return true;
    }
    static const char *const starts[] = {"what ", "why ", "how ", "tell me about ", "explain "};
    bool asking = false;
    for (size_t i = 0; i < sizeof(starts) / sizeof(starts[0]); ++i) {
        if (!strncmp(text, starts[i], strlen(starts[i]))) { asking = true; break; }
    }
    if (!asking || has_topic(text, "christmas") || has_topic(text, "halloween")) return false;
    const fact_t *match = NULL;
    for (size_t i = 0; i < sizeof(facts) / sizeof(facts[0]); ++i) {
        if (!has_topic(text, facts[i].topic)) continue;
        if (match) return false;
        match = &facts[i];
    }
    if (!match) return false;
    active = match;
    last_ms = now_ms;
    snprintf(answer, cap, "%s", match->answer);
    return true;
}
