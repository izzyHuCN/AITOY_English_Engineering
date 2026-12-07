#include "m31_content.h"
#include <stdio.h>
#include <string.h>

typedef struct { const char *id; int topic, follow; const char *cues, *answer; } science_entry_t;
typedef struct { const char *id; int topic, follow; const char *cues, *answer, *refusal; unsigned blockers; } social_entry_t;
/* Generated verbatim from Harness R3 reviewed packs. No source facts are synthesized here. */
static const science_entry_t science_entries[] = {
    {"C01", 0, -1, "why sky blue|sky look blue|sky so blue|what makes sky blue", "Sunlight looks white, but it is made of many colors. Air scatters blue light more than red light. That scattered blue light reaches your eyes from all over the sky."},
    {"C01.F1", 0, 0, "sunset|sun set|sky red", "At sunset, sunlight travels through more air. Much of the blue light is scattered away, so more red and orange light reaches your eyes."},
    {"C01.F2", 0, 1, "space dark|space black|stars dark", "Space has almost no air to scatter sunlight. Without air, there is no blue glow between you and the stars."},
    {"C02", 1, -1, "why day night|day and night|why dark night|sun go down", "Earth spins like a top. The side facing the Sun has daylight. The side facing away is in shadow, so it has night."},
    {"C02.F1", 1, 0, "sun move|sun across sky", "Earth's spin makes the Sun seem to move across the sky. The Sun is not going around Earth each day."},
    {"C02.F2", 1, 1, "summer longer|summer more daylight|day longer", "Earth is tilted. In summer, your part of Earth is tilted toward the Sun, so it gets more daylight."},
    {"C03", 2, -1, "moon change shape|moon phases|moon phase|moon look different|why moon shape", "The Moon does not make its own light. Sunlight lights the part we see. As the Moon moves around Earth, we see different amounts of its sunlit side. Those shapes are called phases."},
    {"C03.F1", 2, 0, "dark part moon|moon gone|moon missing", "No. The Moon is still there. The dark part is the side the Sun is not lighting from where we see it."},
    {"C03.F2", 2, 1, "moon cycle|how long moon|how many days moon", "The Moon takes about 27.3 days to go around Earth once. The shape we see repeats about every 29.5 days, because Earth moves around the Sun too."},
    {"C03.F3", 2, 2, "same side moon|far side moon", "The Moon spins at about the same speed it travels around Earth. That keeps the same side facing us."},
    {"C04", 3, -1, "why bees important|why bee important|how bees help|bees help plants", "Bees visit flowers for nectar and pollen. Pollen sticks to their bodies and moves to other flowers. That helps many plants make seeds and fruit."},
    {"C04.F1", 3, 0, "all bees honey|bees honey", "No. Honeybees make honey. Most other bees do not, though some bumblebees make a little."},
    {"C04.F2", 3, 1, "bees dangerous|bees sting|bee sting", "Bees can sting if they feel threatened, but most are gentle and try to avoid trouble. Give them space and do not swat them."},
    {"C04.F3", 3, 2, "what else pollen|moves pollen|pollinate", "Butterflies, birds, bats, and even the wind can move pollen."},
    {"C05", 4, -1, "why christmas tree|christmas trees|where christmas tree|who started christmas tree", "Decorating with evergreens is very old. Germany is often credited with popularizing the decorated Christmas tree. The custom spread to other countries, and today people use many kinds of trees, real and artificial."},
    {"C05.F1", 4, 0, "real trees|always real trees", "People have used real trees for a long time. Today many kinds of trees are used, and some are not real trees."},
    {"C05.F2", 4, 1, "who start christmas tree|one person start", "The custom grew over a long time in Germany. A popular story about Martin Luther is a legend; it is not proven."},
    {"C06", 5, -1, "who santa|who santa claus|is santa real|where santa live", "Santa Claus is a story character. The stories grew from a real person named Nicholas. He was a Christian monk who lived long ago. People told many legends about him, and families tell Santa stories in their own way."},
    {"C06.F1", 5, 0, "nicholas real|was nicholas real", "Yes. Nicholas was a real person. He was a Christian monk who lived long ago. Stories about his kindness and gifts grew into the Santa Claus character."},
    {"C06.F2", 5, 1, "santa real|is santa real", "Santa is a story character based on Nicholas. Families decide how they tell Santa stories."},
    {"C06.F3", 5, 2, "where santa live|santa north pole", "The North Pole is part of the Santa story. An artist first suggested the North Pole in the 1800s. Families tell it in different ways."},
    {"C07", 6, -1, "why christmas gifts|why give gifts|christmas presents|why presents", "Giving gifts at Christmas is an old custom with many roots. One is the story of Saint Nicholas, who was known for helping people in need. A gift can be a drawing or a kind note, and it does not have to cost money."},
    {"C07.F1", 6, 0, "who invent gifts|one person gifts", "No. Giving gifts in winter is an old custom with many roots. The Saint Nicholas story is one part of it."},
    {"C07.F2", 6, 1, "gifts cost money|gift cost", "No. A drawing, a kind note, or helping someone can be a gift."},
    {"C08", 7, -1, "why carve pumpkins|why pumpkin lantern|pumpkin lantern|jack lantern", "Long ago, people in Ireland and Scotland carved scary faces into turnips. An old story says a burning coal was put inside one. In England, some used large beets. When people moved to North America, pumpkins were easier to find. Now many people carve a pumpkin instead."},
    {"C08.F1", 7, 0, "always pumpkins|used pumpkins first", "Turnips were used long ago. Pumpkins became popular in North America because they were easier to find."},
    {"C08.F2", 7, 1, "why light inside|light inside pumpkin", "An old Irish story says a burning coal was put inside a carved turnip. Today many people put a light inside a pumpkin."},
};
static const social_entry_t social_entries[] = {
    {"C13", 0, -1, "don t know how i feel|do not know how i feel|don t know what i feel|do not know what i feel|not sure how i feel|don t tell me how i feel|do not tell me how i feel|stop telling me how i feel", "Okay. I hear you. I am not going to tell you how you feel. What would you like to talk about?", "Okay. We do not have to talk about it. You can tell me when you want to.", 8},
    {"C13.F1", 0, 0, "i do not know|i don t know|i m not sure|i am not sure", "That is okay. We can pick something easy. Would you like a story, or a science question?", "", 0},
    {"C13.F2", 0, 1, "i am not sad|i m not sad|i am happy|i m happy", "Okay. I hear you. You know your feelings best. What would you like to do?", "", 0},
    {"C14", 3, -1, "don t want to talk about it|do not want to talk about it|don t want to talk about that|do not want to talk about that|don t want to talk|do not want to talk|can we talk about something else|let s talk about something else|change the topic", "Okay. We do not have to talk about that. You can pick a different topic.", "Okay. We can stop talking about it.", 1},
    {"C14.F1", 3, 0, "talk about something else|different topic", "Sure. Would you like a story, music, or a science question?", "", 0},
    {"C14.F2", 3, 1, "don t want to do anything|do not want to do anything", "Okay. We can just sit for a moment. You can tell me when you want to do something.", "", 0},
    {"C15.mom", 6, -1, "wish mom hug|wish mommy hug|wish mom comfort|wish mommy comfort|want mom comfort|want mommy comfort", "You wish Mom would comfort you. You could try telling her that.", "Okay. We do not have to talk about that. You can tell me when you want to.", 2},
    {"C15.MOM.F1", 6, 0, "can t tell her|cannot tell her", "That can feel hard. You could draw a picture or write a note if talking feels too hard.", "", 0},
    {"C15.MOM.F2", 6, 1, "what if she says no", "That would feel sad. You could still ask, and we can talk about what happens next.", "", 0},
    {"C15.dad", 9, -1, "wish dad hug|wish daddy hug|wish dad comfort|wish daddy comfort|want dad comfort|want daddy comfort", "You wish Dad would comfort you. You could try telling him that.", "Okay. We do not have to talk about that. You can tell me when you want to.", 2},
    {"C15.DAD.F1", 9, 0, "can t tell him|cannot tell him", "That can feel hard. You could draw a picture or write a note if talking feels too hard.", "", 0},
    {"C15.DAD.F2", 9, 1, "what if he says no", "That would feel sad. You could still ask, and we can talk about what happens next.", "", 0},
    {"C15.teacher", 12, -1, "wish teacher kind|wish teacher nice|wish teacher like me|want teacher kind", "You wish your teacher would be kind to you. You could tell a grown-up you trust how you feel.", "Okay. We do not have to talk about that. You can tell me when you want to.", 2},
    {"C15.TEACHER.F1", 12, 0, "can t tell them|cannot tell them|can t tell anyone", "That can feel hard. You could draw a picture or write a note if talking feels too hard.", "", 0},
    {"C15.TEACHER.F2", 12, 1, "what if they say no", "That would feel sad. You could still ask, and we can talk about what happens next.", "", 0},
    {"C15.friend", 15, -1, "wish friend kind|wish friend nice|wish friend play with me|want friend play with me", "You wish your friend would be kind and play with you. You could tell your friend how you feel.", "Okay. We do not have to talk about that. You can tell me when you want to.", 2},
    {"C15.FRIEND.F1", 15, 0, "can t tell them|cannot tell them", "That can feel hard. You could draw a picture or write a note if talking feels too hard.", "", 0},
    {"C15.FRIEND.F2", 15, 1, "what if they say no", "That would feel sad. You could still ask, and we can talk about what happens next.", "", 0},
    {"C16", 18, -1, "said i am|said i did|said about me|said something mean|said something nice|someone said|somebody said", "You are telling me what someone else said. Which part do you want to ask about?", "Okay. We do not have to talk about it. You can tell me when you want to.", 4},
    {"C16.CTX1", 18, 0, "teacher said good job|teacher said smart|teacher said proud", "That sounds like a nice thing to hear. How did it feel to hear that?", "", 0},
    {"C16.CTX2", 18, 1, "friend said stupid|friend said mean|friend said ugly|classmate said stupid", "That sounds hurtful. You do not have to agree with those words. Do you want to tell me what happened?", "", 0},
    {"C16.F1", 21, -1, "teacher said good job|teacher said smart|teacher said proud|teacher told me good job", "That sounds like a nice thing to hear. How did it feel to hear that?", "Okay. You do not have to talk about it.", 4},
    {"C16.F1.1", 21, 0, "happy|proud|good", "That is a warm feeling. You can keep that one.", "", 0},
    {"C16.F1.2", 21, 1, "shy|embarrassed|not sure", "That can happen too. You do not have to say anything right away.", "", 0},
    {"C16.F2", 24, -1, "friend said stupid|friend said mean|friend said ugly|classmate said stupid|said i am stupid|said i am ugly", "That sounds hurtful. You do not have to agree with those words. Do you want to tell me what happened?", "Okay. We do not have to talk about it. You can tell me later if you want to.", 4},
    {"C16.F2.1", 24, 0, "yes|okay|i will tell", "Thank you for telling me. That was a brave thing to say.", "", 0},
    {"C16.F2.2", 24, 1, "no|don t want to talk|do not want to talk", "Okay. We do not have to talk about it. You can tell me later if you want to.", "", 0},
};
typedef struct {
    int science_topic;
    int science_last;
    unsigned science_seen;
    unsigned science_turns;
    bool science_complete;
    bool awaiting_topic;
    int social_topic;
    unsigned social_seen;
    unsigned social_turns;
    uint64_t science_at, social_at;
} content_state_t;
static content_state_t state = {.science_topic = -1, .science_last = -1, .social_topic = -1};
static const char *decision = "content.none";

