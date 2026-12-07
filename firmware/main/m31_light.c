#include "m31_light.h"

#include <math.h>
#include <string.h>

#include "driver/rmt_encoder.h"
#include "driver/rmt_tx.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

static const char *TAG = "m31_light";

typedef struct {
    uint8_t r, g, b;
} rgb_t;

typedef struct {
    uint8_t type;                 /* 0 = command, 1 = media event, 2 = dialogue phase */
    m31_light_cmd_t cmd;
    uint8_t media;
    uint8_t event;
} msg_t;

static QueueHandle_t g_q;
static rmt_channel_handle_t g_chan;
static rmt_encoder_handle_t g_enc;
static bool g_ready;
static bool g_rmt_on;
static int g_bench;   /* 0 normal, 1 freeze, 2 stop+RMT off */

static struct {
    bool off;
    bool fixed;
    bool idle_on;
    uint8_t media;
    uint8_t dlg;
    uint32_t dlg_since;
    uint32_t reminder_until;
    bool paused;
    uint8_t percent;
    uint8_t speed;
    m31_light_color_t c1;
    m31_light_color_t c2;
    m31_light_effect_t effect;
    bool diag;
} g = {
    .off = false,
    .fixed = false,
    .idle_on = false,
    .media = M31_MEDIA_NONE,
    .dlg = M31_DIALOGUE_OFF,
    .dlg_since = 0,
    .paused = false,
    .percent = M31_LIGHT_DEFAULT_PERCENT,
    .speed = 100,
    .c1 = M31_LIGHT_WARM_WHITE,
    .c2 = M31_LIGHT_NONE,
    .effect = M31_EFFECT_SOLID,
    .diag = false,
};

static uint8_t clamp_u8(int v, int lo, int hi)
{
    if (v < lo) return (uint8_t)lo;
    if (v > hi) return (uint8_t)hi;
    return (uint8_t)v;
}

static rgb_t rgb_scale(rgb_t c, float k)
{
    if (k < 0) k = 0;
    if (k > 1) k = 1;
    rgb_t o = {
        (uint8_t)(c.r * k + 0.5f),
        (uint8_t)(c.g * k + 0.5f),
        (uint8_t)(c.b * k + 0.5f),
    };
    return o;
}

static rgb_t color_raw(m31_light_color_t c)
{
    switch (c) {
    case M31_LIGHT_RED:        return (rgb_t){255, 0, 0};
    case M31_LIGHT_GREEN:      return (rgb_t){0, 255, 0};
    case M31_LIGHT_BLUE:       return (rgb_t){0, 0, 255};
    case M31_LIGHT_YELLOW:     return (rgb_t){255, 210, 0};
    case M31_LIGHT_PURPLE:     return (rgb_t){140, 0, 255};
    case M31_LIGHT_WHITE:      return (rgb_t){255, 255, 255};
    case M31_LIGHT_WARM_WHITE: return (rgb_t){255, 180, 90};
    case M31_LIGHT_ORANGE:     return (rgb_t){255, 60, 0};
    case M31_LIGHT_PINK:       return (rgb_t){255, 60, 140};
    case M31_LIGHT_CYAN:       return (rgb_t){0, 220, 255};
    case M31_LIGHT_AMBER:      return (rgb_t){255, 120, 0};
    default:                   return (rgb_t){255, 180, 90};
    }
}

static rgb_t color_pct(m31_light_color_t c, uint8_t pct)
{
    return rgb_scale(color_raw(c), (float)pct / 100.0f);
}

