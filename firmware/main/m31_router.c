#include "m31_router.h"
#include "m31_holiday.h"
#include "m31_knowledge.h"
#include "m31_companion.h"
#include "m31_content.h"
#include "m31_qa.h"
#include "m31_guess.h"
#include "m31_session.h"
#include "m31_light.h"
#include "esp_timer.h"
#include <ctype.h>
#include <stdio.h>
#include <string.h>

#define PENDING_MS 120000
#define SPEAK_BUF 1024

typedef enum { PEND_NONE = 0, PEND_MEDIA, PEND_RIDDLE, PEND_QA, PEND_ACOUSTIC_MEDIA, PEND_MEDIA_CHOICE, PEND_AUTHOR } pend_t;

static struct {
    pend_t kind;
    uint8_t media_kind;
    uint16_t candidates[2];
    int candidate_count;
    uint64_t at_ms;
    const char *author;
} g_pending;
static m31_media_entry_t g_last;
static bool g_has_last;

static const char *FIXED_HELLO = "Hello! I am ready to chat.";
static const char *FIXED_CAPS = "I can tell stories, play music, and talk about Christmas and Halloween.";
static const char *FIXED_WELCOME = "You are welcome.";
static const char *FIXED_GOODBYE = "Goodbye. See you next time.";
static const char *FIXED_YESNO = "Please say yes or no.";
static const char *FIXED_RIDDLE_Q = "Would you like to play a riddle? Please say yes or no.";
static const char *FIXED_RIDDLE_START = "Let us play a riddle.";
static const char *FIXED_AGAIN = M31_RETRY_TEXT;
static const char *FIXED_FIRST = "First choice.";
static const char *FIXED_SECOND = "Second choice.";
static const char *FIXED_STOPPING = "Stopping.";
static const char *FIXED_KNOWLEDGE = "I do not know that yet. We can try a holiday question.";

static void copy(char *dst, size_t cap, const char *s)
{
    if (cap) snprintf(dst, cap, "%s", s ? s : "");
}

static void append(char *dst, size_t cap, const char *s)
{
    if (!s || !*s) return;
    size_t n = strlen(dst);
    if (n + 1 < cap) snprintf(dst + n, cap - n, "%s%s", n ? "|" : "", s);
}

static bool yes(const char *n)
{
    return strcmp(n, "yes") == 0 || strcmp(n, "yeah") == 0 || strcmp(n, "yep") == 0 ||
           strcmp(n, "ya") == 0 || strcmp(n, "yah") == 0 || strcmp(n, "ye") == 0 ||
           strcmp(n, "y") == 0 || strcmp(n, "okay") == 0 || strcmp(n, "ok") == 0 ||
           strcmp(n, "sure") == 0 || strcmp(n, "please") == 0 ||
           strcmp(n, "yes please") == 0 || strcmp(n, "yeah please") == 0;
}
static bool no(const char *n)
{
    return strcmp(n, "no") == 0 || strcmp(n, "nope") == 0 || strcmp(n, "nah") == 0 ||
           strcmp(n, "naw") == 0 || strcmp(n, "not now") == 0 ||
           strcmp(n, "no thanks") == 0 || strcmp(n, "no thank you") == 0 ||
           strncmp(n, "no thanks ", 10) == 0 || strncmp(n, "no thank you ", 13) == 0 ||
           strcmp(n, "not that one") == 0 ||
           strstr(n, "do not") || strstr(n, "don't");
}

static bool is_question(const char *n)
{
    if (!strncmp(n, "please ", 7)) n += 7;
    if (!strncmp(n, "tell me ", 8)) n += 8;
    static const char *const heads[] = {
        "what ", "when ", "where ", "why ", "who ", "how ", "which ",
        "is ", "are ", "does ", "do ",
    };
    for (size_t i = 0; i < sizeof(heads) / sizeof(heads[0]); ++i) {
        if (!strncmp(n, heads[i], strlen(heads[i]))) return true;
    }
    return false;
}

static bool word_present(const char *s, const char *w)
{
    size_t l = strlen(w);
    const char *p = s;
    while ((p = strstr(p, w)) != NULL) {
        if ((p == s || p[-1] == ' ') && (p[l] == 0 || p[l] == ' ')) return true;
        p += l;
    }
    return false;
}

static bool starts_with(const char *s, const char *p)
{
    return strncmp(s, p, strlen(p)) == 0;
}

static bool has_light_word(const char *n)
{
    return word_present(n, "light") || word_present(n, "lights") ||
           word_present(n, "lite") || word_present(n, "lites") ||
           word_present(n, "lyt") || word_present(n, "liet") ||
           word_present(n, "lightz") || strstr(n, "lightoff") || strstr(n, "lighton") ||
           strstr(n, "lightson") || strstr(n, "lightsoff");
}

static m31_light_color_t color_at(const char *n)
{
    if (word_present(n, "warm white") || word_present(n, "warm wite") ||
        word_present(n, "warm light") || word_present(n, "warm lights")) return M31_LIGHT_WARM_WHITE;
    if (word_present(n, "red") || word_present(n, "read")) return M31_LIGHT_RED;
    if (word_present(n, "green") || word_present(n, "gren")) return M31_LIGHT_GREEN;
    if (word_present(n, "blue") || word_present(n, "blew")) return M31_LIGHT_BLUE;
    if (word_present(n, "yellow") || word_present(n, "yello")) return M31_LIGHT_YELLOW;
    if (word_present(n, "purple") || word_present(n, "purpel")) return M31_LIGHT_PURPLE;
    if (word_present(n, "white") || word_present(n, "wite")) return M31_LIGHT_WHITE;
    if (word_present(n, "orange") || word_present(n, "orenge")) return M31_LIGHT_ORANGE;
    if (word_present(n, "pink")) return M31_LIGHT_PINK;
    if (word_present(n, "cyan") || word_present(n, "sian")) return M31_LIGHT_CYAN;
    if (word_present(n, "amber") || word_present(n, "ambar")) return M31_LIGHT_AMBER;
    return M31_LIGHT_NONE;
}

static bool command_verbs(const char *n)
{
    return strstr(n, "turn ") || strstr(n, "make ") || strstr(n, "set ") ||
           strstr(n, "switch ") || strstr(n, "change ");
}

static bool color_context(const char *n)
{
    return starts_with(n, "make the light") || starts_with(n, "make the lights") ||
           starts_with(n, "turn the light") || starts_with(n, "turn the lights") ||
           starts_with(n, "set the light") || starts_with(n, "set the lights") ||
           starts_with(n, "switch the light") || starts_with(n, "switch the lights") ||
           starts_with(n, "change the light") || starts_with(n, "change the lights") ||
           starts_with(n, "light ") || starts_with(n, "lights ") ||
           strstr(n, "make the light") || strstr(n, "turn the light") ||
           strstr(n, "set the light") || strstr(n, "switch the light") ||
           strstr(n, "change the light");
}

static bool light_phrase_ok(const char *n, const char *lead)
{
    if (!has_light_word(n)) return false;
    return starts_with(n, lead) || starts_with(n, "light") || starts_with(n, "lights") ||
           color_context(n) || command_verbs(n);
}

static bool starts_with_color(const char *n)
{
    return starts_with(n, "red") || starts_with(n, "green") || starts_with(n, "gren") ||
           starts_with(n, "blue") || starts_with(n, "blew") || starts_with(n, "yellow") ||
           starts_with(n, "yello") || starts_with(n, "purple") || starts_with(n, "purpel") ||
           starts_with(n, "white") || starts_with(n, "wite") || starts_with(n, "warm") ||
           starts_with(n, "orange") || starts_with(n, "orenge") || starts_with(n, "pink") ||
           starts_with(n, "cyan") || starts_with(n, "sian") || starts_with(n, "amber") ||
           starts_with(n, "ambar");
}

static void drop_first_color(char *s)
{
    static const char *words[] = {"warm white", "warm wite", "warm light", "red", "read",
                                  "green", "gren", "blue", "blew", "yellow", "yello",
                                  "purple", "purpel", "white", "wite", "orange", "orenge",
                                  "pink", "cyan", "sian", "amber", "ambar"};
    for (size_t i = 0; i < sizeof(words) / sizeof(words[0]); ++i) {
        char *at = strstr(s, words[i]);
        if (!at) continue;
        size_t l = strlen(words[i]);
        if ((at == s || at[-1] == ' ') && (at[l] == 0 || at[l] == ' ')) {
            memmove(at, at + l, strlen(at + l) + 1);
            return;
        }
    }
}

