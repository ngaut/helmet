/* See ui_face.h. SPDX-License-Identifier: Apache-2.0
 *
 * Each eye is a rounded rectangle inside a clipping container (optionally a soft halo). Expressions come from black "occluders"
 * drawn over both (children are clipped to the halo's rounded outline, so the halo follows the
 * eye's visible shape instead of outlining the hidden part):
 *   lid     a band from the top: blink, sleepy
 *   smile   a disc from below:   happy crescent
 *   brow    a disc at a top corner: angry (inner corner) or sad (outer corner)
 * Every parameter eases toward its target each tick, so changes look smooth.
 */
#include "ui_face.h"

#include <math.h>
#include <string.h>

#define CX 180
#define CY 176
#define EYE_GAP 104             /* centre to centre */
#define LOOK_X 26               /* px at look = +-1 */
#define LOOK_Y 18
#define HALO 0                  /* px of glow around the eye; 0 = clean flat eyes (crisper on the panel) */

typedef struct {
    float w, h;          /* eye size */
    float lid;           /* 0 open .. 1 closed (from the top) */
    float smile;         /* 0 none .. 1 full crescent from below */
    float brow_in;       /* 0 .. 1 angry slant (inner top corner) */
    float brow_out;      /* 0 .. 1 sad slant (outer top corner) */
    float dy;            /* vertical offset */
    float size_l;        /* scale of the left eye (thinking: one eye smaller) */
    uint32_t color;
} shape_t;

static const shape_t MOODS[FACE_COUNT] = {
    [FACE_NEUTRAL]   = {66, 100, 0.00f, 0.0f, 0.0f, 0.0f, 0, 1.00f, 0x35c7e8},
    [FACE_HAPPY]     = {72, 92, 0.00f, 1.0f, 0.0f, 0.0f, -4, 1.00f, 0x35c7e8},
    [FACE_SAD]       = {62, 86, 0.10f, 0.0f, 0.0f, 1.0f, 8, 1.00f, 0x3a86e8},
    [FACE_ANGRY]     = {66, 84, 0.05f, 0.0f, 1.0f, 0.0f, 4, 1.00f, 0xff5a4e},
    [FACE_SURPRISED] = {82, 112, 0.00f, 0.0f, 0.0f, 0.0f, -6, 1.00f, 0x35c7e8},
    [FACE_SLEEPY]    = {70, 96, 0.62f, 0.0f, 0.0f, 0.0f, 8, 1.00f, 0x2a8fa6},
    [FACE_THINKING]  = {62, 92, 0.18f, 0.0f, 0.0f, 0.0f, -2, 0.78f, 0x35c7e8},
    [FACE_LOVE]      = {72, 92, 0.00f, 1.0f, 0.0f, 0.0f, -4, 1.00f, 0xff6fa8},
};

typedef struct {
    lv_obj_t *halo, *eye, *lid, *smile, *brow;
    int radius;                 /* last styles set: setting a style always redraws, so skip repeats */
    uint16_t color;
} eye_obj_t;

static eye_obj_t s_eye[2];          /* 0 = left on screen, 1 = right */
static shape_t s_cur;
static face_mood_t s_hold = FACE_NEUTRAL, s_flash = FACE_NEUTRAL;
static uint32_t s_flash_until, s_now, s_next_blink, s_blink_t0, s_next_glance;
static int s_blinks_left;
static float s_look_x, s_look_y, s_lx, s_ly, s_glance_x, s_glance_y;
static float s_speak, s_speak_eased;
static uint32_t s_rng = 0x2545f491u;
static bool s_started;

static uint32_t rnd(uint32_t lo, uint32_t hi)
{
    s_rng ^= s_rng << 13;
    s_rng ^= s_rng >> 17;
    s_rng ^= s_rng << 5;
    return lo + s_rng % (hi - lo + 1);
}