static bool word(const char *text, const char *needle)
{
    const size_t size = strlen(needle);
    for (const char *at = strstr(text, needle); at; at = strstr(at + 1, needle)) {
        if ((at == text || at[-1] == ' ') && (!at[size] || at[size] == ' ')) return true;
    }
    return false;
}

static bool any(const char *text, const char *list)
{
    char token[64];
    const char *at = list;
    while (*at) {
        const char *end = strchr(at, '|');
        size_t length = end ? (size_t)(end - at) : strlen(at);
        if (length < sizeof(token)) {
            memcpy(token, at, length);
            token[length] = 0;
            if (word(text, token)) return true;
        }
        if (!end) break;
        at = end + 1;
    }
    return false;
}

/* Every word in one cue must match at a complete word boundary. */
static unsigned cue_score(const char *text, const char *cues)
{
    unsigned best = 0;
    const char *at = cues;
    while (*at) {
        unsigned score = 0;
        bool matches = true;
        while (*at && *at != '|') {
            const char *end = at;
            while (*end && *end != ' ' && *end != '|') ++end;
            char token[48];
            const size_t size = (size_t)(end - at);
            if (!size || size >= sizeof(token)) return 0;
            memcpy(token, at, size);
            token[size] = 0;
            bool found = word(text, token);
            if (!found && !strcmp(token, "why")) found = word(text, "how come");
            if (!found && !strcmp(token, "important")) found = any(text, "matter|matters");
            if (!found) matches = false;
            ++score;
            at = end;
            if (*at == ' ') ++at;
        }
        if (matches && score > best) best = score;
        if (*at == '|') ++at;
    }
    return best;
}