static bool parse_light_command(const char *n, m31_light_cmd_t *out)
{
    if (!n || !out) return false;
    if (is_question(n) || strstr(n, "what color") || strstr(n, "what colour")) return false;
    if (!has_light_word(n)) return false;

    memset(out, 0, sizeof(*out));

    bool off = (word_present(n, "off") || word_present(n, "out") ||
                strstr(n, "lightoff") || strstr(n, "lightsoff")) && has_light_word(n);
    if (off) { out->kind = M31_LIGHT_CMD_OFF; return true; }

    bool auto_on = (word_present(n, "automatic") || word_present(n, "auto") ||
                    word_present(n, "normal")) && has_light_word(n) &&
                   (light_phrase_ok(n, "automatic") || light_phrase_ok(n, "auto") ||
                    light_phrase_ok(n, "normal"));
    if (auto_on) { out->kind = M31_LIGHT_CMD_AUTO; return true; }

    bool faster = (word_present(n, "faster") || word_present(n, "quicker") ||
                   strstr(n, "speed up")) && light_phrase_ok(n, "faster");
    bool slower = (word_present(n, "slower") || strstr(n, "slow down")) &&
                  light_phrase_ok(n, "slower");
    if (faster) { out->kind = M31_LIGHT_CMD_FASTER; return true; }
    if (slower) { out->kind = M31_LIGHT_CMD_SLOWER; return true; }

    bool brighter = (word_present(n, "brighter") || word_present(n, "brighten") ||
                     strstr(n, "turn up") || strstr(n, "lights up") ||
                     strstr(n, "light up")) && light_phrase_ok(n, "brighter");
    bool dimmer = (word_present(n, "dim") || word_present(n, "dimmer") ||
                   word_present(n, "darker") || strstr(n, "turn down") ||
                   strstr(n, "lights down")) && light_phrase_ok(n, "dim");
    if (brighter) { out->kind = M31_LIGHT_CMD_BRIGHTER; return true; }
    if (dimmer) { out->kind = M31_LIGHT_CMD_DIMMER; return true; }

    m31_light_color_t c1 = color_at(n);
    m31_light_color_t c2 = M31_LIGHT_NONE;
    if (c1 != M31_LIGHT_NONE) {
        char rest[512];
        snprintf(rest, sizeof(rest), "%s", n);
        drop_first_color(rest);
        c2 = color_at(rest);
        if (c2 == c1) c2 = M31_LIGHT_NONE;
    }

    bool effect_word = strstr(n, "rainbow") || strstr(n, "rain bow") ||
                       strstr(n, "breath") || strstr(n, "chase") || strstr(n, "chacing") || strstr(n, "chasing") ||
                       strstr(n, "alternat") || strstr(n, "split") ||
                       (strstr(n, "two color") && has_light_word(n));
    if (effect_word) {
        bool ctx = light_phrase_ok(n, "rainbow") || light_phrase_ok(n, "breath") ||
                   light_phrase_ok(n, "chase") || light_phrase_ok(n, "alternat") ||
                   light_phrase_ok(n, "split") || light_phrase_ok(n, "two color") ||
                   starts_with(n, "reverse") || starts_with(n, "chac") ||
                   starts_with(n, "chas") || starts_with_color(n);
        if (ctx) {
            out->kind = M31_LIGHT_CMD_EFFECT;
            out->color1 = c1;
            out->color2 = c2;
            if (strstr(n, "rainbow") || strstr(n, "rain bow")) out->effect = M31_EFFECT_RAINBOW;
            else if (strstr(n, "breath")) out->effect = M31_EFFECT_BREATHING;
            else if (strstr(n, "split")) out->effect = M31_EFFECT_SPLIT;
            else if (strstr(n, "alternat") || strstr(n, "two color"))
                out->effect = M31_EFFECT_ALTERNATE;
            else if (strstr(n, "reverse") || strstr(n, "backward"))
                out->effect = M31_EFFECT_CHASE_REVERSE;
            else out->effect = M31_EFFECT_CHASE;
            return true;
        }
    }

    if (c1 != M31_LIGHT_NONE) {
        bool ctx = color_context(n) || starts_with(n, "light") || starts_with(n, "lights") ||
                   starts_with_color(n) || command_verbs(n);
        if (!ctx) return false;
        out->kind = M31_LIGHT_CMD_COLOR;
        out->color1 = c1;
        out->color2 = c2;
        out->effect = c2 != M31_LIGHT_NONE ? M31_EFFECT_ALTERNATE : M31_EFFECT_SOLID;
        return true;
    }

    bool on = (word_present(n, "on") || strstr(n, "lighton") || strstr(n, "lightson")) &&
              light_phrase_ok(n, "on");
    if (on) { out->kind = M31_LIGHT_CMD_ON; return true; }
    return false;
}

m31_play_control_t m31_router_play_control(const char *text, m31_light_cmd_t *light)
{
    char n[160];
    if (!text || strlen(text) >= sizeof(n)) return M31_PLAY_CONTROL_NONE;
    m31_media_normalize(text, n, sizeof(n));
    const char *s = !strncmp(n, "please ", 7) ? n + 7 : n;
    const size_t len = strlen(s);
    if (len > 7 && !strcmp(s + len - 7, " please")) n[(s - n) + len - 7] = 0;
    static const struct { const char *text; m31_play_control_t command; } controls[] = {
        {"stop", M31_PLAY_CONTROL_PAUSE}, {"stop it", M31_PLAY_CONTROL_PAUSE},
        {"stop now", M31_PLAY_CONTROL_PAUSE}, {"stop playing", M31_PLAY_CONTROL_PAUSE},
        {"stop the music", M31_PLAY_CONTROL_PAUSE}, {"stop the song", M31_PLAY_CONTROL_PAUSE},
        {"stop the story", M31_PLAY_CONTROL_PAUSE}, {"pause", M31_PLAY_CONTROL_PAUSE},
        {"pause it", M31_PLAY_CONTROL_PAUSE}, {"pause playing", M31_PLAY_CONTROL_PAUSE},
        {"stub", M31_PLAY_CONTROL_PAUSE}, {"stopb", M31_PLAY_CONTROL_PAUSE},
        {"stop for a moment", M31_PLAY_CONTROL_PAUSE}, {"stop for a second", M31_PLAY_CONTROL_PAUSE},
        {"stop for a minute", M31_PLAY_CONTROL_PAUSE}, {"hold on", M31_PLAY_CONTROL_PAUSE},
        {"wait a moment", M31_PLAY_CONTROL_PAUSE}, {"wait a second", M31_PLAY_CONTROL_PAUSE},
        {"just a moment", M31_PLAY_CONTROL_PAUSE}, {"one moment", M31_PLAY_CONTROL_PAUSE},
        {"continue", M31_PLAY_CONTROL_RESUME}, {"continue playing", M31_PLAY_CONTROL_RESUME},
        {"contiue", M31_PLAY_CONTROL_RESUME}, {"contenu", M31_PLAY_CONTROL_RESUME},
        {"continue the story", M31_PLAY_CONTROL_RESUME}, {"continue the music", M31_PLAY_CONTROL_RESUME},
        {"resume", M31_PLAY_CONTROL_RESUME}, {"resume playing", M31_PLAY_CONTROL_RESUME},
        {"go on", M31_PLAY_CONTROL_RESUME}, {"keep going", M31_PLAY_CONTROL_RESUME},
        {"carry on", M31_PLAY_CONTROL_RESUME}, {"keep playing", M31_PLAY_CONTROL_RESUME},
        {"go ahead", M31_PLAY_CONTROL_RESUME},
        {"bye", M31_PLAY_CONTROL_CLOSE}, {"bye bye", M31_PLAY_CONTROL_CLOSE},
        {"byebye", M31_PLAY_CONTROL_CLOSE}, {"goodbye", M31_PLAY_CONTROL_CLOSE},
        {"good bye", M31_PLAY_CONTROL_CLOSE}, {"good by", M31_PLAY_CONTROL_CLOSE},
    };
    for (size_t i = 0; i < sizeof(controls) / sizeof(controls[0]); ++i) {
        if (!strcmp(s, controls[i].text)) return controls[i].command;
    }
    if (!light) return M31_PLAY_CONTROL_NONE;
    if (!strncmp(s, "can you ", 8)) s += 8;
    else if (!strncmp(s, "could you ", 10)) s += 10;
    static const char *const colors[] = {
        "red","green","blue","yellow","purple","white","warm white","orange","pink","cyan","amber"
    };
    for (size_t i = 0; i < sizeof(colors) / sizeof(colors[0]); ++i) {
        char merged[24], expanded[28];
        snprintf(merged, sizeof(merged), "%slight", colors[i]);
        if (!strcmp(s, merged)) {
            snprintf(expanded, sizeof(expanded), "%s light", colors[i]);
            return parse_light_command(expanded, light) ? M31_PLAY_CONTROL_LIGHT : M31_PLAY_CONTROL_NONE;
        }
    }
    if (!has_light_word(s)) return M31_PLAY_CONTROL_NONE;
    static const char *const words[] = {
        "light","lights","lightoff","lightsoff","lighton","lightson","the","to","and",
        "turn","switch","set","make","change","on","off","out","up","down",
        "red","green","blue","yellow","purple","white","warm","orange","pink","cyan","amber",
        "gren","blew","yello","purpel","wite","orenge","sian","ambar",
        "auto","automatic","normal","brighter","brighten","dim","dimmer","darker",
        "faster","quicker","slower","speed","slow",
        "rainbow","rain","bow","breathing","breath","chase","chasing","chacing",
        "reverse","backward","alternate","alternating","split","two","color","colours","colors"
    };
    char copy[160];
    snprintf(copy, sizeof(copy), "%s", s);
    unsigned count = 0;
    for (char *save = NULL, *word = strtok_r(copy, " ", &save); word; word = strtok_r(NULL, " ", &save)) {
        bool known = false;
        for (size_t i = 0; i < sizeof(words) / sizeof(words[0]); ++i) {
            if (!strcmp(word, words[i])) { known = true; break; }
        }
        if (!known || ++count > 10) return M31_PLAY_CONTROL_NONE;
    }
    return parse_light_command(s, light) ? M31_PLAY_CONTROL_LIGHT : M31_PLAY_CONTROL_NONE;
}