static rgb_t hsv(float h, float s, float v)
{
    h = fmodf(h, 360.0f);
    if (h < 0) h += 360.0f;
    float c = v * s;
    float x = c * (1.0f - fabsf(fmodf(h / 60.0f, 2.0f) - 1.0f));
    float m = v - c;
    float r = 0, g = 0, b = 0;
    if (h < 60)       { r = c; g = x; }
    else if (h < 120) { r = x; g = c; }
    else if (h < 180) { g = c; b = x; }
    else if (h < 240) { g = x; b = c; }
    else if (h < 300) { r = x; b = c; }
    else              { r = c; b = x; }
    rgb_t o = {
        (uint8_t)((r + m) * 255.0f + 0.5f),
        (uint8_t)((g + m) * 255.0f + 0.5f),
        (uint8_t)((b + m) * 255.0f + 0.5f),
    };
    return o;
}

static void fill(rgb_t *out, rgb_t c)
{
    for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i) out[i] = c;
}

static void render_chase(rgb_t *out, uint32_t now, uint8_t pct, bool reverse, bool rainbow)
{
    float speed = (float)g.speed / 100.0f;
    float pos = fmodf((float)now * 0.0012f * speed, (float)M31_LIGHT_LED_COUNT);
    if (reverse) pos = (float)M31_LIGHT_LED_COUNT - pos;
    for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i) {
        float d = fabsf((float)i - pos);
        if (d > M31_LIGHT_LED_COUNT / 2.0f) d = M31_LIGHT_LED_COUNT - d;
        float k = 1.0f - d / 2.2f;
        if (k < 0) k = 0;
        rgb_t c;
        if (rainbow) c = hsv((float)i * 45.0f + (float)now * 0.05f * speed, 1.0f, 1.0f);
        else c = color_raw(g.c1 == M31_LIGHT_NONE ? M31_LIGHT_WARM_WHITE : g.c1);
        out[i] = rgb_scale(c, ((float)pct / 100.0f) * k);
    }
}

static void render_effect(rgb_t *out, uint32_t now, uint8_t pct)
{
    switch (g.effect) {
    case M31_EFFECT_BREATHING: {
        float phase = (float)(now % 5000) / 5000.0f;
        float env = 0.12f + 0.88f * (0.5f - 0.5f * cosf(phase * 6.2831853f));
        float k = ((float)pct / 100.0f) * env;
        rgb_t c = color_raw(g.c1 == M31_LIGHT_NONE ? M31_LIGHT_AMBER : g.c1);
        fill(out, rgb_scale(c, k));
        break;
    }
    case M31_EFFECT_RAINBOW: {
        for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i) {
            rgb_t c = hsv((float)i * 45.0f + (float)now * 0.045f * ((float)g.speed / 100.0f), 1.0f, 1.0f);
            out[i] = rgb_scale(c, (float)pct / 100.0f);
        }
        break;
    }
    case M31_EFFECT_CHASE:
        render_chase(out, now, pct, false, false);
        break;
    case M31_EFFECT_CHASE_REVERSE:
        render_chase(out, now, pct, true, false);
        break;
    case M31_EFFECT_ALTERNATE: {
        rgb_t a = color_raw(g.c1 == M31_LIGHT_NONE ? M31_LIGHT_WARM_WHITE : g.c1);
        rgb_t b = color_raw(g.c2 == M31_LIGHT_NONE ? M31_LIGHT_BLUE : g.c2);
        bool second = ((now / 1000) & 1) != 0;
        fill(out, rgb_scale(second ? b : a, (float)pct / 100.0f));
        break;
    }
    case M31_EFFECT_SPLIT: {
        rgb_t a = color_raw(g.c1 == M31_LIGHT_NONE ? M31_LIGHT_RED : g.c1);
        rgb_t b = color_raw(g.c2 == M31_LIGHT_NONE ? M31_LIGHT_BLUE : g.c2);
        for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i)
            out[i] = rgb_scale(i < M31_LIGHT_LED_COUNT / 2 ? a : b, (float)pct / 100.0f);
        break;
    }
    case M31_EFFECT_SOLID:
    default:
        fill(out, color_pct(g.c1 == M31_LIGHT_NONE ? M31_LIGHT_WARM_WHITE : g.c1, pct));
        break;
    }
}