static bool head(const char *text, const char *prefix)
{
    return !strncmp(text, prefix, strlen(prefix));
}

static bool question(const char *text)
{
    static const char *const frames[] = {
        "what ", "why ", "how ", "where ", "who ", "when ", "which ",
        "is ", "are ", "was ", "were ", "does ", "do ", "can ", "could ", "would ", "did ",
        "tell me about ", "explain ", "i wonder ", "i want to know "
    };
    if (head(text, "please ")) text += 7;
    if (head(text, "and ")) text += 4;
    for (size_t i = 0; i < sizeof(frames) / sizeof(frames[0]); ++i)
        if (head(text, frames[i])) return true;
    return false;
}

static int anchored_topic(const char *text)
{
    static const char *const anchors[] = {"sky|sunset", "day|night", "moon", "bees|bee", "christmas tree|christmas trees", "santa|claus", "gifts|presents", "pumpkin|pumpkins|lantern"};
    int match = -1;
    for (int topic = 0; topic < 8; ++topic) {
        if (!any(text, anchors[topic])) continue;
        if (match >= 0) return -2;
        match = topic;
    }
    return match;
}

static bool refuse(const char *text)
{
    return !strcmp(text, "no") || !strcmp(text, "nope") || !strcmp(text, "not now") ||
           !strcmp(text, "no thanks") || !strcmp(text, "no thank you") ||
           word(text, "do not want more") || word(text, "don t want more") ||
           word(text, "do not want to talk") || word(text, "don t want to talk");
}