static bool word_boundary(const char *s, const char *p, size_t len)
{
    return (p == s || p[-1] == ' ') && (p[len] == 0 || p[len] == ' ');
}

static void replace_word(char *s, const char *bad, const char *good)
{
    const size_t bl = strlen(bad), gl = strlen(good);
    char *p = s;
    while ((p = strstr(p, bad)) != NULL) {
        if (word_boundary(s, p, bl)) {
            memmove(p + gl, p + bl, strlen(p + bl) + 1);
            memcpy(p, good, gl);
            p += gl;
        } else {
            p += bl;
        }
    }
}

static bool later_has(const char *p, const char *a, const char *b, const char *c)
{
    for (const char *q = p; q && *q; ++q) {
        if ((a && strncmp(q, a, strlen(a)) == 0) || (b && strncmp(q, b, strlen(b)) == 0) ||
            (c && strncmp(q, c, strlen(c)) == 0)) return true;
        if (isdigit((unsigned char)*q)) return true;
    }
    return false;
}

static void repair_request(const char *n, char *out, size_t cap)
{
    snprintf(out, cap, "%s", n ? n : "");
    replace_word(out, "sona", "song");
    replace_word(out, "sangu", "song");
    replace_word(out, "ong", "song");
    replace_word(out, "stori", "story");
    replace_word(out, "stary", "story");
    replace_word(out, "starry", "story");
    replace_word(out, "trak", "track");
    replace_word(out, "rido", "riddle");
    replace_word(out, "riddo", "riddle");
    replace_word(out, "reado", "riddle");
    replace_word(out, "reido", "riddle");
    replace_word(out, "reader", "riddle");
    replace_word(out, "ridle", "riddle");
    replace_word(out, "kresmas", "christmas");
    replace_word(out, "creismas", "christmas");
    replace_word(out, "crasmas", "christmas");
    replace_word(out, "chrestmas", "christmas");
    replace_word(out, "hallowing", "halloween");
    replace_word(out, "halowin", "halloween");
    replace_word(out, "playaer", "play");
    replace_word(out, "plays", "play");
    replace_word(out, "paly", "play");
    replace_word(out, "klay", "play");
    char *p = strstr(out, "clay");
    while (p) {
        if (word_boundary(out, p, 4)) { memcpy(p, "play", 4); p += 4; }
        else p += 4;
        p = strstr(p, "clay");
    }
    p = strstr(out, "las");
    while (p) {
        if (word_boundary(out, p, 3) && later_has(p + 3, "riddle", "game", "play")) {
            memmove(p + 4, p + 3, strlen(p + 3) + 1);
            memcpy(p, "play", 4);
            p += 4;
        } else p += 3;
        p = strstr(p, "las");
    }
    p = strstr(out, "place");
    while (p) {
        if (word_boundary(out, p, 5) && later_has(p + 5, "one", "two", "hundred")) {
            memmove(p + 4, p + 5, strlen(p + 5) + 1);
            memcpy(p, "play", 4);
            p += 4;
        } else p += 5;
        p = strstr(p, "place");
    }
}

static void set_pending(pend_t kind, uint8_t media_kind, uint16_t a, uint16_t b, int count, uint64_t now)
{
    g_pending.kind = kind;
    g_pending.media_kind = media_kind;
    g_pending.candidates[0] = a;
    g_pending.candidates[1] = b;
    g_pending.candidate_count = count;
    g_pending.at_ms = now;
}

static void clear_pending(void) { g_pending.kind = PEND_NONE; }

static bool speak_media_confirm(const m31_media_entry_t *e, bool with_yesno, m31_route_t *out)
{
    out->action = M31_ACT_SPEAK;
    out->has_media = false;
    out->speak[0] = 0;
    append(out->speak, sizeof(out->speak), e->call_name);
    if (with_yesno) append(out->speak, sizeof(out->speak), FIXED_YESNO);
    out->decision = "media.number_confirmation";
    return true;
}

static bool offer_ranked_media(uint8_t kind, const char *name, uint64_t now_ms, m31_route_t *out)
{
    m31_media_entry_t ranked[2];
    float scores[2];
    const size_t count = m31_media_rank_names(kind, name, ranked, scores);
    if (!count || scores[0] < 0.78f) return false;
    if (count == 2 && scores[1] >= 0.78f && scores[0] - scores[1] <= 0.10f) {
        set_pending(PEND_MEDIA, kind, ranked[0].number, ranked[1].number, 2, now_ms);
        out->action = M31_ACT_CONFIRM;
        out->speak[0] = 0;
        append(out->speak, sizeof(out->speak), FIXED_FIRST);
        append(out->speak, sizeof(out->speak), ranked[0].call_name);
        append(out->speak, sizeof(out->speak), FIXED_SECOND);
        append(out->speak, sizeof(out->speak), ranked[1].call_name);
        append(out->speak, sizeof(out->speak), "Please say first or second.");
        out->decision = "media.title_choices";
        return true;
    }
    set_pending(PEND_ACOUSTIC_MEDIA, kind, ranked[0].number, 0, 1, now_ms);
    speak_media_confirm(&ranked[0], true, out);
    out->decision = "media.fuzzy_confirmation";
    return true;
}

static bool play_entry_as(const m31_media_entry_t *e, const char *decision, m31_route_t *out)
{
    clear_pending();
    m31_content_clear();
    m31_knowledge_clear();
    m31_companion_clear();
    m31_holiday_clear();
    m31_qa_clear();
    m31_guess_clear();
    out->action = M31_ACT_PLAY;
    out->has_media = true;
    out->media = *e;
    out->speak[0] = 0;
    out->decision = decision;
    return true;
}

static bool play_entry(const m31_media_entry_t *e, m31_route_t *out)
{
    return play_entry_as(e, "media.catalog_number", out);
}

void m31_router_init(void)
{
    m31_content_clear();
    m31_knowledge_clear();
    m31_companion_clear();
    memset(&g_pending, 0, sizeof(g_pending));
    memset(&g_last, 0, sizeof(g_last));
    g_has_last = false;
}

bool m31_router_pending(void)
{
    if (g_pending.kind == PEND_NONE) return false;
    uint64_t now = (uint64_t)(esp_timer_get_time() / 1000);
    if (now - g_pending.at_ms > PENDING_MS) { clear_pending(); return false; }
    return true;
}

bool m31_router_pending_music(void)
{
    return m31_router_pending() && g_pending.media_kind == M31_KIND_MUSIC &&
           (g_pending.kind == PEND_MEDIA || g_pending.kind == PEND_ACOUSTIC_MEDIA);
}

void m31_router_cancel_pending(void)
{
    clear_pending();
}

bool m31_router_confirm_no(uint64_t now_ms, m31_route_t *out)
{
    (void)now_ms;
    pend_t kind = g_pending.kind;
    clear_pending();
    out->action = M31_ACT_SPEAK;
    copy(out->speak, sizeof(out->speak), "Okay.");
    out->decision = kind == PEND_RIDDLE ? "expansion.game_declined"
                  : kind == PEND_QA ? "expansion.qa_declined"
                  : "confirmation.declined";
    return true;
}