static void render_dialogue(rgb_t *out, uint32_t now, uint8_t pct)
{
    /* Ice blue (0,150,255) marks "the doll is talking with you"; cyan adds a
     * second shade for the reply phase.  Rhythm, not just hue, separates the
     * four phases so a glance tells listening from thinking. */
    static const rgb_t ice = {0, 150, 255};
    static const rgb_t cyan = {0, 220, 255};
    const float k_pct = (float)pct / 100.0f;
    switch (g.dlg) {
    case M31_DIALOGUE_IDLE: {
        /* Very dim 6 s breath: present but not demanding attention. */
        float phase = (float)(now % 6000) / 6000.0f;
        float env = 0.10f + 0.90f * (0.5f - 0.5f * cosf(phase * 6.2831853f));
        fill(out, rgb_scale(ice, k_pct * 0.28f * env));
        break;
    }
    case M31_DIALOGUE_LISTEN: {
        /* 1.2 s breath plus a short flash at the start of the recording. */
        float phase = (float)(now % 1200) / 1200.0f;
        float env = 0.15f + 0.85f * (0.5f - 0.5f * cosf(phase * 6.2831853f));
        uint32_t age = now - g.dlg_since;
        if (age < 220u) env += 0.9f * (1.0f - (float)age / 220.0f);
        fill(out, rgb_scale(ice, k_pct * env));
        break;
    }
    case M31_DIALOGUE_THINK: {
        /* Two bright dots racing clockwise, 80 ms per pixel. */
        float pos = fmodf((float)now / 80.0f, (float)M31_LIGHT_LED_COUNT);
        const int p2 = ((int)pos + M31_LIGHT_LED_COUNT / 2) % M31_LIGHT_LED_COUNT;
        fill(out, (rgb_t){0, 0, 0});
        for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i) {
            float d = fabsf((float)i - pos);
            if (d > M31_LIGHT_LED_COUNT / 2.0f) d = M31_LIGHT_LED_COUNT - d;
            float k = d < 0.8f ? 1.0f : (d < 1.8f ? 0.30f : 0.0f);
            if (k > 0.0f) out[i] = rgb_scale(ice, k_pct * k);
        }
        out[p2] = rgb_scale(ice, k_pct * 0.85f);
        break;
    }
    case M31_DIALOGUE_SPEAK: {
        /* Cyan wave travelling around the ring, 2 s per lap. */
        for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i) {
            float phase = (float)(now % 2000) / 2000.0f * 6.2831853f - (float)i * 0.785f;
            float env = 0.10f + 0.90f * (0.5f + 0.5f * sinf(phase));
            out[i] = rgb_scale(cyan, k_pct * env);
        }
        break;
    }
    default:
        fill(out, (rgb_t){0, 0, 0});
        break;
    }
}

static const m31_light_color_t DIAG_COLORS[] = {
    M31_LIGHT_RED, M31_LIGHT_GREEN, M31_LIGHT_BLUE, M31_LIGHT_YELLOW,
    M31_LIGHT_PURPLE, M31_LIGHT_WHITE, M31_LIGHT_WARM_WHITE, M31_LIGHT_ORANGE,
    M31_LIGHT_PINK, M31_LIGHT_CYAN, M31_LIGHT_AMBER,
};