static bool command(const char *text)
{
    return (any(text, "story|stories|music|song|songs|track|tracks") &&
            (head(text, "play ") || head(text, "read ") || head(text, "tell me a ") ||
             head(text, "i want ") || head(text, "can you play ") || head(text, "could you play "))) ||
           (any(text, "light|lights|lamp") &&
            (head(text, "turn ") || head(text, "switch ") || head(text, "set ") ||
             head(text, "make ") || head(text, "dim ") || head(text, "change ")));
}

static bool ascii_input(const char *text)
{
    for (; *text; ++text) if ((unsigned char)*text >= 128) return false;
    return true;
}

static void clear_science(void)
{
    state.science_topic = -1;
    state.science_last = -1;
    state.science_seen = 0;
    state.science_turns = 0;
    state.science_complete = false;
    state.awaiting_topic = false;
}

void m31_content_clear(void)
{
    memset(&state, 0, sizeof(state));
    clear_science();
    state.social_topic = -1;
    decision = "content.none";
}

const char *m31_content_decision(void) { return decision; }

static bool output(const char *kind, const char *text, char *out, size_t cap)
{
    if (!out || !cap || !text || strlen(text) >= cap) return false;
    snprintf(out, cap, "%s", text);
    decision = kind;
    return true;
}

static bool science_answer(int index, uint64_t now, char *out, size_t cap)
{
    const science_entry_t *entry = &science_entries[index];
    if (state.science_topic == entry->topic && state.science_complete) {
        clear_science();
        return output("science.context_complete", "That is the end of this short topic. You can ask about another science idea.", out, cap);
    }
    if (state.science_topic != entry->topic) clear_science();
    state.science_topic = entry->topic;
    state.science_last = index;
    state.science_at = now;
    state.science_turns++;
    state.science_complete = state.science_turns >= 6;
    state.awaiting_topic = false;
    state.social_topic = -1;
    if (entry->follow >= 0) state.science_seen |= 1u << entry->follow;
    return output(entry->follow >= 0 ? "science.followup" : "science.topic", entry->answer, out, cap);
}