bool m31_router_confirm_yes(uint64_t now_ms, m31_route_t *out)
{
    (void)now_ms;
    if (g_pending.kind == PEND_RIDDLE) {
        char intro[768];
        clear_pending();
        if (m31_holiday_start("play a riddle", intro, sizeof intro)) {
            out->action = M31_ACT_SPEAK;
            copy(out->speak, sizeof(out->speak), intro);
            out->decision = m31_holiday_decision();
            return true;
        }
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_AGAIN);
        out->decision = "fallback.unclear";
        return true;
    }
    if (g_pending.kind == PEND_QA) {
        char answer[768];
        clear_pending();
        if (m31_holiday_start_qa_id("christmas", "CH-Q12", answer, sizeof answer)) {
            out->action = M31_ACT_SPEAK;
            copy(out->speak, sizeof(out->speak), answer);
            out->decision = m31_holiday_decision();
            return true;
        }
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_KNOWLEDGE);
        out->decision = "fallback.knowledge";
        return true;
    }
    if ((g_pending.kind == PEND_MEDIA || g_pending.kind == PEND_ACOUSTIC_MEDIA) &&
        g_pending.candidate_count > 0) {
        m31_media_entry_t e;
        if (m31_media_find(g_pending.media_kind, g_pending.candidates[0], &e)) {
            clear_pending();
            return play_entry_as(&e, "media.confirmed", out);
        }
    }
    clear_pending();
    out->action = M31_ACT_SPEAK;
    copy(out->speak, sizeof(out->speak), FIXED_AGAIN);
    out->decision = "fallback.unclear";
    return true;
}

void m31_router_note_played(const m31_media_entry_t *e)
{
    if (!e) return;
    g_last = *e;
    g_has_last = true;
}

bool m31_router_repeat_last(m31_route_t *out)
{
    if (!g_has_last) return false;
    return play_entry(&g_last, out);
}

static bool offer_first_story(uint64_t now_ms, m31_route_t *out)
{
    m31_media_entry_t entry;
    if (!m31_media_find(M31_KIND_STORY, 1, &entry)) return false;
    set_pending(PEND_MEDIA, M31_KIND_STORY, entry.number, 0, 1, now_ms);
    speak_media_confirm(&entry, true, out);
    out->decision = "media.story_confirmation";
    return true;
}

static bool is_generic_music_request(const char *text)
{
    static const char *const requests[] = {
        "play music", "play some music", "play a song", "play me a song",
        "play me some music", "play a track", "play song", "play track",
        "please play music", "please play some music", "can you play music",
        "can you play some music", "could you play some music", "start music",
        "plays on music", "le a music"
    };
    for (size_t i = 0; i < sizeof(requests) / sizeof(requests[0]); ++i) {
        if (strcmp(text, requests[i]) == 0) return true;
    }
    return false;
}

static bool next_music(m31_media_entry_t *entry)
{
    if (g_has_last && g_last.kind == M31_KIND_MUSIC) {
        return m31_media_next(M31_KIND_MUSIC, g_last.number, entry);
    }
    return m31_media_find(M31_KIND_MUSIC, 1, entry);
}

static bool offer_music(m31_route_t *out)
{
    m31_media_entry_t entry;
    return next_music(&entry) && play_entry_as(&entry, "media.music", out);
}

#ifdef M31_MEDIA_CANDIDATE
static bool can_ask_acoustic_media(const char *text, char *n, size_t cap)
{
    if (!text || g_pending.kind != PEND_NONE) return false;
    m31_media_normalize(text, n, cap);
    return n[0] && !yes(n) && !no(n) && !word_present(n, "no") && !word_present(n, "not") &&
           !word_present(n, "dont") && !word_present(n, "never") && !strstr(n, "don t");
}

bool m31_router_ask_media_choice(const char *text, uint64_t now_ms, m31_route_t *out)
{
    char n[512];
    if (!out || !can_ask_acoustic_media(text, n, sizeof(n))) return false;
    /* A weaker acoustic match needs a recognizable request fragment. */
    if (!starts_with(n, "play ") && !starts_with(n, "lay ") && !starts_with(n, "tell ") &&
        !word_present(n, "music") && !word_present(n, "song") && !word_present(n, "story")) return false;
    set_pending(PEND_MEDIA_CHOICE, 0, 0, 0, 0, now_ms);
    memset(out, 0, sizeof(*out));
    out->action = M31_ACT_CONFIRM;
    copy(out->speak, sizeof(out->speak), M31_MEDIA_CHOICE_TEXT);
    out->decision = "media.acoustic_choice";
    return true;
}

bool m31_router_offer_acoustic_media(uint8_t kind, const char *text, uint64_t now_ms, m31_route_t *out)
{
    char n[512];
    if (!out || (kind != M31_KIND_MUSIC && kind != M31_KIND_STORY) ||
        !can_ask_acoustic_media(text, n, sizeof(n))) return false;
    m31_media_entry_t entry;
    const bool music = kind == M31_KIND_MUSIC;
    if (!(music ? next_music(&entry) : m31_media_find(M31_KIND_STORY, 1, &entry))) return false;
    set_pending(PEND_ACOUSTIC_MEDIA, kind, entry.number, 0, 1, now_ms);
    memset(out, 0, sizeof(*out));
    speak_media_confirm(&entry, true, out);
    out->decision = music ? "media.acoustic_music_confirmation" : "media.acoustic_story_confirmation";
    return true;
}

bool m31_router_offer_acoustic_media_rescued(uint8_t kind, uint64_t now_ms, m31_route_t *out)
{
    if (!out || (kind != M31_KIND_MUSIC && kind != M31_KIND_STORY) ||
        g_pending.kind != PEND_NONE) return false;
    m31_media_entry_t entry;
    const bool music = kind == M31_KIND_MUSIC;
    if (!(music ? next_music(&entry) : m31_media_find(M31_KIND_STORY, 1, &entry))) return false;
    set_pending(PEND_ACOUSTIC_MEDIA, kind, entry.number, 0, 1, now_ms);
    memset(out, 0, sizeof(*out));
    speak_media_confirm(&entry, true, out);
    out->decision = music ? "media.b3_music_confirmation" : "media.b3_story_confirmation";
    return true;
}

bool m31_router_offer_acoustic_title(uint8_t kind, uint16_t number, uint64_t now_ms, m31_route_t *out)
{
    if (!out || g_pending.kind != PEND_NONE) return false;
    m31_media_entry_t e;
    if (!m31_media_find(kind, number, &e)) return false;
    set_pending(PEND_ACOUSTIC_MEDIA, kind, e.number, 0, 1, now_ms);
    memset(out, 0, sizeof(*out));
    out->action = M31_ACT_SPEAK;
    speak_media_confirm(&e, true, out);
    out->decision = "media.b3_title_confirmation";
    return true;
}

bool m31_router_offer_acoustic_author(const char *author, uint64_t now_ms, m31_route_t *out)
{
    if (!out || !author || !*author || g_pending.kind != PEND_NONE) return false;
    const size_t stories = m31_media_author_pick(M31_KIND_STORY, author, 0, NULL);
    const size_t tracks = m31_media_author_pick(M31_KIND_MUSIC, author, 0, NULL);
    if ((!stories && !tracks) || (stories && tracks)) return false;
    const uint8_t kind = stories ? M31_KIND_STORY : M31_KIND_MUSIC;
    m31_media_entry_t first;
    if (!m31_media_author_pick(kind, author, 0, &first)) return false;
    set_pending(PEND_AUTHOR, kind, 0, 0, 0, now_ms);
    g_pending.author = first.author;
    memset(out, 0, sizeof(*out));
    out->action = M31_ACT_CONFIRM;
    copy(out->speak, sizeof(out->speak), M31_AUTHOR_CHOICE_TEXT);
    out->decision = "media.b3_author_choice";
    return true;
}

static const char *selection_field(const char *text)
{
    static const char *const prefixes[] = {
        "play me ", "play ", "listen to ", "hear ", "tell me ", "tell ", "read ", "number ",
    };
    for (size_t i = 0; i < sizeof(prefixes) / sizeof(prefixes[0]); ++i) {
        if (starts_with(text, prefixes[i])) return text + strlen(prefixes[i]);
    }
    return text;
}

static bool wants_random(const char *text)
{
    return !strcmp(text, "random") || !strcmp(text, "random one") || !strcmp(text, "one at random") ||
           !strcmp(text, "a random one") || !strcmp(text, "any") || !strcmp(text, "anything") ||
           !strcmp(text, "anything by them") || !strcmp(text, "surprise me");
}

static bool pick_random_author(uint8_t kind, const char *author, m31_route_t *out)
{
    const size_t count = m31_media_author_pick(kind, author, 0, NULL);
    if (!count) return false;
    m31_media_entry_t entry;
    const size_t selected = (size_t)((uint64_t)esp_timer_get_time() % count);
    m31_media_author_pick(kind, author, selected, &entry);
    return play_entry_as(&entry, "media.author_random", out);
}