static void render(rgb_t *out, uint32_t now)
{
    if (!g_ready) {
        fill(out, (rgb_t){0, 0, 0});
        return;
    }
    if (g.reminder_until && (int32_t)(g.reminder_until - now) > 0) {
        const bool on = ((now / 120u) & 1u) == 0;
        fill(out, on ? color_pct(M31_LIGHT_RED, M31_LIGHT_MAX_PERCENT) : (rgb_t){0, 0, 0});
        return;
    }
    if (g.off) {
        fill(out, (rgb_t){0, 0, 0});
        return;
    }
    if (g.diag) {
        fill(out, (rgb_t){0, 0, 0});
        uint32_t step = (now / 1500u) % (sizeof(DIAG_COLORS) / sizeof(DIAG_COLORS[0]));
        out[0] = color_pct(DIAG_COLORS[step], 1);
        return;
    }
    uint8_t pct = g.paused ? clamp_u8(g.percent / 3, 1, M31_LIGHT_MAX_PERCENT) : g.percent;
    if (g.fixed) {
        render_effect(out, now, pct);
        return;
    }
    if (g.media == M31_MEDIA_STORY) {
        float phase = (float)(now % 5000) / 5000.0f;
        float env = 0.12f + 0.88f * (0.5f - 0.5f * cosf(phase * 6.2831853f));
        rgb_t c = rgb_scale(color_raw(M31_LIGHT_AMBER), ((float)pct / 100.0f) * env);
        fill(out, c);
    } else if (g.media == M31_MEDIA_MUSIC) {
        render_chase(out, now, pct, false, true);
    } else if (g.dlg != M31_DIALOGUE_OFF) {
        render_dialogue(out, now, pct);
    } else if (g.idle_on) {
        fill(out, color_pct(M31_LIGHT_WARM_WHITE, pct));
    } else {
        fill(out, (rgb_t){0, 0, 0});
    }
}

static void transmit(const rgb_t *px)
{
    if (!g_rmt_on) return;
    uint8_t buf[M31_LIGHT_LED_COUNT * 3];
    for (int i = 0; i < M31_LIGHT_LED_COUNT; ++i) {
        buf[i * 3 + 0] = px[i].g;
        buf[i * 3 + 1] = px[i].r;
        buf[i * 3 + 2] = px[i].b;
    }
    rmt_transmit_config_t tx = { .loop_count = 0 };
    esp_err_t e = rmt_transmit(g_chan, g_enc, buf, sizeof buf, &tx);
    if (e == ESP_OK) e = rmt_tx_wait_all_done(g_chan, 20);
    if (e != ESP_OK) ESP_LOGW(TAG, "RMT_FAIL %d", (int)e);
}