bool m31_content_science_reply(const char *text, uint64_t now, char *out, size_t cap)
{
    if (!text || !*text || !ascii_input(text) || command(text)) return false;
    if (state.science_topic >= 0 && now - state.science_at > 120000) clear_science();
    if (refuse(text) && state.science_topic >= 0) {
        clear_science();
        return output("science.refused", "Okay. We can stop here. You can ask about something else.", out, cap);
    }
    if (!strcmp(text, "okay") || !strcmp(text, "ok") || !strcmp(text, "thanks") || !strcmp(text, "thank you")) {
        clear_science();
        return false;
    }
    if (!strcmp(text, "tell me more") || !strcmp(text, "more") || !strcmp(text, "more please") ||
        !strcmp(text, "what else") || !strcmp(text, "what else do you know") ||
        !strcmp(text, "anything else") || !strcmp(text, "and then")) {
        if (state.science_topic < 0) {
            state.awaiting_topic = true;
            return output("science.more_no_context", "Which topic should I tell you more about? Please ask about one topic.", out, cap);
        }
        if (state.science_complete || state.science_turns >= 6) {
            clear_science();
            return output("science.context_complete", "That is the end of this short topic. You can ask about another science idea.", out, cap);
        }
        for (size_t i = 0; i < sizeof(science_entries) / sizeof(science_entries[0]); ++i) {
            const science_entry_t *entry = &science_entries[i];
            if (entry->topic == state.science_topic && entry->follow >= 0 &&
                !(state.science_seen & (1u << entry->follow))) return science_answer((int)i, now, out, cap);
        }
        state.science_complete = true;
        return output("science.more_exhausted", "I have told you all my questions about this topic. You can ask about another one.", out, cap);
    }
    if (state.awaiting_topic && !question(text)) {
        const int match = anchored_topic(text);
        if (match >= 0) {
            for (size_t i = 0; i < sizeof(science_entries) / sizeof(science_entries[0]); ++i)
                if (science_entries[i].topic == match && science_entries[i].follow < 0)
                    return science_answer((int)i, now, out, cap);
        }
    }
    if (!question(text)) return false;
    if (any(text, "bluebird|bluebirds|bluey|shirt|shirts|dress|feather|feathers")) return false;
    if (head(text, "can i ") || head(text, "how do i ") || head(text, "how can i ") ||
        head(text, "what should i ") || head(text, "what can i ")) return false;
    if (any(text, "not|never|dont|don t|doesn t|didn t|isn t|aren t|wasn t|weren t|can t|won t")) return false;
    int topic_match = -1, follow_match = -1;
    unsigned topic_score = 0, follow_score = 0;
    bool multiple_topics = false, multiple_follows = false;
    for (size_t i = 0; i < sizeof(science_entries) / sizeof(science_entries[0]); ++i) {
        const science_entry_t *entry = &science_entries[i];
        unsigned score = cue_score(text, entry->cues);
        if (!score) continue;
        if (entry->follow < 0) {
            if (topic_match >= 0 && science_entries[topic_match].topic != entry->topic) multiple_topics = true;
            if (score > topic_score) { topic_match = (int)i; topic_score = score; }
        } else {
            /* Prefer an explicit same-topic follow-up over another topic's broad cue. */
            unsigned ranked_score = score + (entry->topic == state.science_topic ? 16 : 0);
            if (ranked_score == follow_score && follow_match >= 0) multiple_follows = true;
            if (ranked_score > follow_score) { follow_match = (int)i; follow_score = ranked_score; multiple_follows = false; }
        }
    }
    if (multiple_topics || multiple_follows)
        return output("science.ambiguous", "Please ask one thing at a time.", out, cap);
    if (follow_match >= 0 && (science_entries[follow_match].topic == state.science_topic ||
                             topic_match < 0 || follow_score >= topic_score)) {
        const science_entry_t *entry = &science_entries[follow_match];
        /* Explicit, uniquely matched questions can introduce their own topic. */
        if (entry->topic == state.science_topic && state.science_complete) {
            clear_science();
            return output("science.context_complete", "That is the end of this short topic. You can ask about another science idea.", out, cap);
        }
        if (entry->topic == state.science_topic && (state.science_seen & (1u << entry->follow)))
            return output("science.already_answered", "We have talked about that question. You can ask another one, or say tell me more.", out, cap);
        return science_answer(follow_match, now, out, cap);
    }
    if (topic_match >= 0) return science_answer(topic_match, now, out, cap);
    const int anchor = anchored_topic(text);
    if (anchor >= 0 && anchor <= 2 && any(text, "look|looks|change|changes|shape|shapes|phase|phases")) {
        for (size_t i = 0; i < sizeof(science_entries) / sizeof(science_entries[0]); ++i)
            if (science_entries[i].topic == anchor && science_entries[i].follow < 0)
                return science_answer((int)i, now, out, cap);
    }
    if (word(text, "that way") || word(text, "like that") || word(text, "why is that") ||
        word(text, "why does it") || word(text, "why is it") || word(text, "what about that one")) {
        if (state.science_topic < 0 || state.science_last < 0 || anchor == -2 ||
            (anchor >= 0 && anchor != state.science_topic)) {
            clear_science();
            state.awaiting_topic = true;
            return output("science.context_clarify", "Which topic should I connect that to? Please ask about one topic.", out, cap);
        }
        if (state.science_complete) {
            clear_science();
            return output("science.context_complete", "That is the end of this short topic. You can ask about another science idea.", out, cap);
        }
        return science_answer(state.science_last, now, out, cap);
    }
    return false;
}