static bool select_in_catalog(uint8_t kind, const char *text, const char *author,
                              uint64_t now_ms, m31_route_t *out)
{
    const char *field = selection_field(text);
    if (starts_with(field, "number ")) field += 7;
    m31_media_entry_t entry;
    bool repaired = false;
    const int number = m31_media_parse_complete_number(field, &repaired);
    if (number && m31_media_find(kind, (uint16_t)number, &entry) &&
        (!author || m31_media_matches_author(&entry, author))) {
        if (!repaired) return play_entry_as(&entry, "media.context_number", out);
        set_pending(PEND_ACOUSTIC_MEDIA, kind, entry.number, 0, 1, now_ms);
        return speak_media_confirm(&entry, true, out);
    }
    if (m31_media_find_exact_name(kind, field, author, &entry)) {
        return play_entry_as(&entry, "media.context_title", out);
    }
    return false;
}

static int complete_media_number(const char *n, bool *repaired)
{
    static const char *const nouns[] = {"track", "song", "music", "story", "bgm"};
    const char *field = selection_field(n);
    if (starts_with(field, "the ")) field += 4;
    for (size_t i = 0; i < sizeof(nouns) / sizeof(nouns[0]); ++i) {
        const size_t length = strlen(nouns[i]), total = strlen(field);
        if (total > length && !strncmp(field, nouns[i], length) && field[length] == ' ') {
            const char *value = field + length + 1;
            if (starts_with(value, "number ") || starts_with(value, "nunber ")) value += 7;
            else if (starts_with(value, "numb ")) value += 5;
            return m31_media_parse_complete_number(value, repaired);
        }
        if (total > length + 1 && field[total - length - 1] == ' ' &&
            !strcmp(field + total - length, nouns[i])) {
            char value[128];
            const size_t cutoff = total - length - 1;
            if (cutoff >= sizeof(value)) return 0;
            memcpy(value, field, cutoff);
            value[cutoff] = 0;
            return m31_media_parse_complete_number(value, repaired);
        }
    }
    return 0;
}

/* ---- Number-only rescue -------------------------------------------------
 * ASR drops the media noun often enough that "play song number ninety one"
 * arrives as "ray numb ninety one": play/song are gone, so the media branch is
 * never entered and the turn lands in fallback.unclear. When no confirmation
 * is pending and the text carries no media word at all, a complete English
 * number that ends the utterance still selects an item. The transcription is
 * untrusted, so the pick is always read back before it plays. */

static bool rescue_number_blocked(const char *n)
{
    if (is_question(n)) return true;
    if (has_light_word(n)) return true;
    if (word_present(n, "not") || word_present(n, "never") ||
        word_present(n, "dont") || strstr(n, "don t")) return true;
    /* Dates, ages, clock times and arithmetic are ordinary talk, not a request. */
    static const char *const blocked[] = {
        "january", "february", "march", "april", "may", "june", "july", "august",
        "september", "october", "november", "december", "monday", "tuesday",
        "wednesday", "thursday", "friday", "saturday", "sunday", "date", "birthday",
        "years old", "year old", "oclock", "o clock", "plus", "minus", "equals",
        "count to",
    };
    for (size_t i = 0; i < sizeof(blocked) / sizeof(blocked[0]); ++i) {
        if (word_present(n, blocked[i])) return true;
    }
    return false;
}

/* Require a whole number field, with a number marker if there is a prefix. */
static bool rescue_number_tail(const char *n, int *number)
{
    const char *field = n;
    for (const char *p = n; *p; ++p) {
        if (p != n && p[-1] != ' ') continue;
        if (starts_with(p, "number ") || starts_with(p, "nunber ") || starts_with(p, "numb ")) {
            field = p + (starts_with(p, "numb ") ? 5 : 7);
            break;
        }
    }
    *number = m31_media_parse_complete_number(field, NULL);
    return *number > 0;
}

static bool rescue_media_number(const char *n, uint64_t now_ms, m31_route_t *out)
{
    if (!n || !n[0] || rescue_number_blocked(n)) return false;
    int number = 0;
    if (!rescue_number_tail(n, &number)) return false;
    const bool story = strstr(n, "story") || strstr(n, "stories") ||
                       word_present(n, "read") || word_present(n, "tell");
    const uint8_t kind = story ? M31_KIND_STORY : M31_KIND_MUSIC;
    if (number > (story ? 1500 : 150)) {
        out->action = M31_ACT_SPEAK;
        out->has_media = false;
        copy(out->speak, sizeof(out->speak),
             "That is outside my small library. You can choose a story instead.");
        out->decision = "media.number_out_of_range";
        return true;
    }
    m31_media_entry_t entry;
    if (!m31_media_find(kind, (uint16_t)number, &entry)) return false;
    set_pending(PEND_MEDIA, kind, entry.number, 0, 1, now_ms);
    speak_media_confirm(&entry, true, out);
    out->decision = "media.number_rescue";
    return true;
}

static bool try_author_request(const char *n, uint64_t now_ms, m31_route_t *out)
{
    if (word_present(n, "not") || word_present(n, "never") || word_present(n, "dont")) return false;
    const char *field = selection_field(n);
    const bool framed = field != n;
    const bool story = starts_with(n, "tell ") || starts_with(n, "read ") ||
                       word_present(field, "story") || word_present(field, "stories");
    const bool music = word_present(field, "music") || word_present(field, "song") ||
                       word_present(field, "songs") || word_present(field, "tracks");
    const char *by = strstr(field, " by ");
    const char *author = by ? by + 4 : field;
    if (starts_with(author, "by ")) author += 3;
    if (!*author || strlen(author) >= 128) return false;
    bool random = false;
    if (by) {
        char qualifier[192];
        const size_t length = (size_t)(by - field);
        if (length >= sizeof(qualifier)) return false;
        memcpy(qualifier, field, length);
        qualifier[length] = 0;
        random = word_present(qualifier, "random") || wants_random(qualifier);
        const char *title = qualifier;
        if (starts_with(title, "the song ")) title += 9;
        if (starts_with(title, "the story ")) title += 10;
        m31_media_entry_t entry;
        if ((story || !music) && m31_media_find_exact_name(M31_KIND_STORY, title, author, &entry)) {
            return play_entry_as(&entry, "media.title_author", out);
        }
        if ((music || !story) && m31_media_find_exact_name(M31_KIND_MUSIC, title, author, &entry)) {
            return play_entry_as(&entry, "media.title_author", out);
        }
        static const char *const generic[] = {
            "music", "some music", "song", "songs", "a song", "track", "a track",
            "story", "stories", "a story", "something", "anything",
            "random", "random song", "a random song", "random story", "a random story",
            "one at random",
        };
        bool generic_request = false;
        for (size_t i = 0; i < sizeof(generic) / sizeof(generic[0]); ++i) {
            if (!strcmp(qualifier, generic[i])) generic_request = true;
        }
        if (!generic_request) return false;
    } else if (!framed && !starts_with(n, "by ") && !strchr(n, ' ')) {
        /* Short single words can be ordinary dialogue. Exact creator matching
         * below is still allowed for known names like Aesop, Oasis and Prince. */
        if (strlen(n) < 2) return false;
    }
    const size_t stories = music ? 0 : m31_media_author_pick(M31_KIND_STORY, author, 0, NULL);
    const size_t tracks = story ? 0 : m31_media_author_pick(M31_KIND_MUSIC, author, 0, NULL);
    if ((!stories && !tracks) || (stories && tracks)) return false;
    const uint8_t kind = stories ? M31_KIND_STORY : M31_KIND_MUSIC;
    if (random) return pick_random_author(kind, author, out);
    m31_media_entry_t first;
    const size_t count = m31_media_author_pick(kind, author, 0, &first);
    if (count == 1) return play_entry_as(&first, "media.author_only", out);
    set_pending(PEND_AUTHOR, kind, 0, 0, 0, now_ms);
    g_pending.author = first.author;
    out->action = M31_ACT_CONFIRM;
    copy(out->speak, sizeof(out->speak), M31_AUTHOR_CHOICE_TEXT);
    out->decision = "media.author_choice";
    return true;
}
#endif