static void handle_msg(const msg_t *m)
{
    if (m->type == 3) {
        g.reminder_until = (uint32_t)(esp_timer_get_time() / 1000) + 1500;
        return;
    }
    if (m->type == 1) {
        switch (m->event) {
        case M31_MEDIA_START:
            g.media = m->media;
            g.paused = false;
            break;
        case M31_MEDIA_PAUSE:
            g.paused = true;
            break;
        case M31_MEDIA_RESUME:
            g.paused = false;
            break;
        case M31_MEDIA_STOP:
        case M31_MEDIA_ERROR:
            g.media = M31_MEDIA_NONE;
            g.paused = false;
            break;
        default:
            break;
        }
        return;
    }
    if (m->type == 2) {
        g.dlg = m->media;
        g.dlg_since = (uint32_t)(esp_timer_get_time() / 1000);
        return;
    }
    switch (m->cmd.kind) {
    case M31_LIGHT_CMD_TOGGLE:
        g.off = !g.off;
        if (!g.off) g.idle_on = true;
        break;
    case M31_LIGHT_CMD_CYCLE: {
        static const struct { m31_light_color_t a, b; m31_light_effect_t effect; } presets[] = {
            {M31_LIGHT_RED,0,M31_EFFECT_SOLID}, {M31_LIGHT_GREEN,0,M31_EFFECT_SOLID},
            {M31_LIGHT_BLUE,0,M31_EFFECT_SOLID}, {M31_LIGHT_WARM_WHITE,0,M31_EFFECT_BREATHING},
            {M31_LIGHT_PINK,0,M31_EFFECT_BREATHING}, {M31_LIGHT_YELLOW,0,M31_EFFECT_SOLID},
            {M31_LIGHT_CYAN,0,M31_EFFECT_CHASE}, {M31_LIGHT_PURPLE,0,M31_EFFECT_CHASE_REVERSE},
            {M31_LIGHT_RED,M31_LIGHT_BLUE,M31_EFFECT_ALTERNATE},
            {M31_LIGHT_GREEN,M31_LIGHT_WARM_WHITE,M31_EFFECT_SPLIT},
            {M31_LIGHT_ORANGE,0,M31_EFFECT_BREATHING}, {M31_LIGHT_AMBER,0,M31_EFFECT_BREATHING},
            {M31_LIGHT_WHITE,0,M31_EFFECT_SOLID}, {M31_LIGHT_BLUE,0,M31_EFFECT_RAINBOW},
        };
        static unsigned next;
        g.off = false;
        g.fixed = true;
        g.idle_on = true;
        g.c1 = presets[next].a;
        g.c2 = presets[next].b;
        g.effect = presets[next].effect;
        next = (next + 1) % (sizeof(presets) / sizeof(presets[0]));
        break;
    }
    case M31_LIGHT_CMD_OFF:
        g.off = true;
        g.fixed = false;
        g.idle_on = false;
        break;
    case M31_LIGHT_CMD_ON:
        g.off = false;
        g.fixed = false;
        g.idle_on = true;
        break;
    case M31_LIGHT_CMD_AUTO:
        g.off = false;
        g.fixed = false;
        g.idle_on = false;
        break;
    case M31_LIGHT_CMD_COLOR:
        g.off = false;
        g.fixed = true;
        g.idle_on = true;
        g.c1 = m->cmd.color1 == M31_LIGHT_NONE ? M31_LIGHT_WARM_WHITE : m->cmd.color1;
        g.c2 = m->cmd.color2;
        g.effect = (m->cmd.effect != M31_EFFECT_SOLID) ? m->cmd.effect :
                   (g.c2 != M31_LIGHT_NONE ? M31_EFFECT_ALTERNATE : M31_EFFECT_SOLID);
        break;
    case M31_LIGHT_CMD_EFFECT:
        g.off = false;
        g.fixed = true;
        g.idle_on = true;
        g.effect = m->cmd.effect;
        g.c1 = m->cmd.color1 == M31_LIGHT_NONE ? M31_LIGHT_WARM_WHITE : m->cmd.color1;
        g.c2 = m->cmd.color2;
        break;
    case M31_LIGHT_CMD_BRIGHTER:
        if (!g.off) g.percent = clamp_u8(g.percent + 1, 1, M31_LIGHT_MAX_PERCENT);
        break;
    case M31_LIGHT_CMD_DIMMER:
        if (!g.off) g.percent = clamp_u8(g.percent - 1, 1, M31_LIGHT_MAX_PERCENT);
        break;
    case M31_LIGHT_CMD_FASTER:
        if (!g.off) g.speed = clamp_u8(g.speed + 25, 50, 200);
        break;
    case M31_LIGHT_CMD_SLOWER:
        if (!g.off) g.speed = clamp_u8(g.speed - 25, 50, 200);
        break;
    default:
        break;
    }
}

static void light_task(void *arg)
{
    (void)arg;
    msg_t m;
    while (1) {
        while (xQueueReceive(g_q, &m, 0) == pdTRUE) handle_msg(&m);
        if (g_bench == M31_LIGHT_BENCH_STOP) {
            if (g_rmt_on) {
                (void)rmt_tx_wait_all_done(g_chan, 20);
                (void)rmt_disable(g_chan);
                g_rmt_on = false;
            }
            vTaskDelay(pdMS_TO_TICKS(40));
            continue;
        }
        if (g_bench == M31_LIGHT_BENCH_FREEZE) {
            vTaskDelay(pdMS_TO_TICKS(40));
            continue;
        }
        if (!g_rmt_on) {
            if (rmt_enable(g_chan) == ESP_OK) g_rmt_on = true;
        }
        rgb_t px[M31_LIGHT_LED_COUNT];
        uint32_t now = (uint32_t)(esp_timer_get_time() / 1000);
        render(px, now);
        transmit(px);
        vTaskDelay(pdMS_TO_TICKS(40));
    }
}