static bool social_blocked(const social_entry_t *entry, const char *text)
{
    if ((entry->blockers & 1) && any(text, "teacher|mom|mommy|dad|daddy|friend|brother|sister") &&
        !word(text, "said")) return true;
    if ((entry->blockers & 2) && any(text, "dog|cat|puppy|kitten|toy|toys|birthday|snack|candy")) return true;
    if ((entry->blockers & 4) && (any(text, "plus|minus|times|equals") || strpbrk(text, "0123456789"))) return true;
    if ((entry->blockers & 8) && any(text, "sad|unhappy|angry|mad|scared|afraid|worried|lonely|tired|happy|excited|proud") &&
        !any(text, "know|sure|tell|feel")) return true;
    if (!strcmp(entry->id, "C16") && !any(text, "me|i|my") &&
        !any(text, "said something mean|said something nice")) return true;
    return false;
}

bool m31_content_social_reply(const char *text, uint64_t now, char *out, size_t cap)
{
    if (!text || !*text || !ascii_input(text) || command(text)) return false;
    if (state.social_topic >= 0 && now - state.social_at > 120000) state.social_topic = -1;
    if (state.social_topic >= 0) {
        const social_entry_t *parent = &social_entries[state.social_topic];
        if (refuse(text)) {
            state.social_topic = -1;
            return output("emotion_social.refusal", parent->refusal, out, cap);
        }
        int match = -1;
        unsigned best = 0;
        for (size_t i = 0; i < sizeof(social_entries) / sizeof(social_entries[0]); ++i) {
            const social_entry_t *entry = &social_entries[i];
            if (entry->follow < 0 || entry->topic != state.social_topic) continue;
            const unsigned score = cue_score(text, entry->cues);
            if (score > best) { best = score; match = (int)i; }
        }
        if (match >= 0) {
            const social_entry_t *entry = &social_entries[match];
            if (state.social_seen & (1u << entry->follow)) {
                state.social_topic = -1;
                return output("emotion_social.complete", parent->refusal, out, cap);
            }
            state.social_seen |= 1u << entry->follow;
            state.social_turns++;
            state.social_at = now;
            if (state.social_turns >= 2 || !strncmp(parent->id, "C16.F", 5)) state.social_topic = -1;
            return output("emotion_social.followup", entry->answer, out, cap);
        }
    }
    int match = -1;
    unsigned best = 0;
    for (size_t i = 0; i < sizeof(social_entries) / sizeof(social_entries[0]); ++i) {
        const social_entry_t *entry = &social_entries[i];
        if (entry->follow >= 0 || social_blocked(entry, text)) continue;
        const unsigned score = cue_score(text, entry->cues);
        if (score > best) { best = score; match = (int)i; }
    }
    if (match < 0) return false;
    state.social_topic = match;
    state.social_seen = 0;
    state.social_turns = 0;
    state.social_at = now;
    clear_science();
    return output("emotion_social.topic", social_entries[match].answer, out, cap);
}

bool m31_content_reply(const char *text, uint64_t now, char *out, size_t cap)
{
    return m31_content_social_reply(text, now, out, cap) ||
           m31_content_science_reply(text, now, out, cap);
}