static bool m31_router_handle_impl(const char *text, uint64_t now_ms, m31_route_t *out)
{
    if (!text || !out) return false;
    memset(out, 0, sizeof(*out));
    out->action = M31_ACT_NONE;
    for (const unsigned char *at = (const unsigned char *)text; *at; ++at) {
        if (*at >= 128) {
            out->decision = "background.language";
            return true;
        }
    }
    char n[512];
    m31_media_normalize(text, n, sizeof(n));
    if (!n[0]) return false;
    /* A leading greeting is a salutation when an instruction follows it. */
    if (strncmp(n, "hello buddy ", 12) == 0 && n[12]) {
        memmove(n, n + 12, strlen(n + 12) + 1);
    } else if (strcmp(n, "hello buddy") != 0 && strncmp(n, "hello ", 6) == 0 && n[6]) {
        memmove(n, n + 6, strlen(n + 6) + 1);
    }
    /* "read light" is a common ASR spelling of "red light"; keep real
       titles such as "read The Blue Light" untouched. */
    if (starts_with(n, "read light")) replace_word(n, "read", "red");
    if (starts_with(n, "could you ") || starts_with(n, "can you ")) {
        const size_t count = starts_with(n, "could you ") ? 10 : 8;
        if (starts_with(n + count, "play ") || starts_with(n + count, "read ") ||
            starts_with(n + count, "tell ")) memmove(n, n + count, strlen(n + count) + 1);
    }
    if (starts_with(n, "let me hear ")) {
        memmove(n + 5, n + 12, strlen(n + 12) + 1);
        memcpy(n, "play ", 5);
    }
    size_t nlen = strlen(n);
    if (nlen > 7 && !strcmp(n + nlen - 7, " please")) {
        nlen -= 7;
        n[nlen] = 0;
    }
    if (starts_with(n, "something by ") && nlen > 14 && !strcmp(n + nlen - 14, " would be nice"))
        n[nlen - 14] = 0;
    /* Reported speech must be classified before pending media or device actions. */
    if (strstr(n, " said ") || strstr(n, " says ") || starts_with(n, "the word ") ||
        starts_with(n, "what does ")) {
        const bool social_report = strstr(n, "good job") || strstr(n, "well done") ||
                                   strstr(n, "proud of") || strstr(n, "called me");
        if (!social_report && (word_present(n, "play") || word_present(n, "stop") ||
            word_present(n, "continue") || word_present(n, "goodbye") || has_light_word(n))) {
            clear_pending();
            out->action = M31_ACT_SPEAK;
            copy(out->speak, sizeof(out->speak), "You are telling me what someone said. What would you like to do?");
            out->decision = "boundary.quoted";
            return true;
        }
    }
    if (starts_with(n, "no ") && (strstr(n, " play ") || strstr(n, " read "))) {
        const char *request = strstr(n, " play ");
        if (!request) request = strstr(n, " read ");
        memmove(n, request + 1, strlen(request + 1) + 1);
        clear_pending();
    }
    if (starts_with(n, "i do not want ") || starts_with(n, "i don t want ")) {
        const char *wanted = strstr(n, " i want ");
        if (wanted) {
            wanted += 8;
            if (!strcmp(wanted, "music") || !strcmp(wanted, "a song"))
                copy(n, sizeof(n), "play some music");
            else if (!strcmp(wanted, "a story"))
                copy(n, sizeof(n), "play a story");
        }
    }
    char req[1024];
    repair_request(n, req, sizeof(req));

#ifdef M31_MEDIA_CANDIDATE
    /* Number rescue must never disturb a confirmation that is already open. */
    const bool pending_at_entry = g_pending.kind != PEND_NONE;
#endif
    if (g_pending.kind != PEND_NONE && now_ms - g_pending.at_ms > PENDING_MS) clear_pending();

    if (g_pending.kind != PEND_NONE) {
        if (g_pending.kind == PEND_MEDIA && g_pending.candidate_count == 2) {
            const bool first = !strcmp(n, "first") || !strcmp(n, "the first") || !strcmp(n, "first one") || !strcmp(n, "the first one");
            const bool second = !strcmp(n, "second") || !strcmp(n, "the second") || !strcmp(n, "second one") || !strcmp(n, "the second one");
            if (first || second) {
                m31_media_entry_t entry;
                if (m31_media_find(g_pending.media_kind, g_pending.candidates[second ? 1 : 0], &entry)) {
                    clear_pending();
                    return play_entry_as(&entry, "media.confirmed", out);
                }
            }
            if (yes(n)) {
                out->action = M31_ACT_SPEAK;
                copy(out->speak, sizeof(out->speak), "Please say first or second.");
                out->decision = "media.choice_needed";
                return true;
            }
        }
#ifdef M31_MEDIA_CANDIDATE
        if (g_pending.kind == PEND_AUTHOR) {
            if (no(n)) return m31_router_confirm_no(now_ms, out);
            const uint8_t kind = g_pending.media_kind;
            const char *author = g_pending.author;
            if (wants_random(selection_field(n))) {
                clear_pending();
                return pick_random_author(kind, author, out);
            }
            if (select_in_catalog(kind, n, author, now_ms, out)) {
                if (out->has_media) clear_pending();
                return true;
            }
        } else if (g_pending.kind == PEND_MEDIA_CHOICE) {
            clear_pending();
            if (!strcmp(n, "music") || !strcmp(n, "music please") ||
                !strcmp(n, "a song") || !strcmp(n, "song")) {
                if (offer_music(out)) return true;
            } else if (!strcmp(n, "story") || !strcmp(n, "story please") || !strcmp(n, "a story")) {
                m31_media_entry_t entry;
                if (m31_media_find(M31_KIND_STORY, 1, &entry)) {
                    return play_entry_as(&entry, "media.choice_story", out);
                }
            }
            if (no(n)) return m31_router_confirm_no(now_ms, out);
        } else
#endif
        if (g_pending.kind == PEND_ACOUSTIC_MEDIA) {
            if (no(n)) return m31_router_confirm_no(now_ms, out);
            if (yes(n)) {
                return m31_router_confirm_yes(now_ms, out);
            }
#ifdef M31_MEDIA_CANDIDATE
            if (select_in_catalog(g_pending.media_kind, n, NULL, now_ms, out)) {
                if (out->has_media) clear_pending();
                return true;
            }
#endif
        } else if (yes(n)) {
            return m31_router_confirm_yes(now_ms, out);
        }
        if (no(n)) return m31_router_confirm_no(now_ms, out);
        clear_pending();
    }

    if (m31_guess_handle(n, now_ms, out->speak, sizeof(out->speak))) {
        out->action = M31_ACT_SPEAK;
        out->decision = "game.guess";
        m31_holiday_clear();
        m31_companion_clear();
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }

    /* "I don't want a story, I just want to talk" must reach the companion entry,
       not the blanket negation guard below. */
    if ((starts_with(n, "i do not want ") || starts_with(n, "i don t want ")) &&
        (strstr(n, "want to talk") || strstr(n, "just want to talk"))) {
        if (m31_companion_reply(n, now_ms, out->speak, sizeof(out->speak))) {
            out->action = M31_ACT_SPEAK;
            out->decision = "companion.emotion";
            m31_content_clear();
            m31_knowledge_clear();
            return true;
        }
    }

    const bool negated_control =
        (strstr(n, "do not") || strstr(n, "don t") || strstr(n, "dont") ||
         strstr(n, "doesn t") || strstr(n, "never")) &&
        (strstr(n, "read") || strstr(n, "play") || strstr(n, "story") ||
         strstr(n, "song") || strstr(n, "music") || strstr(n, "stop") ||
         strstr(n, "continue") || strstr(n, "pause"));
    if (strncmp(n, "do not ", 7) == 0 || strncmp(n, "don't ", 6) == 0 ||
        strncmp(n, "don t ", 6) == 0 || strncmp(n, "dont ", 5) == 0 ||
        strncmp(n, "doesn t ", 8) == 0 || strncmp(n, "never ", 6) == 0 ||
        negated_control) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), "Okay.");
        out->decision = "boundary.negation";
        return true;
    }

#ifdef M31_MEDIA_CANDIDATE
    if (strstr(n, " by ") && try_author_request(n, now_ms, out)) return true;