static void send_msg(const msg_t *m)
{
    if (!g_q) return;
    if (xQueueSend(g_q, m, 0) != pdTRUE) {
        msg_t drop;
        (void)xQueueReceive(g_q, &drop, 0);
        (void)xQueueSend(g_q, m, 0);
    }
}

bool m31_light_init(void)
{
    g_q = xQueueCreate(16, sizeof(msg_t));
    if (!g_q) {
        ESP_LOGE(TAG, "QUEUE_FAIL");
        return false;
    }
    rmt_tx_channel_config_t cfg = {
        .clk_src = RMT_CLK_SRC_DEFAULT,
        .gpio_num = M31_LIGHT_GPIO,
        .mem_block_symbols = 64,
        .resolution_hz = 10000000,
        .trans_queue_depth = 2,
    };
    esp_err_t e = rmt_new_tx_channel(&cfg, &g_chan);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "RMT_CHAN_FAIL %d", (int)e);
        return false;
    }
    rmt_bytes_encoder_config_t bc = {
        .bit0 = { .level0 = 1, .duration0 = 3, .level1 = 0, .duration1 = 9 },
        .bit1 = { .level0 = 1, .duration0 = 9, .level1 = 0, .duration1 = 3 },
        .flags.msb_first = 1,
    };
    e = rmt_new_bytes_encoder(&bc, &g_enc);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "RMT_ENC_FAIL %d", (int)e);
        return false;
    }
    e = rmt_enable(g_chan);
    if (e != ESP_OK) {
        ESP_LOGE(TAG, "RMT_ENABLE_FAIL %d", (int)e);
        return false;
    }
    g_rmt_on = true;
    g_ready = true;
    if (xTaskCreate(light_task, "light", 4096, NULL, 2, NULL) != pdPASS) {
        g_ready = false;
        ESP_LOGE(TAG, "TASK_FAIL");
        return false;
    }
    ESP_LOGI(TAG, "LIGHT_READY gpio=%d leds=%d max=%d%%", M31_LIGHT_GPIO, M31_LIGHT_LED_COUNT,
             M31_LIGHT_MAX_PERCENT);
    return true;
}

bool m31_light_bench_set(int mode)
{
    if (!g_ready || mode < M31_LIGHT_BENCH_NORMAL || mode > M31_LIGHT_BENCH_STOP) return false;
    g_bench = mode;
    ESP_LOGW(TAG, "LIGHT_BENCH mode=%d", mode);
    return true;
}

bool m31_light_diagnostic_cycle(void)
{
    g.diag = true;
    g.off = false;
    g.fixed = false;
    g.idle_on = false;
    g.percent = 1;
    ESP_LOGW(TAG, "LIGHT_DIAG led0 1%% 11 colors 1500ms");
    return true;
}

bool m31_light_apply(const m31_light_cmd_t *cmd)
{
    if (!cmd || cmd->kind == M31_LIGHT_CMD_NONE || !g_q) return false;
    msg_t m = { .type = 0, .cmd = *cmd };
    send_msg(&m);
    return true;
}

void m31_light_dialogue(m31_light_dialogue_t phase)
{
    if (!g_q) return;
    msg_t m = { .type = 2, .media = (uint8_t)phase };
    send_msg(&m);
}

void m31_light_reminder(void)
{
    if (!g_q) return;
    msg_t m = { .type = 3 };
    send_msg(&m);
}

void m31_light_media(m31_light_media_t media, m31_light_event_t event)
{
    if (!g_q) return;
    msg_t m = { .type = 1, .media = (uint8_t)media, .event = (uint8_t)event };
    send_msg(&m);
}