static lv_obj_t *blob(lv_obj_t *parent)
{
    lv_obj_t *o = lv_obj_create(parent);
    lv_obj_remove_style_all(o);
    lv_obj_clear_flag(o, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(o, LV_OBJ_FLAG_EVENT_BUBBLE);
    lv_obj_set_style_bg_opa(o, LV_OPA_COVER, 0);
    return o;
}

void ui_face_create(lv_obj_t *parent)
{
    s_cur = MOODS[FACE_NEUTRAL];
    for (int i = 0; i < 2; i++) {
        eye_obj_t *e = &s_eye[i];
        e->halo = blob(parent);
        lv_obj_set_style_bg_opa(e->halo, HALO ? LV_OPA_20 : LV_OPA_TRANSP, 0);
        if (HALO) {
            lv_obj_set_style_clip_corner(e->halo, true, 0);  /* occluders follow the rounded outline */
        } else {
            /* No clipping: the black occluders may spill past the eye onto the black background.
               Clipping them to the rounded outline leaves a faint ring where the eye's and the
               occluder's anti-aliased edges meet. */
            lv_obj_add_flag(e->halo, LV_OBJ_FLAG_OVERFLOW_VISIBLE);
        }
        e->eye = blob(e->halo);
        e->lid = blob(e->halo);
        e->smile = blob(e->halo);
        e->brow = blob(e->halo);
        lv_obj_set_style_bg_color(e->lid, lv_color_black(), 0);
        lv_obj_set_style_bg_color(e->smile, lv_color_black(), 0);
        lv_obj_set_style_bg_color(e->brow, lv_color_black(), 0);
        lv_obj_set_style_radius(e->smile, LV_RADIUS_CIRCLE, 0);
        lv_obj_set_style_radius(e->brow, LV_RADIUS_CIRCLE, 0);
        e->radius = -1;
        e->color = 0;
    }
    s_started = false;
}

void ui_face_seed(uint32_t seed)
{
    s_rng = seed ? seed : 0x2545f491u;
}

void ui_face_set_mood(face_mood_t mood)
{
    if (mood < FACE_COUNT) {
        s_hold = mood;
    }
}

void ui_face_flash(face_mood_t mood, uint32_t ms)
{
    if (mood < FACE_COUNT) {
        s_flash = mood;
        s_flash_until = s_now + ms;
    }
}

void ui_face_look(float x, float y)
{
    s_look_x = x < -1 ? -1 : (x > 1 ? 1 : x);
    s_look_y = y < -1 ? -1 : (y > 1 ? 1 : y);
}

void ui_face_speak(float level)
{
    s_speak = level < 0 ? 0 : (level > 1 ? 1 : level);
}

void ui_face_blink(bool twice)
{
    s_blink_t0 = s_now;
    s_blinks_left = twice ? 2 : 1;
}

static float ease(float cur, float target, float k)
{
    return cur + (target - cur) * k;
}

static lv_color_t mix_color(uint32_t a, uint32_t b, float t)
{
    return lv_color_mix(lv_color_hex(b), lv_color_hex(a), (lv_opa_t)(t * 255));
}

/* Blink lid: closes in 70 ms, opens in 110 ms; a second blink follows after a short gap. */
static float blink_amount(void)
{
    if (s_blinks_left <= 0) {
        return 0;
    }
    uint32_t t = s_now - s_blink_t0;
    float a;
    if (t < 70) {
        a = t / 70.0f;
    } else if (t < 180) {
        a = 1.0f - (t - 70) / 110.0f;
    } else {
        a = 0;
        if (--s_blinks_left > 0) {
            s_blink_t0 = s_now + 60;
        }
    }
    return a < 0 ? 0 : a;
}

static void place_eye(int i, float cx, float cy, const shape_t *s, float blink, lv_color_t color)
{
    eye_obj_t *e = &s_eye[i];
    float scale = (i == 0) ? s->size_l : 1.0f;
    int w = (int)lroundf(s->w * scale), h = (int)lroundf(s->h * scale);
    int x = (int)lroundf(cx - w / 2.0f), y = (int)lroundf(cy - h / 2.0f);

    /* the halo is the container: eye and occluders are its children, offset by HALO */
    lv_obj_set_size(e->halo, w + 2 * HALO, h + 2 * HALO);
    lv_obj_set_pos(e->halo, x - HALO, y - HALO);
    if (e->radius != w / 2) {
        e->radius = w / 2;
        lv_obj_set_style_radius(e->halo, (w + 2 * HALO) / 2, 0);
        lv_obj_set_style_radius(e->eye, w / 2, 0);
    }
    if (e->color != lv_color_to16(color)) {
        e->color = lv_color_to16(color);
        lv_obj_set_style_bg_color(e->halo, color, 0);
        lv_obj_set_style_bg_color(e->eye, color, 0);
    }

    lv_obj_set_size(e->eye, w, h);
    lv_obj_set_pos(e->eye, HALO, HALO);

    /* lid: a band from the top; fully closed leaves a thin line, as a real blink does */
    float lid = s->lid + (1.0f - s->lid) * blink;
    int lid_h = (int)lroundf(lid * (h - 8));
    lv_obj_set_size(e->lid, w + 2 * HALO, lid_h > 0 ? lid_h + HALO : 0);
    lv_obj_set_pos(e->lid, 0, 0);

    /* smile: a disc rising from below leaves a crescent "^" */
    int sd = (int)lroundf(w * 1.5f) + 2 * HALO;
    int sy = HALO + (int)lroundf(h - (h * 0.62f) * s->smile);
    lv_obj_set_size(e->smile, sd, sd);
    lv_obj_set_pos(e->smile, (w + 2 * HALO - sd) / 2, sy);

    /* brow: a disc at a top corner; the inner corner faces the other eye */
    float slant = s->brow_in > s->brow_out ? s->brow_in : s->brow_out;
    bool inner = s->brow_in >= s->brow_out;
    bool toward_right = (i == 0) == inner;      /* left eye's inner corner is on its right */
    int bd = (int)lroundf(w * 1.3f) + HALO;
    int bx = HALO + (toward_right ? (int)lroundf(w * 0.30f) : (int)lroundf(w * 0.70f) - bd);
    int by = HALO + (int)lroundf(-bd + (h * 0.42f) * slant);
    lv_obj_set_size(e->brow, bd, bd);
    lv_obj_set_pos(e->brow, bx, by);
}

void ui_face_tick(uint32_t now_ms)
{
    s_now = now_ms;
    if (!s_started) {
        s_started = true;
        s_next_blink = now_ms + rnd(1500, 3500);
        s_next_glance = now_ms + rnd(2000, 5000);
    }
    face_mood_t mood = (s_flash_until && (int32_t)(now_ms - s_flash_until) < 0) ? s_flash : s_hold;
    if (s_flash_until && (int32_t)(now_ms - s_flash_until) >= 0) {
        s_flash_until = 0;
    }
    const shape_t *t = &MOODS[mood];

    /* ease every parameter toward the target expression */
    const float k = 0.28f;
    s_cur.w = ease(s_cur.w, t->w, k);
    s_cur.h = ease(s_cur.h, t->h, k);
    s_cur.lid = ease(s_cur.lid, t->lid, k);
    s_cur.smile = ease(s_cur.smile, t->smile, k);
    s_cur.brow_in = ease(s_cur.brow_in, t->brow_in, k);
    s_cur.brow_out = ease(s_cur.brow_out, t->brow_out, k);
    s_cur.dy = ease(s_cur.dy, t->dy, k);
    s_cur.size_l = ease(s_cur.size_l, t->size_l, k);
    static float color_t = 1.0f;
    static uint32_t color_from = 0x35c7e8, color_to = 0x35c7e8;
    if (t->color != color_to) {
        color_from = color_to;
        color_to = t->color;
        color_t = 0;
    }
    color_t = ease(color_t, 1.0f, k);
    lv_color_t color = mix_color(color_from, color_to, color_t);

    /* idle life: random blinks, and small glances while nothing steers the eyes */
    if ((int32_t)(now_ms - s_next_blink) >= 0) {
        ui_face_blink(rnd(0, 4) == 0);
        s_next_blink = now_ms + rnd(2200, 5500);
    }
    if ((int32_t)(now_ms - s_next_glance) >= 0) {
        bool glance = rnd(0, 2) != 0;
        s_glance_x = glance ? (rnd(0, 1) ? 0.45f : -0.45f) : 0;
        s_glance_y = glance ? ((float)rnd(0, 20) - 10) / 40.0f : 0;
        s_next_glance = now_ms + (glance ? rnd(700, 1400) : rnd(2500, 6000));
    }
    float steer = fabsf(s_look_x) + fabsf(s_look_y);
    float gx = steer > 0.15f ? s_look_x : s_look_x + s_glance_x;
    float gy = steer > 0.15f ? s_look_y : s_look_y + s_glance_y;
    if (mood == FACE_THINKING) {           /* thinking looks up and aside */
        gx = 0.55f;
        gy = -0.6f;
    }
    s_lx = ease(s_lx, gx, 0.35f);
    s_ly = ease(s_ly, gy, 0.35f);

    /* sleepy breathes slowly */
    float breathe = mood == FACE_SLEEPY ? 3.0f * sinf(now_ms / 700.0f) : 0.0f;

    float blink = (mood == FACE_HAPPY || mood == FACE_LOVE) ? 0.0f : blink_amount();
    float cy = CY + s_cur.dy + breathe + s_ly * LOOK_Y;
    float cx = CX + s_lx * LOOK_X;
    /* the eye on the side we look toward grows a touch: cheap depth */
    float lean = s_lx * 0.06f;
    /* talking: the eyes squash and stretch a little with the voice, like a speaking robot */
    s_speak_eased = ease(s_speak_eased, s_speak, 0.5f);
    shape_t left = s_cur, right = s_cur;
    left.h *= 1.0f - 0.18f * s_speak_eased;
    right.h *= 1.0f - 0.18f * s_speak_eased;
    left.w *= 1.0f + 0.06f * s_speak_eased;
    right.w *= 1.0f + 0.06f * s_speak_eased;
    left.w *= 1.0f - lean;
    left.h *= 1.0f - lean;
    right.w *= 1.0f + lean;
    right.h *= 1.0f + lean;
    place_eye(0, cx - EYE_GAP / 2.0f, cy, &left, blink, color);
    place_eye(1, cx + EYE_GAP / 2.0f, cy, &right, blink, color);
}