#endif
    if (strcmp(n, "hello") == 0 || strcmp(n, "hello buddy") == 0 ||
        ((starts_with(n, "hi buddy ") || starts_with(n, "hey buddy ")) &&
         (strstr(n, "good to see you") || strstr(n, "nice to see you"))) ||
        strcmp(n, "hi") == 0 || strcmp(n, "hey") == 0 ||
        strcmp(n, "hallo") == 0 || strcmp(n, "helo") == 0) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_HELLO);
        out->decision = "social.greeting";
        return true;
    }
    if (strstr(n, "what can you do") || strstr(n, "can you help") || strstr(n, "help me") ||
        ((starts_with(n, "what ") || starts_with(n, "which ")) &&
         strstr(n, "can you do") && (strstr(n, "things") || strstr(n, "activities"))) ||
        strstr(n, "what do you do") || strcmp(n, "or can you do") == 0) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_CAPS);
        out->decision = "social.capabilities";
        return true;
    }
    if (strstr(n, "thank") && !no(n) && !word_present(n, "stop")) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_WELCOME);
        out->decision = "social.thanks";
        m31_content_clear();
        m31_knowledge_clear();
        return true;
    }
    if (m31_router_play_control(n, NULL) == M31_PLAY_CONTROL_CLOSE) {
        out->action = M31_ACT_STOP;
        copy(out->speak, sizeof(out->speak), FIXED_GOODBYE);
        out->decision = "control.sleep";
        m31_holiday_clear();
        m31_companion_clear();
        m31_content_clear();
        m31_knowledge_clear();
        clear_pending();
        return true;
    }
    if ((starts_with(n, "i ") || starts_with(n, "the halloween ")) &&
        (word_present(n, "christmas") || word_present(n, "halloween")) &&
        (strstr(n, "miss") || strstr(n, "scare") || strstr(n, "wait") || strstr(n, "days away")) &&
        m31_holiday_start(n, out->speak, sizeof(out->speak))) {
        m31_companion_clear();
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = m31_holiday_decision();
        return true;
    }
    if (m31_content_social_reply(n, now_ms, out->speak, sizeof(out->speak))) {
        m31_holiday_clear();
        m31_companion_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = m31_content_decision();
        return true;
    }
    if (!m31_holiday_active() &&
        m31_companion_reply(n, now_ms, out->speak, sizeof(out->speak))) {
        out->action = M31_ACT_SPEAK;
        out->decision = "companion.emotion";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    if ((starts_with(n, "i do not want ") || starts_with(n, "i don t want ")) &&
        (word_present(n, "story") || word_present(n, "music") || word_present(n, "song"))) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), "Okay. We can just talk. What is on your mind?");
        out->decision = "boundary.negation";
        return true;
    }
    if (m31_router_play_control(n, NULL) == M31_PLAY_CONTROL_PAUSE) {
        m31_content_clear();
        m31_knowledge_clear();
        clear_pending();
        const char *stop_holiday = m31_holiday_name();
        if (m31_holiday_active() && m31_holiday_handle(req, out->speak, sizeof(out->speak))) {
            out->action = M31_ACT_SPEAK;
            const char *d = m31_holiday_decision();
            out->decision = d[0] ? d : (stop_holiday[0] ? stop_holiday : "holiday");
            return true;
        }
        out->action = M31_ACT_STOP;
        copy(out->speak, sizeof(out->speak), FIXED_STOPPING);
        out->decision = "control.stop";
        m31_holiday_clear();
        m31_companion_clear();
        m31_qa_clear();
        return true;
    }

    if ((strstr(req, "play") || strstr(req, "start")) &&
        (strstr(req, "riddle") || strstr(req, "game"))) {
        if (strcmp(req, n) != 0 || strstr(n, "las") || strstr(n, "playaer")) {
            set_pending(PEND_RIDDLE, 0, 0, 0, 0, now_ms);
            out->action = M31_ACT_SPEAK;
            copy(out->speak, sizeof(out->speak), FIXED_RIDDLE_Q);
            out->decision = "expansion.narrow_confirm";
            return true;
        }
        char intro[768];
        if (m31_holiday_start(req, intro, sizeof intro)) {
            m31_content_clear();
            m31_knowledge_clear();
            out->action = M31_ACT_SPEAK;
            copy(out->speak, sizeof(out->speak), intro);
            out->decision = m31_holiday_decision();
            return true;
        }
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_RIDDLE_START);
        out->decision = "expansion.game.start";
        return true;
    }

    if (strstr(n, "twelve") && strstr(n, "days") &&
        (strstr(n, "taseness") || strstr(n, "tayness") || strncmp(n, "would ", 6) == 0)) {
        set_pending(PEND_QA, 0, 0, 0, 0, now_ms);
        out->action = M31_ACT_SPEAK;
#ifdef M31_MEDIA_CANDIDATE
        copy(out->speak, sizeof(out->speak), M31_TWELVE_DAYS_CONFIRM_TEXT);
#else
        copy(out->speak, sizeof(out->speak), FIXED_YESNO);
#endif
        out->decision = "holiday.narrow_confirm";
        return true;
    }

#ifdef M31_MEDIA_CANDIDATE
    if (!strstr(n, " by ") && try_author_request(n, now_ms, out)) return true;
    /* Whole registered names get the PC's exact-title precedence. */
    if (!is_question(n) && !word_present(n, "not") && !word_present(n, "never")) {
        m31_media_entry_t title;
        const char *exact = n;
        bool framed_title = false;
        uint8_t only = 0;
        if (starts_with(n, "play the song ")) { exact = n + 14; only = M31_KIND_MUSIC; framed_title = true; }
        if (starts_with(n, "read the story ")) { exact = n + 15; only = M31_KIND_STORY; framed_title = true; }
        if (!framed_title) {
            exact = selection_field(n);
            if (starts_with(n, "read ") || starts_with(n, "tell ")) {
                framed_title = true;
                only = M31_KIND_STORY;
            }
        }
        if ((!framed_title || only == M31_KIND_MUSIC) &&
            m31_media_find_exact_name(M31_KIND_MUSIC, exact, NULL, &title)) return play_entry_as(&title, "media.exact", out);
        if ((!framed_title || only == M31_KIND_STORY) &&
            m31_media_find_exact_name(M31_KIND_STORY, exact, NULL, &title)) return play_entry_as(&title, "media.exact", out);
    }
#endif
    const bool general_followup = !strcmp(n, "tell me more") || !strcmp(n, "more please") ||
                                  !strcmp(n, "another fact") || !strcmp(n, "and why");
    if (general_followup && m31_holiday_active() &&
        m31_holiday_handle(req, out->speak, sizeof(out->speak))) {
        out->action = M31_ACT_SPEAK;
        out->decision = m31_holiday_decision();
        return true;
    }
    if (general_followup && m31_knowledge_reply(n, now_ms, out->speak, sizeof(out->speak))) {
        m31_content_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = "knowledge.local_topic";
        return true;
    }
    if (general_followup && m31_qa_more(now_ms, out->speak, sizeof(out->speak))) {
        m31_content_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = m31_qa_decision();
        return true;
    }
    if (m31_qa_reply(n, now_ms, out->speak, sizeof(out->speak))) {
        m31_holiday_clear();
        m31_companion_clear();
        m31_content_clear();
        m31_knowledge_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = m31_qa_decision();
        return true;
    }
    if (strstr(n, "make up a story") || strstr(n, "make up story")) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak),
             "I cannot make up a new story. I can read a story we have. Would you like that?");
        out->decision = "story.boundary";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    if (starts_with(n, "i wish ")) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak),
             "That is a fun wish. What would your perfect day look like?");
        out->decision = "companion.wish";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    if ((strstr(n, "smells like") || strstr(n, "tastes like") || strstr(n, "feels like")) &&
        !starts_with(n, "what ") && !starts_with(n, "how ") && !starts_with(n, "why ")) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak),
             "That sounds interesting. What does it remind you of?");
        out->decision = "companion.senses";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    if (starts_with(n, "do you think ")) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), "I am not sure. What do you think?");
        out->decision = "companion.imagine";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    if (starts_with(n, "can i tell you ")) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), "Yes. I am listening. What happened?");
        out->decision = "companion.share";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    const bool shareish = (starts_with(n, "i ") || starts_with(n, "my ") ||
                           starts_with(n, "we ") || starts_with(n, "the ") ||
                           starts_with(n, "today ")) &&
                          !starts_with(n, "i need ") && !starts_with(n, "i do not ") &&
                          !starts_with(n, "i don t ") && !strstr(n, "story") &&
                          !strstr(n, "song") && !strstr(n, "music") && !strstr(n, "play") &&
                          !strstr(n, "stop") && !strstr(n, "read") && !strstr(n, "light") &&
                          !strstr(n, "continue") && !strstr(n, "pause") &&
                          !strstr(n, "christmas") && !strstr(n, "halloween");
    if (shareish) {
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), "That sounds important. What happened next?");
        out->decision = "companion.share";
        m31_content_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        return true;
    }
    if (m31_content_science_reply(n, now_ms, out->speak, sizeof(out->speak))) {
        m31_holiday_clear();
        m31_companion_clear();
        m31_knowledge_clear();
        m31_qa_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = m31_content_decision();
        return true;
    }
    if (m31_knowledge_reply(n, now_ms, out->speak, sizeof(out->speak))) {
        m31_content_clear();
        m31_holiday_clear();
        m31_companion_clear();
        m31_qa_clear();
        out->action = M31_ACT_SPEAK;
        out->decision = "knowledge.local_topic";
        return true;
    }
    bool wants_story = strstr(req, "story") || strstr(req, "read") || strstr(req, "tell");
    bool wants_music = strstr(req, "song") || strstr(req, "music") || strstr(req, "track");
    bool media_action = strstr(req, "play") || wants_story || wants_music;

    if (m31_router_play_control(req, NULL) == M31_PLAY_CONTROL_RESUME) {
        out->decision = "media.nothing_to_continue";
        return true;
    }

    if (strcmp(req, "again") == 0 || strstr(req, "play again") || strstr(req, "one more time")) {
        if (m31_router_repeat_last(out)) { out->decision = "media.repeat"; return true; }
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_AGAIN);
        out->decision = "media.repeat_failed";
        return true;
    }

    if (media_action) {
        const bool generic_story =
            !strcmp(n, "play story") || !strcmp(n, "play a story") ||
            !strcmp(n, "tell me a story") || !strcmp(n, "player story") ||
            !strcmp(n, "lay story") || !strcmp(n, "tell me a christmas story") ||
            !strcmp(n, "tell me of pruismas stoy") ||
            !strcmp(n, "tell me a crestm my story");
        if (generic_story && offer_first_story(now_ms, out)) return true;
        if (strstr(req, "christmas music")) {
            m31_media_entry_t e;
            if (m31_media_find_name(M31_KIND_MUSIC, "White Christmas", &e, NULL)) {
                return play_entry(&e, out);
            }
        }
        bool number_repaired = false;
#ifdef M31_MEDIA_CANDIDATE
        int number = complete_media_number(req, &number_repaired);
        const bool numbered = word_present(req, "number") || word_present(req, "numb") ||
                              word_present(req, "nunber");
        if (!number && numbered && rescue_number_tail(req, &number)) number_repaired = true;
        if (!number && !numbered) number = m31_media_parse_number(req);
#else
        int number = m31_media_parse_number(req);
#endif
        uint8_t kind = wants_story ? M31_KIND_STORY : M31_KIND_MUSIC;
        if (number > 0) {
            uint16_t max = kind == M31_KIND_STORY ? 1500 : 150;
            if (strstr(n, "handdre") && (number % 100) == 15 && !wants_story) {
                m31_media_entry_t a, b;
                if (m31_media_find(kind, 115, &a) && m31_media_find(kind, 150, &b)) {
                    set_pending(PEND_MEDIA, kind, 115, 150, 2, now_ms);
                    out->action = M31_ACT_SPEAK;
                    out->speak[0] = 0;
                    append(out->speak, sizeof(out->speak), a.call_name);
                    append(out->speak, sizeof(out->speak), FIXED_FIRST);
                    append(out->speak, sizeof(out->speak), b.call_name);
                    append(out->speak, sizeof(out->speak), FIXED_SECOND);
                    append(out->speak, sizeof(out->speak), "Please say first or second.");
                    out->decision = "media.number_confirmation";
                    return true;
                }
            }
            if (number > max) {
                out->action = M31_ACT_SPEAK;
                copy(out->speak, sizeof(out->speak), "That is outside my small library. You can choose a story instead.");
                out->decision = "media.number_out_of_range";
                return true;
            }
            m31_media_entry_t e;
            if (m31_media_find(kind, (uint16_t)number, &e)) {
                /* Always read the pick back with its title.  The exact-number
                   path used to start audio silently, so the same request felt
                   confirmed when ASR damaged the number and unconfirmed when
                   it did not. */
                set_pending(PEND_MEDIA, kind, (uint16_t)number, 0, 1, now_ms);
                return speak_media_confirm(&e, true, out);
            }
        }
        const char *name = NULL;
        if (strstr(req, "story")) name = strstr(req, "story") + 5;
        else if (strstr(req, "song")) name = strstr(req, "song") + 4;
        else if (strstr(req, "music")) name = strstr(req, "music") + 5;
        else if (strstr(req, "play")) name = strstr(req, "play") + 4;
        else if (strstr(req, "read")) name = strstr(req, "read") + 4;
        else if (strstr(req, "tell")) name = strstr(req, "tell") + 4;
        while (name && *name == ' ') ++name;
        if (wants_story && (!name || !*name) && offer_first_story(now_ms, out)) return true;
        if (wants_music && (!name || !*name) && is_generic_music_request(n) && offer_music(out)) return true;
        if (name && *name && (offer_ranked_media(kind, name, now_ms, out) ||
            (!wants_story && !wants_music && offer_ranked_media(M31_KIND_STORY, name, now_ms, out)))) return true;
        if (wants_story && name && starts_with(name, "about ")) {
            const char *topic = strrchr(name, ' ');
            if (topic && strlen(topic + 1) >= 5 &&
                offer_ranked_media(M31_KIND_STORY, topic + 1, now_ms, out)) return true;
        }
        out->action = M31_ACT_SPEAK;
        copy(out->speak, sizeof(out->speak), FIXED_AGAIN);
        out->decision = "fallback.unclear";
        return true;
    }

#ifdef M31_MEDIA_CANDIDATE
    /* The media noun survived only in the user's head; the number did not. */
    if (!media_action && !pending_at_entry && rescue_media_number(n, now_ms, out)) return true;
#endif

    m31_light_cmd_t light_cmd;
    if (m31_router_play_control(n, &light_cmd) == M31_PLAY_CONTROL_LIGHT) {
        m31_content_clear();
        m31_knowledge_clear();
        m31_companion_clear();
        out->action = M31_ACT_LIGHT;
        out->has_media = false;
        out->light = light_cmd;
        out->speak[0] = 0;
        out->decision = "light.command";
        return true;
    }

    if (m31_holiday_active()) {
        bool switch_cue = (strstr(req, "halloween") && (strstr(req, "scare") || strstr(req, "loud") || strstr(req, "sound"))) ||
                          ((strstr(req, "miss") || strstr(req, "sad")) &&
                           (strstr(req, "dad") || strstr(req, "mom") || strstr(req, "christmas")));
        if (switch_cue && m31_holiday_start(req, out->speak, sizeof(out->speak))) {
            out->action = M31_ACT_SPEAK;
            out->decision = m31_holiday_decision();
            return true;
        }
        const char *active_holiday = m31_holiday_name();
        if (m31_holiday_handle(req, out->speak, sizeof(out->speak))) {
            out->action = M31_ACT_SPEAK;
            const char *d = m31_holiday_decision();
            out->decision = d[0] ? d : (active_holiday[0] ? active_holiday : "holiday");
            return true;
        }
    }

    if (strstr(req, "christmas") || strstr(req, "halloween") || strstr(req, "holiday")) {
        if (m31_holiday_start(req, out->speak, sizeof(out->speak))) {
            m31_content_clear();
            out->action = M31_ACT_SPEAK;
            out->decision = m31_holiday_decision();
            return true;
        }
    }

    if (is_question(req)) {
        if (m31_holiday_qa(req, out->speak, sizeof(out->speak))) {
            out->action = M31_ACT_SPEAK;
            out->decision = m31_holiday_decision();
            return true;
        }
    }

    if (m31_holiday_start(req, out->speak, sizeof(out->speak))) {
        out->action = M31_ACT_SPEAK;
        out->decision = m31_holiday_decision();
        return true;
    }

    if (strstr(n, "what were we talking about") || strstr(n, "what did we talk about") ||
        strstr(n, "what are we talking about")) {
        out->action = M31_ACT_SPEAK;
        if (m31_session_active(now_ms)) {
            snprintf(out->speak, sizeof(out->speak), "We were talking about %s.",
                     m31_session_label());
        } else {
            copy(out->speak, sizeof(out->speak),
                 "We have not talked about much yet. You can ask me a question.");
        }
        out->decision = "session.recall";
        return true;
    }

    out->action = M31_ACT_SPEAK;
    if (is_question(req)) {
        copy(out->speak, sizeof(out->speak), FIXED_KNOWLEDGE);
        out->decision = "fallback.knowledge";
    } else if (m31_session_active(now_ms) && m31_session_turns() >= 1) {
        copy(out->speak, sizeof(out->speak),
             "We were talking about that. You can ask me more, or choose a story or a song.");
        out->decision = "fallback.session";
    } else {
        copy(out->speak, sizeof(out->speak), FIXED_AGAIN);
        out->decision = "fallback.unclear";
    }
    return true;
}

bool m31_router_handle(const char *text, uint64_t now_ms, m31_route_t *out)
{
    bool ok = m31_router_handle_impl(text, now_ms, out);
    if (!ok) return false;
    if (out->action == M31_ACT_STOP) {
        m31_session_clear();
    } else if ((out->action == M31_ACT_SPEAK || out->action == M31_ACT_PLAY) &&
               out->decision && out->decision[0]) {
        m31_session_note(out->decision, now_ms);
    }
    return true;
}
