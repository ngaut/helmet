/* Lua scripts on the badge (badge_script.h). SPDX-License-Identifier: Apache-2.0 */
#include "badge_script.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "media_image.h"
#include "media_sound.h"
#include "media_video.h"
#include "lauxlib.h"
#include "lua.h"
#include "lualib.h"

enum {
    MAX_TIMERS = 16,
    MAX_EVENTS = 16,
    MIN_PERIOD_MS = 20,
    HOOK_EVERY = 1000,          /* VM instructions between step checks */
    MAX_DEPTH = 8,              /* JSON nesting */
    MAX_JSON = 16384,           /* bytes of JSON a send() may carry */
    CALL_JSON = 65536,          /* and a request to Jarvis (ask() takes long prompts) */
    SEND_BURST = 20,            /* send(): at most 20 at once, then 10 a second */
    SEND_PER_S = 10,
    MAX_DELAY_MS = 0x3fffffff,  /* timers: about 12 days, so the wrapping clock compares right */
    MAX_CALLS = 8,              /* requests to Jarvis waiting for an answer */
    CALL_TIMEOUT_MS = 60000,    /* then the callback gets (nil, "timeout") */
    MAX_SHOW = 96,              /* bytes of show() text */
    MAX_NOTES = 64,             /* melody(): notes, and at most 8 s of them */
    MAX_SOUND_MS = 8000,
    MAX_IMAGES = 48,            /* pictures held for gfx.image */
    IMAGE_BYTES = 2 * 1024 * 1024,   /* and their decoded bytes (outside the Lua heap) */
    MAX_SOUND = 2 * 1024 * 1024,     /* a sound file (IMA ADPCM: about 4 minutes) */
};

typedef struct {
    char path[BADGE_SCRIPT_MAX_PATH + 1];      /* "" = free */
    media_image_t img;
    size_t bytes;
    uint32_t used;                             /* last use (s->image_clock) */
} image_t;

typedef struct {
    int id;
    int ref;                    /* the function, in the registry */
    uint32_t due, period;       /* period 0 = once */
} timer_t_;

typedef struct {
    char name[16];
    char *args;                 /* JSON array, heap; NULL = none */
} event_t;

struct badge_script {
    badge_script_host_t h;
    lua_State *L;
    size_t used;                /* bytes the allocator has handed out */
    size_t cap;                 /* and may: h.mem_limit, more for an app that asks */
    char app[25];               /* the app this program is (app()), "" = none */
    image_t images[MAX_IMAGES];
    int sounds[MEDIA_MIXER_VOICES];      /* the ids of the sounds playing (sound.play), 0 = none */
    struct {                    /* the video (video.play): one at a time */
        int id;                 /* 0 = none */
        char path[BADGE_SCRIPT_MAX_PATH + 1];
        media_video_t v;
        uint32_t *index;        /* frames + 1 offsets */
        uint8_t *jpeg;          /* room for the largest frame */
        uint16_t *px;           /* the frame decoded, w * h */
        int32_t shown;          /* which frame px holds, -1 = none */
        int sound;              /* its sound track in the host's mixer, 0 = none (or it ended) */
        uint32_t base_ms, base_at;   /* the clock: base_ms into the video at now_ms() base_at */
        bool loop, ended;
    } video;
    int next_video;
    size_t image_bytes;
    uint32_t image_clock;
    uint32_t steps;             /* VM instructions in the current call */
    bool over_steps;
    int handlers;               /* registry ref of the event -> function table */
    timer_t_ timers[MAX_TIMERS];
    int next_timer;
    event_t queue[MAX_EVENTS];
    int q_head, q_len;
    char name[32];
    char err[256];
    bool held_face, held_light, held_show, held_draw, held_brightness;
    int sys;                    /* registry ref of the prelude's internals: {sync, invoke} */
    struct { int id, ref; uint32_t at; } calls[MAX_CALLS];   /* id 0 = free */
    int next_call;
    uint32_t send_tokens_ms;    /* send() rate: SEND_BURST tokens, one per 1000/SEND_PER_S ms */
    int send_tokens;
    uint32_t limit;             /* VM instructions for this call */
    /* gfx: the frame buffer (RGB565, host realloc), what changed since the last present */
    uint16_t *fb;
    int dx0, dy0, dx1, dy1;     /* dirty rectangle, x1/y1 exclusive; dx0 >= dx1 = clean */
    struct { bool down; int x, y; uint32_t at, seen; } touch;   /* seen: at when last presented */
    struct {
        uint32_t frames, over, last_frame_ms, fps_since, fps_frames;
        float fps, lua_ms, max_lua_ms;
        uint32_t touch_ms, screen_us;
    } perf;
};

static uint32_t now_ms(badge_script_t *s) { return s->h.now_ms ? s->h.now_ms(s->h.user) : 0; }

/* Event arguments (up to the size of Jarvis's answers, 16 KB and more): with the host's allocator
   (PSRAM on the badge), not the internal RAM malloc() takes from. */
static char *ev_dup(badge_script_t *s, const char *text)
{
    size_t n = strlen(text) + 1;
    char *p = s->h.realloc ? s->h.realloc(NULL, n) : malloc(n);
    if (p) memcpy(p, text, n);
    return p;
}

static void ev_free(badge_script_t *s, char *p)
{
    if (!p) return;
    if (s->h.realloc) s->h.realloc(p, 0);
    else free(p);
}

static void logf_(badge_script_t *s, const char *fmt, ...)
{
    char line[300];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(line, sizeof line, fmt, ap);
    va_end(ap);
    if (s->h.log) s->h.log(line, s->h.user);
}

static badge_script_t *self(lua_State *L)
{
    badge_script_t *s;
    lua_getallocf(L, (void **)&s);
    return s;
}

/* ------------------------------------------------------------------ limits */
static void *alloc(void *ud, void *ptr, size_t osize, size_t nsize)
{
    badge_script_t *s = ud;
    size_t old = ptr ? osize : 0;
    if (nsize == 0) {
        if (s->h.realloc) s->h.realloc(ptr, 0);
        else free(ptr);
        s->used -= old;
        return NULL;
    }
    if (nsize > old && s->used - old + nsize > s->cap) return NULL;    /* Lua raises "not enough memory" */
    void *p = s->h.realloc ? s->h.realloc(ptr, nsize) : realloc(ptr, nsize);
    if (p) s->used = s->used - old + nsize;
    return p;
}

static void hook(lua_State *L, lua_Debug *ar)
{
    (void)ar;
    badge_script_t *s = self(L);
    s->steps += HOOK_EVERY;
    if (s->steps > s->limit) {
        s->over_steps = true;
        luaL_error(L, "script ran too long (over %d instructions in one call)", (int)s->limit);
    }
}

/* lstrlib.c's match() (LUA_BADGE): pattern matching runs in C, where the count hook does not. */
void badge_script_match_step(lua_State *L)
{
    badge_script_t *s = self(L);
    if (++s->steps > s->limit) {
        s->over_steps = true;
        luaL_error(L, "script ran too long (a pattern match over %d steps in one call)", (int)s->limit);
    }
}

/* Text for Jarvis: the WebSocket carries only valid UTF-8 (the server drops the connection on
   anything else), so other bytes become '?'. In place. */
static void utf8_clean(char *t)
{
    unsigned char *p = (unsigned char *)t;
    while (*p) {
        int n = *p < 0x80 ? 0 : (*p & 0xe0) == 0xc0 ? 1 : (*p & 0xf0) == 0xe0 ? 2 : (*p & 0xf8) == 0xf0 ? 3 : -1;
        bool ok = n >= 0 && !(n == 1 && *p < 0xc2) && !(n == 3 && *p > 0xf4);
        for (int i = 1; ok && i <= n; i++) ok = (p[i] & 0xc0) == 0x80;
        if (ok && n == 2) ok = !(*p == 0xe0 && p[1] < 0xa0) && !(*p == 0xed && p[1] > 0x9f);  /* overlong, surrogates */
        if (ok && n == 3) ok = !(*p == 0xf0 && p[1] < 0x90) && !(*p == 0xf4 && p[1] > 0x8f);
        if (!ok) {
            *p++ = '?';
            continue;
        }
        p += n + 1;
    }
}

static int traceback(lua_State *L)
{
    const char *msg = lua_tostring(L, 1);
    luaL_traceback(L, L, msg ? msg : "(error object is not a string)", 1);
    return 1;
}

/* Call the function on top of the stack (below it: nargs arguments) with the limits; errors are
   logged and reported. Returns true when it ran without error. */
static bool call(badge_script_t *s, int nargs, const char *what)
{
    lua_State *L = s->L;
    int base = lua_gettop(L) - nargs;
    lua_pushcfunction(L, traceback);
    lua_insert(L, base);
    s->steps = 0;
    s->over_steps = false;
    if (!s->limit) s->limit = s->h.step_limit;
    int r = lua_pcall(L, nargs, 0, base);
    s->limit = s->h.step_limit;
    if (r != LUA_OK) {
        const char *m = lua_tostring(L, -1);
        snprintf(s->err, sizeof s->err, "%s: %s", what, m ? m : "error");
        utf8_clean(s->err);
        logf_(s, "script %s: %s", s->name, s->err);
        if (s->h.error) s->h.error(s->err, s->h.user);
        lua_pop(L, 1);
    }
    lua_remove(L, base);
    return r == LUA_OK;
}

/* ------------------------------------------------------------------ JSON <-> Lua */
/* Only inside a protected call (it allocates, and may raise). */
static void push_json(lua_State *L, const cJSON *j, int depth)
{
    luaL_checkstack(L, 3, "event data nested too deep");
    if (depth > MAX_DEPTH || !j || cJSON_IsNull(j)) {
        lua_pushnil(L);
    } else if (cJSON_IsBool(j)) {
        lua_pushboolean(L, cJSON_IsTrue(j));
    } else if (cJSON_IsNumber(j)) {
        double d = j->valuedouble;
        if (d == (double)(lua_Integer)d && d > -9.0e15 && d < 9.0e15) lua_pushinteger(L, (lua_Integer)d);
        else lua_pushnumber(L, d);
    } else if (cJSON_IsString(j)) {
        lua_pushstring(L, j->valuestring);
    } else if (cJSON_IsArray(j)) {
        lua_createtable(L, cJSON_GetArraySize(j), 0);
        int i = 1;
        for (const cJSON *e = j->child; e; e = e->next) {
            push_json(L, e, depth + 1);
            lua_rawseti(L, -2, i++);
        }
    } else if (cJSON_IsObject(j)) {
        lua_newtable(L);
        for (const cJSON *e = j->child; e; e = e->next) {
            push_json(L, e, depth + 1);
            lua_setfield(L, -2, e->string);
        }
    } else {
        lua_pushnil(L);
    }
}

/* A Lua value as JSON, for send(). Raises no Lua error (a longjmp would leak the cJSON tree): what
   cannot be sent becomes null (functions, nesting deeper than MAX_DEPTH, a cycle). *budget counts
   down the bytes the text will take; below 0 the caller refuses it, and the rest is not built. */
static cJSON *to_json(lua_State *L, int idx, int depth, long *budget)
{
    idx = lua_absindex(L, idx);
    if (*budget < 0 || !lua_checkstack(L, 3)) return cJSON_CreateNull();
    *budget -= 8;
    switch (lua_type(L, idx)) {
    case LUA_TBOOLEAN: return cJSON_CreateBool(lua_toboolean(L, idx));
    case LUA_TNUMBER: return cJSON_CreateNumber(lua_tonumber(L, idx));
    case LUA_TSTRING: {
        size_t n;
        const char *str = lua_tolstring(L, idx, &n);      /* a string already: no conversion */
        *budget -= (long)n;
        if (*budget < 0) return cJSON_CreateNull();
        cJSON *j = cJSON_CreateString(str);
        if (j) utf8_clean(j->valuestring);
        return j;
    }
    case LUA_TTABLE: {
        if (depth >= MAX_DEPTH) return cJSON_CreateNull();
        lua_Integer n = (lua_Integer)lua_rawlen(L, idx);
        bool array = n > 0;
        if (array) {                     /* a sequence and nothing else */
            lua_pushnil(L);
            lua_Integer count = 0;
            while (lua_next(L, idx)) {
                count++;
                lua_pop(L, 1);
            }
            array = count == n;
        }
        cJSON *out = array ? cJSON_CreateArray() : cJSON_CreateObject();
        if (!out) return NULL;
        if (array) {
            for (lua_Integer i = 1; i <= n && *budget >= 0; i++) {
                lua_rawgeti(L, idx, i);
                cJSON_AddItemToArray(out, to_json(L, -1, depth + 1, budget));
                lua_pop(L, 1);
            }
        } else {
            lua_pushnil(L);
            while (lua_next(L, idx)) {
                char k[48];
                const char *key = NULL;
                if (lua_type(L, -2) == LUA_TSTRING) {
                    key = lua_tostring(L, -2);
                } else if (lua_isinteger(L, -2)) {             /* formatted here: no allocation */
                    snprintf(k, sizeof k, LUA_INTEGER_FMT, (LUAI_UACINT)lua_tointeger(L, -2));
                    key = k;
                } else if (lua_type(L, -2) == LUA_TNUMBER) {
                    snprintf(k, sizeof k, "%.14g", (double)lua_tonumber(L, -2));
                    key = k;
                }
                if (key && *budget >= 0) {
                    *budget -= (long)strlen(key);
                    cJSON *v = to_json(L, -1, depth + 1, budget);
                    char *clean = strdup(key);                    /* cJSON copies the key */
                    if (clean) utf8_clean(clean);
                    if (!clean || !cJSON_AddItemToObject(out, clean, v)) cJSON_Delete(v);
                    free(clean);
                }
                lua_pop(L, 1);
            }
        }
        return out;
    }
    default: return cJSON_CreateNull();
    }
}

/* ------------------------------------------------------------------ the API */
static int l_print(lua_State *L)
{
    badge_script_t *s = self(L);
    int n = lua_gettop(L);           /* (before buffinit: in 5.4 it pushes a placeholder) */
    luaL_Buffer b;
    luaL_buffinit(L, &b);
    for (int i = 1; i <= n; i++) {
        if (i > 1) luaL_addchar(&b, '\t');
        luaL_tolstring(L, i, NULL);
        luaL_addvalue(&b);
    }
    luaL_pushresult(&b);
    logf_(s, "[%s] %s", s->name, lua_tostring(L, -1));
    return 0;
}

static int l_now(lua_State *L)
{
    lua_pushinteger(L, now_ms(self(L)));
    return 1;
}

static int add_timer(lua_State *L, bool repeat)
{
    badge_script_t *s = self(L);
    lua_Integer ms = luaL_checkinteger(L, 1);
    luaL_checktype(L, 2, LUA_TFUNCTION);
    if (ms < 0) ms = 0;
    if (ms > MAX_DELAY_MS) ms = MAX_DELAY_MS;
    if (repeat && ms < MIN_PERIOD_MS) ms = MIN_PERIOD_MS;
    for (int i = 0; i < MAX_TIMERS; i++) {
        if (s->timers[i].id) continue;
        lua_pushvalue(L, 2);
        s->timers[i].ref = luaL_ref(L, LUA_REGISTRYINDEX);
        s->timers[i].id = ++s->next_timer;
        s->timers[i].due = now_ms(s) + (uint32_t)ms;
        s->timers[i].period = repeat ? (uint32_t)ms : 0;
        lua_pushinteger(L, s->timers[i].id);
        return 1;
    }
    return luaL_error(L, "too many timers (%d)", MAX_TIMERS);
}
static int l_after(lua_State *L) { return add_timer(L, false); }
static int l_every(lua_State *L) { return add_timer(L, true); }

static void drop_timer(badge_script_t *s, int i)
{
    luaL_unref(s->L, LUA_REGISTRYINDEX, s->timers[i].ref);
    s->timers[i].id = 0;
}

static int l_cancel(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_Integer id = luaL_checkinteger(L, 1);
    for (int i = 0; i < MAX_TIMERS; i++)
        if (s->timers[i].id && s->timers[i].id == id) drop_timer(s, i);
    return 0;
}

static int l_on(lua_State *L)
{
    badge_script_t *s = self(L);
    luaL_checkstring(L, 1);
    if (!lua_isnoneornil(L, 2)) luaL_checktype(L, 2, LUA_TFUNCTION);
    lua_rawgeti(L, LUA_REGISTRYINDEX, s->handlers);
    lua_pushvalue(L, 1);
    lua_pushvalue(L, 2);
    lua_rawset(L, -3);
    return 0;
}

static int l_face(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *mood = luaL_optstring(L, 1, NULL);
    s->held_face = mood != NULL;
    if (s->h.face) s->h.face(mood, s->h.user);
    return 0;
}

static const char *const STYLES[] = {"core", "ring", "arcs", NULL};   /* lighting_style_t order */

static int l_light(lua_State *L)
{
    badge_script_t *s = self(L);
    int style = BADGE_SCRIPT_NO_STYLE, glow = 0;
    if (!lua_isnoneornil(L, 1)) {
        style = luaL_checkoption(L, 1, NULL, STYLES);
        lua_Integer g = luaL_optinteger(L, 2, 255);
        glow = g < 0 ? 0 : g > 255 ? 255 : (int)g;
    }
    s->held_light = style != BADGE_SCRIPT_NO_STYLE;
    if (s->h.light) s->h.light(style, glow, s->h.user);
    return 0;
}

static int l_send(lua_State *L)
{
    badge_script_t *s = self(L);
    char name[48];
    size_t nlen;
    const char *n = luaL_checklstring(L, 1, &nlen);
    luaL_argcheck(L, nlen > 0 && nlen < sizeof name, 1, "name: 1 to 47 bytes");
    memcpy(name, n, nlen + 1);
    utf8_clean(name);
    /* At most SEND_BURST at once, then SEND_PER_S a second: false when over (or the link's queue is full). */
    uint32_t now = now_ms(s), step = 1000 / SEND_PER_S;
    while (s->send_tokens < SEND_BURST && now - s->send_tokens_ms >= step) {
        s->send_tokens++;
        s->send_tokens_ms += step;
    }
    if (s->send_tokens >= SEND_BURST) s->send_tokens_ms = now;
    if (s->send_tokens == 0) {
        lua_pushboolean(L, 0);
        return 1;
    }
    long budget = MAX_JSON;
    cJSON *j = to_json(L, 2, 0, &budget);
    char *text = budget >= 0 ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (budget < 0 || (text && strlen(text) > MAX_JSON)) {
        free(text);
        return luaL_error(L, "send: data too large (at most %d bytes of JSON)", MAX_JSON);
    }
    if (!text) return luaL_error(L, "send: out of memory");
    s->send_tokens--;
    bool ok = s->h.send ? s->h.send(name, text, s->h.user) : false;
    free(text);
    lua_pushboolean(L, ok);
    return 1;
}

/* show(text [, ms [, color]]): a line of text on the screen; show(nil) hides it. */
static const struct { const char *name; uint32_t rgb; } COLORS[] = {
    {"white", 0xffffff}, {"red", 0xff3b30}, {"green", 0x34c759}, {"blue", 0x0a84ff}, {"yellow", 0xffd60a},
    {"orange", 0xff9f0a}, {"cyan", 0x64d2ff}, {"magenta", 0xff2d92}, {"purple", 0xbf5af2}, {"pink", 0xff6b9a},
    {"gray", 0x8e8e93}, {"black", 0x000000},
};

#define COLOR_HELP "a colour: a name (white, red, green, blue, yellow, orange, cyan, magenta, purple, pink, " \
                   "gray, black) or \"#rrggbb\""

/* A colour: a name above or "#rrggbb". */
static bool parse_color(const char *c, uint32_t *rgb)
{
    if (!c) return false;
    if (c[0] == '#' && strlen(c) == 7) {
        char *end;
        unsigned long v = strtoul(c + 1, &end, 16);
        if (!*end) {
            *rgb = (uint32_t)v;
            return true;
        }
    }
    for (size_t i = 0; i < sizeof COLORS / sizeof COLORS[0]; i++) {
        if (!strcmp(c, COLORS[i].name)) {
            *rgb = COLORS[i].rgb;
            return true;
        }
    }
    return false;
}

static uint32_t check_color(lua_State *L, int idx, uint32_t def)
{
    if (lua_isnoneornil(L, idx)) return def;
    uint32_t rgb;
    if (!parse_color(lua_tostring(L, idx), &rgb)) luaL_argerror(L, idx, COLOR_HELP);
    return rgb;
}

static int l_show(lua_State *L)
{
    badge_script_t *s = self(L);
    if (lua_isnoneornil(L, 1)) {
        s->held_show = false;
        if (s->h.show) s->h.show(NULL, 0, 0, s->h.user);
        return 0;
    }
    lua_settop(L, 3);                        /* (luaL_tolstring pushes: keep 1..3 the arguments) */
    char text[MAX_SHOW];
    size_t n;
    const char *t = luaL_tolstring(L, 1, &n);
    snprintf(text, sizeof text, "%s", t);
    utf8_clean(text);
    lua_Integer ms = luaL_optinteger(L, 2, 3000);
    if (ms < 0) ms = 0;
    if (ms > MAX_DELAY_MS) ms = MAX_DELAY_MS;
    uint32_t rgb = check_color(L, 3, 0xffffff);
    s->held_show = true;                     /* (hidden when the script goes) */
    if (s->h.show) s->h.show(text, (int)ms, rgb, s->h.user);
    return 0;
}

/* draw(shapes): the script's own picture instead of the face; draw(nil) gives the screen back.
   shapes: a list of {"circle", x, y, r, color [, filled]}, {"rect", x, y, w, h, color [, filled]},
   {"line", x1, y1, x2, y2, color [, width]}, {"arc", x, y, r, from_deg, to_deg, color [, width]},
   {"text", x, y, text, color}; x, y in 0..239 (the screen's safe square), "background" first
   shape {"fill", color}. Checked here, drawn by the screen's task. */
static int l_draw(lua_State *L)
{
    badge_script_t *s = self(L);
    if (lua_isnoneornil(L, 1)) {
        s->held_draw = false;
        if (s->h.draw) s->h.draw(NULL, s->h.user);
        return 0;
    }
    luaL_checktype(L, 1, LUA_TTABLE);
    lua_Integer n = (lua_Integer)lua_rawlen(L, 1);
    luaL_argcheck(L, n >= 1 && n <= 64, 1, "a list of 1 to 64 shapes");
    cJSON *out = cJSON_CreateArray();
    char err[96] = "";
    for (lua_Integer i = 1; i <= n && !err[0]; i++) {
        lua_rawgeti(L, 1, i);
        if (!lua_istable(L, -1)) {
            snprintf(err, sizeof err, "shape %d is not a table", (int)i);
            lua_pop(L, 1);
            break;
        }
        int t = lua_gettop(L);
        lua_rawgeti(L, t, 1);
        const char *kind = lua_tostring(L, -1);
        static const struct { const char *kind; int nums; } KINDS[] = {
            {"fill", 0}, {"circle", 3}, {"rect", 4}, {"line", 4}, {"arc", 5}, {"text", 2}};
        int nums = -1;
        for (size_t k = 0; kind && k < sizeof KINDS / sizeof KINDS[0]; k++)
            if (!strcmp(kind, KINDS[k].kind)) nums = KINDS[k].nums;
        if (nums < 0) {
            snprintf(err, sizeof err, "shape %d: kind is fill, circle, rect, line, arc or text", (int)i);
            lua_pop(L, 2);
            break;
        }
        cJSON *sh = cJSON_CreateArray();
        cJSON_AddItemToArray(sh, cJSON_CreateString(kind));
        lua_pop(L, 1);
        for (int k = 0; k < nums && !err[0]; k++) {
            lua_rawgeti(L, t, k + 2);
            if (!lua_isnumber(L, -1)) snprintf(err, sizeof err, "shape %d (%s): number %d missing", (int)i, kind, k + 1);
            else cJSON_AddItemToArray(sh, cJSON_CreateNumber(lua_tonumber(L, -1)));
            lua_pop(L, 1);
        }
        int at = nums + 2;
        if (!err[0] && !strcmp(kind, "text")) {
            lua_rawgeti(L, t, at++);
            char text[MAX_SHOW];
            snprintf(text, sizeof text, "%s", lua_isstring(L, -1) ? lua_tostring(L, -1) : "");
            utf8_clean(text);
            cJSON_AddItemToArray(sh, cJSON_CreateString(text));
            lua_pop(L, 1);
        }
        if (!err[0]) {
            lua_rawgeti(L, t, at++);
            uint32_t rgb = 0xffffff;
            if (!lua_isnil(L, -1) && !(lua_type(L, -1) == LUA_TSTRING && parse_color(lua_tostring(L, -1), &rgb)))
                snprintf(err, sizeof err, "shape %d (%s): %s", (int)i, kind, "colour: a name or \"#rrggbb\"");
            lua_pop(L, 1);
            cJSON_AddItemToArray(sh, cJSON_CreateNumber(rgb));
            lua_rawgeti(L, t, at);                                  /* filled / width / text size */
            bool more = true;
            if (lua_isboolean(L, -1)) cJSON_AddItemToArray(sh, cJSON_CreateNumber(lua_toboolean(L, -1)));
            else if (lua_isnumber(L, -1)) cJSON_AddItemToArray(sh, cJSON_CreateNumber(lua_tonumber(L, -1)));
            else more = false;
            lua_pop(L, 1);
            if (more && !strcmp(kind, "text")) {                    /* text's align */
                lua_rawgeti(L, t, at + 1);
                const char *al = lua_type(L, -1) == LUA_TSTRING ? lua_tostring(L, -1) : NULL;
                if (al && (!strcmp(al, "center") || !strcmp(al, "right") || !strcmp(al, "left")))
                    cJSON_AddItemToArray(sh, cJSON_CreateString(al));
                lua_pop(L, 1);
            }
        }
        cJSON_AddItemToArray(out, sh);
        lua_settop(L, t - 1);
    }
    if (err[0]) {
        cJSON_Delete(out);
        return luaL_argerror(L, 1, err);
    }
    char *json = cJSON_PrintUnformatted(out);
    cJSON_Delete(out);
    if (!json) return luaL_error(L, "draw: out of memory");
    s->held_draw = true;
    if (s->h.draw) s->h.draw(json, s->h.user);
    free(json);
    return 0;
}

/* tone(freq, ms [, volume]) and melody({{freq, ms [, volume]}, ...}): through the speaker when
   Jarvis is not speaking; freq 0 is a rest. Returns false when it cannot play now. */
static int play_notes(lua_State *L, int list)
{
    badge_script_t *s = self(L);
    lua_Integer n = (lua_Integer)lua_rawlen(L, list);
    luaL_argcheck(L, n >= 1 && n <= MAX_NOTES, 1, "1 to 64 notes");
    cJSON *out = cJSON_CreateArray();
    long total = 0;
    const char *err = NULL;
    for (lua_Integer i = 1; i <= n && !err; i++) {
        lua_rawgeti(L, list, i);
        if (!lua_istable(L, -1)) {
            err = "each note is {freq, ms [, volume]}";
        } else {
            lua_rawgeti(L, -1, 1);
            lua_rawgeti(L, -2, 2);
            lua_rawgeti(L, -3, 3);
            lua_Number f = lua_tonumber(L, -3), ms = lua_tonumber(L, -2);
            lua_Number v = lua_isnumber(L, -1) ? lua_tonumber(L, -1) : 60;
            lua_pop(L, 3);
            if (!(f == 0 || (f >= 50 && f <= 8000))) err = "freq: 0 (a rest) or 50 to 8000 Hz";
            else if (!(ms >= 10 && ms <= 2000)) err = "ms: 10 to 2000 a note";
            else if (!(v >= 0 && v <= 100)) err = "volume: 0 to 100";
            else {
                total += (long)ms;
                cJSON *nt = cJSON_CreateArray();
                cJSON_AddItemToArray(nt, cJSON_CreateNumber((int)f));
                cJSON_AddItemToArray(nt, cJSON_CreateNumber((int)ms));
                cJSON_AddItemToArray(nt, cJSON_CreateNumber((int)v));
                cJSON_AddItemToArray(out, nt);
            }
        }
        lua_pop(L, 1);
    }
    if (!err && total > MAX_SOUND_MS) err = "at most 8 s of sound at once";
    if (err) {
        cJSON_Delete(out);
        return luaL_argerror(L, 1, err);
    }
    char *json = cJSON_PrintUnformatted(out);
    cJSON_Delete(out);
    bool ok = json && s->h.sound && s->h.sound(json, s->h.user);
    free(json);
    lua_pushboolean(L, ok);
    return 1;
}

static int l_tone(lua_State *L)
{
    lua_Number f = luaL_checknumber(L, 1), ms = luaL_checknumber(L, 2);
    lua_Number v = luaL_optnumber(L, 3, 60);
    lua_settop(L, 0);
    lua_createtable(L, 1, 0);
    lua_createtable(L, 3, 0);
    lua_pushnumber(L, f);
    lua_rawseti(L, -2, 1);
    lua_pushnumber(L, ms);
    lua_rawseti(L, -2, 2);
    lua_pushnumber(L, v);
    lua_rawseti(L, -2, 3);
    lua_rawseti(L, -2, 1);
    return play_notes(L, 1);
}

static int l_melody(lua_State *L)
{
    luaL_checktype(L, 1, LUA_TTABLE);
    return play_notes(L, 1);
}

static int l_battery(lua_State *L)
{
    badge_script_t *s = self(L);
    int b = s->h.battery ? s->h.battery(s->h.user) : -1;
    if (b < 0) lua_pushnil(L);
    else lua_pushinteger(L, b);
    return 1;
}

/* _call(op, args [, fn]): a request for Jarvis (say, ask, tool, clock, remember, recall: the
   prelude below wraps them). fn(result) or fn(nil, error) when the answer comes (or after 60 s).
   Returns false when it could not be sent (offline, or 8 already waiting). */
static int l_call(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *op = luaL_checkstring(L, 1);
    luaL_argcheck(L, strlen(op) < 16, 1, "op too long");
    bool has_fn = !lua_isnoneornil(L, 3);
    if (has_fn) luaL_checktype(L, 3, LUA_TFUNCTION);
    int slot = -1;
    for (int i = 0; i < MAX_CALLS && slot < 0; i++)
        if (!s->calls[i].id) slot = i;
    if (has_fn && slot < 0) {
        lua_pushboolean(L, 0);
        return 1;
    }
    long budget = CALL_JSON;
    cJSON *j = to_json(L, 2, 0, &budget);
    char *args = budget >= 0 ? cJSON_PrintUnformatted(j) : NULL;
    cJSON_Delete(j);
    if (!args) return luaL_error(L, "%s: the request is too large (at most %d bytes of JSON)", op, CALL_JSON);
    int id = ++s->next_call;
    if (id <= 0) id = s->next_call = 1;
    bool ok = s->h.call && s->h.call(id, op, args, s->h.user);
    free(args);
    if (ok && has_fn) {
        lua_pushvalue(L, 3);
        s->calls[slot].ref = luaL_ref(L, LUA_REGISTRYINDEX);
        s->calls[slot].id = id;
        s->calls[slot].at = now_ms(s);
    }
    lua_pushboolean(L, ok);
    return 1;
}

/* The answers' wrappers: what a script calls. */
static int l_brightness(lua_State *L)
{
    badge_script_t *s = self(L);
    int pct = -1;
    if (!lua_isnoneornil(L, 1)) {
        lua_Integer p = luaL_checkinteger(L, 1);
        pct = p < 5 ? 5 : p > 100 ? 100 : (int)p;          /* never quite dark */
    }
    s->held_brightness = pct >= 0;
    if (s->h.brightness) s->h.brightness(pct, s->h.user);
    return 0;
}

static int l_voice_level(lua_State *L)
{
    badge_script_t *s = self(L);
    int v = s->h.voice_level ? s->h.voice_level(s->h.user) : 0;
    lua_pushinteger(L, v < 0 ? 0 : v > 100 ? 100 : v);
    return 1;
}

static int l_mic_level(lua_State *L)
{
    badge_script_t *s = self(L);
    int v = s->h.mic_level ? s->h.mic_level(s->h.user) : -1;
    if (v < 0) lua_pushnil(L);
    else lua_pushinteger(L, v);
    return 1;
}

/* use(name): the library `name` (host->lib), run once with the program's globals; its value is
   kept in the registry, so a second use() returns the same one. A library that uses itself, even
   through another, is an error rather than a loop. In an app (app()), use() looks in the app
   first ("<name>.lua", name may hold '/' for a folder), then among the badge's libraries. */
static const char LIBS[] = "badge.libs";

/* Run `text` (freed here, whatever happens) once under `key` in LIBS: the stack has the libraries
   table at 2. Returns 1 with the value on top. */
static int run_once(lua_State *L, const char *key, const char *chunk, char *text, size_t len, const char *missing)
{
    badge_script_t *s = self(L);
    lua_pushlightuserdata(L, (void *)LIBS);                         /* loading: a marker */
    lua_setfield(L, 2, key);
    luaL_checkstack(L, 4, NULL);
    /* Nothing that can raise between getting the text and freeing it: it would leak. */
    int r = text ? luaL_loadbufferx(L, text, len, chunk, "t") : LUA_ERRFILE;
    free(text);
    if (r != LUA_OK) {
        if (!text) lua_pushstring(L, missing);
        lua_pushnil(L);
        lua_setfield(L, 2, key);
        return lua_error(L);
    }
    lua_pushvalue(L, 1);
    r = lua_pcall(L, 1, 1, 0);
    if (r != LUA_OK || s->over_steps) {                             /* (ran too long: passed on as is) */
        lua_pushnil(L);
        lua_setfield(L, 2, key);
        return lua_error(L);
    }
    if (lua_isnil(L, -1)) {
        lua_pop(L, 1);
        lua_pushboolean(L, 1);
    }
    lua_pushvalue(L, -1);
    lua_setfield(L, 2, key);
    return 1;
}

/* What is already there for `key` (returns 1 with it on top), or 0 (nothing pushed). */
static int kept(lua_State *L, const char *key)
{
    lua_getfield(L, 2, key);
    if (lua_islightuserdata(L, -1)) return luaL_error(L, "%s uses itself", key);
    if (!lua_isnil(L, -1)) return 1;
    lua_pop(L, 1);
    return 0;
}

bool badge_script_name_ok(const char *name)
{
    size_t n = strlen(name);
    if (n < 1 || n > 24 || name[0] < 'a' || name[0] > 'z') return false;
    for (const char *p = name; *p; p++)
        if (!((*p >= 'a' && *p <= 'z') || (*p >= '0' && *p <= '9') || *p == '_')) return false;
    return true;
}

bool badge_script_path_ok(const char *path)
{
    size_t n = strlen(path);
    if (n < 1 || n > BADGE_SCRIPT_MAX_PATH || *path == '/' || path[n - 1] == '/') return false;
    for (const char *q = path; *q; q++) {
        char c = *q;
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '-' ||
              c == '.' || c == '/'))
            return false;
        if (c == '/' && q[1] == '/') return false;
        if ((q == path || q[-1] == '/') && c == '.') return false;     /* no ".", "..", hidden files */
    }
    return true;
}

static int l_use(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *name = luaL_checkstring(L, 1);
    size_t n = strlen(name);
    bool lib = badge_script_name_ok(name);
    char path[BADGE_SCRIPT_MAX_PATH + 8];
    bool in_app = s->app[0] && n + 4 <= BADGE_SCRIPT_MAX_PATH && snprintf(path, sizeof path, "%s.lua", name) > 0 &&
                  badge_script_path_ok(path);
    luaL_argcheck(L, lib || in_app, 1, s->app[0] ? "a module of the app or a library name" : "a library name: a-z, 0-9 and _");
    lua_settop(L, 1);
    lua_getfield(L, LUA_REGISTRYINDEX, LIBS);                       /* 2: the libraries */
    if (in_app) {
        char key[BADGE_SCRIPT_MAX_PATH + 12];
        snprintf(key, sizeof key, "./%s", path);
        if (kept(L, key)) return 1;
        size_t len = 0;
        char *text = s->h.app_file ? s->h.app_file(s->app, path, &len, s->h.user) : NULL;
        if (text || !lib) {
            char chunk[BADGE_SCRIPT_MAX_PATH + 40];
            snprintf(chunk, sizeof chunk, "=%s/%s", s->app, path);
            char missing[BADGE_SCRIPT_MAX_PATH + 64];
            snprintf(missing, sizeof missing, "no %s in the app %s", path, s->app);
            return run_once(L, key, chunk, text, len, missing);
        }
    }
    if (kept(L, name)) return 1;
    char chunk[40], missing[80];
    snprintf(chunk, sizeof chunk, "=lib:%s", name);
    snprintf(missing, sizeof missing, "no library %s on this badge (Jarvis sends them)", name);
    size_t len = 0;
    char *text = s->h.lib ? s->h.lib(name, &len, s->h.user) : NULL;
    return run_once(L, name, chunk, text, len, missing);
}

/* app(name): the program is the app `name` that Jarvis installed on the badge: its memory limit
   (the manifest's memory_kb) and its main.lua, run once like use(). One app per program. */
static int l_app(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *name = luaL_checkstring(L, 1);
    luaL_argcheck(L, badge_script_name_ok(name), 1, "an app name: a-z, 0-9 and _");
    if (s->app[0] && strcmp(s->app, name)) return luaL_error(L, "this program is the app %s already", s->app);
    lua_settop(L, 1);
    lua_getfield(L, LUA_REGISTRYINDEX, LIBS);
    if (kept(L, "./main.lua")) return 1;
    int kb = s->h.app_info ? s->h.app_info(name, s->h.user) : -1;
    if (kb < 0) return luaL_error(L, "no app %s on this badge (Jarvis installs it)", name);
    snprintf(s->app, sizeof s->app, "%s", name);
    size_t want = (size_t)kb * 1024;
    if (want > BADGE_SCRIPT_MAX_APP_MEMORY) want = BADGE_SCRIPT_MAX_APP_MEMORY;
    if (want > s->cap) s->cap = want;
    size_t len = 0;
    char *text = s->h.app_file ? s->h.app_file(name, "main.lua", &len, s->h.user) : NULL;
    char chunk[64], missing[80];
    snprintf(chunk, sizeof chunk, "=%s/main.lua", name);
    snprintf(missing, sizeof missing, "the app %s has no main.lua", name);
    return run_once(L, "./main.lua", chunk, text, len, missing);
}

/* Argument idx: a path in the running app (raises outside an app; `what` comes from one). */
static const char *app_path(lua_State *L, int idx, const char *what)
{
    badge_script_t *s = self(L);
    const char *path = luaL_checkstring(L, idx);
    luaL_argcheck(L, badge_script_path_ok(path), idx, "a path in the app (letters, digits, _ - . and /)");
    if (!s->app[0]) luaL_error(L, "%s come from an app (app(name))", what);
    return path;
}

/* readfile(path) -> text | nil, error: a file of the app (levels, settings, words...). */
static int l_readfile(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *path = app_path(L, 1, "files");
    size_t len = 0;
    char *text = s->h.app_file ? s->h.app_file(s->app, path, &len, s->h.user) : NULL;
    if (!text) {
        lua_pushnil(L);
        lua_pushfstring(L, "no %s in the app %s", path, s->app);
        return 2;
    }
    if (s->used + len + 64 > s->cap) {            /* (pushlstring would raise: the text would leak) */
        free(text);
        return luaL_error(L, "readfile: %s does not fit in the program's memory", path);
    }
    lua_pushlstring(L, text, len);                 /* (fits: only a failed allocation raises) */
    free(text);
    return 1;
}

/* ------------------------------------------------------------------ gfx: the frame buffer */
enum { FB = 240 };

static uint32_t color_at(lua_State *L, int idx)
{
    if (lua_type(L, idx) == LUA_TNUMBER) return (uint32_t)luaL_checkinteger(L, idx) & 0xffffff;
    uint32_t rgb;
    if (!parse_color(luaL_checkstring(L, idx), &rgb)) luaL_argerror(L, idx, COLOR_HELP);
    return rgb;
}

static uint16_t rgb565(uint32_t rgb)
{
    return (uint16_t)(((rgb >> 8) & 0xf800) | ((rgb >> 5) & 0x07e0) | ((rgb >> 3) & 0x001f));
}

static badge_script_t *fb_of(lua_State *L)
{
    badge_script_t *s = self(L);
    if (!s->fb) {                                   /* outside the Lua heap: not in the 256 KB */
        s->fb = s->h.realloc ? s->h.realloc(NULL, FB * FB * 2) : malloc(FB * FB * 2);
        if (!s->fb) luaL_error(L, "gfx: no memory for the frame buffer");
        memset(s->fb, 0, FB * FB * 2);
        s->dx0 = s->dy0 = 0;
        s->dx1 = s->dy1 = FB;
    }
    return s;
}

static void dirty(badge_script_t *s, int x0, int y0, int x1, int y1)
{
    if (s->dx0 >= s->dx1) {
        s->dx0 = x0, s->dy0 = y0, s->dx1 = x1, s->dy1 = y1;
        return;
    }
    if (x0 < s->dx0) s->dx0 = x0;
    if (y0 < s->dy0) s->dy0 = y0;
    if (x1 > s->dx1) s->dx1 = x1;
    if (y1 > s->dy1) s->dy1 = y1;
}

/* The part of (x, y, w, h) on the buffer, false if none. */
static bool clip(lua_Integer x, lua_Integer y, lua_Integer w, lua_Integer h, int *x0, int *y0, int *x1, int *y1)
{
    lua_Integer a = x < 0 ? 0 : x, b = y < 0 ? 0 : y;
    lua_Integer c = x + w > FB ? FB : x + w, d = y + h > FB ? FB : y + h;
    if (w <= 0 || h <= 0 || a >= c || b >= d) return false;
    *x0 = (int)a, *y0 = (int)b, *x1 = (int)c, *y1 = (int)d;
    return true;
}

static int l_gfx_clear(lua_State *L)
{
    uint16_t v = rgb565(lua_isnoneornil(L, 1) ? 0 : color_at(L, 1));
    badge_script_t *s = fb_of(L);
    for (int i = 0; i < FB * FB; i++) s->fb[i] = v;
    dirty(s, 0, 0, FB, FB);
    return 0;
}

static int l_gfx_rect(lua_State *L)
{
    lua_Integer x = luaL_checkinteger(L, 1), y = luaL_checkinteger(L, 2);
    lua_Integer w = luaL_checkinteger(L, 3), h = luaL_checkinteger(L, 4);
    uint16_t v = rgb565(color_at(L, 5));
    badge_script_t *s = fb_of(L);
    int x0, y0, x1, y1;
    if (!clip(x, y, w, h, &x0, &y0, &x1, &y1)) return 0;
    for (int r = y0; r < y1; r++)
        for (int q = x0; q < x1; q++) s->fb[r * FB + q] = v;
    dirty(s, x0, y0, x1, y1);
    return 0;
}

/* gfx.pixels(x, y, w, h, data): data is w * h RGB565 pixels, little endian (a sprite, a picture) */
static int l_gfx_pixels(lua_State *L)
{
    lua_Integer x = luaL_checkinteger(L, 1), y = luaL_checkinteger(L, 2);
    lua_Integer w = luaL_checkinteger(L, 3), h = luaL_checkinteger(L, 4);
    size_t n;
    const uint8_t *p = (const uint8_t *)luaL_checklstring(L, 5, &n);
    luaL_argcheck(L, w > 0 && h > 0 && w <= FB && h <= FB && n == (size_t)(w * h * 2), 5,
                  "w * h pixels, 2 bytes each (RGB565, little endian)");
    badge_script_t *s = fb_of(L);
    int x0, y0, x1, y1;
    if (!clip(x, y, w, h, &x0, &y0, &x1, &y1)) return 0;
    for (int r = y0; r < y1; r++) {
        const uint8_t *row = p + ((size_t)(r - y) * (size_t)w + (size_t)(x0 - x)) * 2;
        for (int q = x0; q < x1; q++, row += 2) s->fb[r * FB + q] = (uint16_t)(row[0] | row[1] << 8);
    }
    dirty(s, x0, y0, x1, y1);
    return 0;
}

/* ---- pictures of the app (gfx.load, gfx.image): decoded once, held by path, the least recently
   used let go when they would pass IMAGE_BYTES. */
static void *image_mem(void *p, size_t n, void *u)
{
    badge_script_t *s = u;
    if (!n) {
        if (s->h.realloc) s->h.realloc(p, 0);
        else free(p);
        return NULL;
    }
    return s->h.realloc ? s->h.realloc(NULL, n) : malloc(n);
}

static void image_drop(badge_script_t *s, image_t *im)
{
    if (!im->path[0]) return;
    image_mem(im->img.px, 0, s);
    s->image_bytes -= im->bytes;
    memset(im, 0, sizeof *im);
}

static void images_clear(badge_script_t *s)
{
    for (int i = 0; i < MAX_IMAGES; i++) image_drop(s, &s->images[i]);
    s->image_bytes = 0;
}

/* The picture at `path` of the running app, decoded; NULL with *why. */
static image_t *image_get(badge_script_t *s, const char *path, const char **why)
{
    image_t *free_slot = NULL;
    for (int i = 0; i < MAX_IMAGES; i++) {
        image_t *im = &s->images[i];
        if (im->path[0] && !strcmp(im->path, path)) {
            im->used = ++s->image_clock;
            return im;
        }
        if (!im->path[0] && !free_slot) free_slot = im;
    }
    size_t len = 0;
    char *data = s->h.app_file ? s->h.app_file(s->app, path, &len, s->h.user) : NULL;
    if (!data) {
        *why = "no such file in the app";
        return NULL;
    }
    int w = 0, h = 0;
    if (!media_image_size((const uint8_t *)data, len, &w, &h)) {
        free(data);
        *why = "not a picture (JPEG or the app builder's sprite)";
        return NULL;
    }
    media_image_t img;
    const char *err = media_image_decode((const uint8_t *)data, len, image_mem, s, &img);
    free(data);
    if (err) {
        *why = err;
        return NULL;
    }
    size_t bytes = (size_t)img.w * img.h * (img.alpha ? 3 : 2);
    while (s->image_bytes + bytes > IMAGE_BYTES || !free_slot) {          /* room: the oldest go */
        image_t *old = NULL;
        for (int i = 0; i < MAX_IMAGES; i++)
            if (s->images[i].path[0] && (!old || s->images[i].used < old->used)) old = &s->images[i];
        if (!old) break;
        image_drop(s, old);
        if (!free_slot) free_slot = old;
    }
    if (!free_slot || s->image_bytes + bytes > IMAGE_BYTES) {
        image_mem(img.px, 0, s);
        *why = "the picture does not fit in the pictures' memory (2 MB)";
        return NULL;
    }
    snprintf(free_slot->path, sizeof free_slot->path, "%s", path);
    free_slot->img = img;
    free_slot->bytes = bytes;
    free_slot->used = ++s->image_clock;
    s->image_bytes += bytes;
    return free_slot;
}

/* gfx.load(path) -> w, h | nil, error: decode it now (at the start: no pause later). */
static int l_gfx_load(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *path = app_path(L, 1, "pictures"), *why = NULL;
    image_t *im = image_get(s, path, &why);
    if (!im) {
        lua_pushnil(L);
        lua_pushfstring(L, "%s: %s", path, why);
        return 2;
    }
    lua_pushinteger(L, im->img.w);
    lua_pushinteger(L, im->img.h);
    return 2;
}

/* Draw the part sx, sy, sw, sh of picture g with its top-left at x, y (clipped; transparent parts
   let what is below show). false: a number out of range. */
static bool blit(badge_script_t *s, const media_image_t *g, lua_Integer x, lua_Integer y, lua_Integer sx,
                 lua_Integer sy, lua_Integer sw, lua_Integer sh)
{
    lua_Integer far = 1 << 20;                             /* (no overflow in what follows) */
    if (x < -far || x > far || y < -far || y > far || sx < -far || sx > far || sy < -far || sy > far ||
        sw < -far || sw > far || sh < -far || sh > far)
        return false;
    if (sx < 0) sw += sx, x -= sx, sx = 0;                 /* the part inside the picture */
    if (sy < 0) sh += sy, y -= sy, sy = 0;
    if (sx + sw > g->w) sw = g->w - sx;
    if (sy + sh > g->h) sh = g->h - sy;
    int x0, y0, x1, y1;
    if (sw > 0 && sh > 0 && clip(x, y, sw, sh, &x0, &y0, &x1, &y1)) {
        for (int r = y0; r < y1; r++) {
            size_t at = (size_t)(sy + r - y) * g->w + (size_t)(sx + x0 - x);
            const uint16_t *src = g->px + at;
            uint16_t *dst = s->fb + r * FB + x0;
            if (!g->alpha) {
                memcpy(dst, src, (size_t)(x1 - x0) * 2);
                continue;
            }
            const uint8_t *a = g->alpha + at;
            for (int q = x0; q < x1; q++, src++, dst++, a++) {
                if (*a == 255) {
                    *dst = *src;
                } else if (*a) {                           /* blend each channel: a / 256 of src */
                    unsigned k = *a + 1u, j = 256u - k, p = *src, d = *dst;
                    unsigned rb = (((p & 0xf81f) * k + (d & 0xf81f) * j) >> 8) & 0xf81f;
                    unsigned gg = (((p & 0x07e0) * k + (d & 0x07e0) * j) >> 8) & 0x07e0;
                    *dst = (uint16_t)(rb | gg);
                }
            }
        }
        dirty(s, x0, y0, x1, y1);
    }
    return true;
}

/* gfx.image(path, x, y [, sx, sy, sw, sh]) -> w, h: the picture (or the part sx, sy, sw, sh of it:
   a sprite sheet) with its top-left at x, y; transparent parts let what is below show. */
static int l_gfx_image(lua_State *L)
{
    const char *path = app_path(L, 1, "pictures"), *why = NULL;
    lua_Integer x = luaL_checkinteger(L, 2), y = luaL_checkinteger(L, 3);
    badge_script_t *s = fb_of(L);
    image_t *im = image_get(s, path, &why);
    if (!im) return luaL_error(L, "gfx.image %s: %s", path, why);
    const media_image_t *g = &im->img;
    lua_Integer sx = luaL_optinteger(L, 4, 0), sy = luaL_optinteger(L, 5, 0);
    if (!blit(s, g, x, y, sx, sy, luaL_optinteger(L, 6, g->w - sx), luaL_optinteger(L, 7, g->h - sy)))
        return luaL_error(L, "gfx.image: a number out of range");
    lua_pushinteger(L, g->w);
    lua_pushinteger(L, g->h);
    return 2;
}

/* ---- sounds of the app (sound.play): the host's mixer plays them; it reports each end as the
   event "sound_done" (dispatch_p keeps the ids playing). */
static int *sound_slot(badge_script_t *s, int id)  /* the program's sound id (0: a free slot), NULL: none */
{
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++)
        if (s->sounds[i] == id) return &s->sounds[i];
    return NULL;
}

/* The options of sound.play / video.play at idx: {volume = 0..100 (100), loop = bool (false),
   sound = bool (true)}. */
typedef struct {
    int volume;
    bool loop, sound;
} play_opts_t;

static play_opts_t play_opts(lua_State *L, int idx)
{
    play_opts_t o = {.volume = 100, .sound = true};
    if (lua_isnoneornil(L, idx)) return o;
    luaL_checktype(L, idx, LUA_TTABLE);
    lua_getfield(L, idx, "volume");
    o.volume = (int)luaL_optinteger(L, -1, 100);
    lua_getfield(L, idx, "loop");
    o.loop = lua_toboolean(L, -1);
    lua_getfield(L, idx, "sound");
    o.sound = lua_isnil(L, -1) || lua_toboolean(L, -1);
    lua_pop(L, 3);
    return o;
}

/* sound.play(path [, {volume = 0..100, loop = bool}]) -> id | nil, error */
static int l_sound_play(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *path = app_path(L, 1, "sounds");
    play_opts_t o = play_opts(L, 2);
    if (!s->h.sound_play) {
        lua_pushnil(L);
        lua_pushstring(L, "this badge plays no sounds");
        return 2;
    }
    int *slot = sound_slot(s, 0);
    size_t len = 0;
    char *file = slot && s->h.app_file ? s->h.app_file(s->app, path, &len, s->h.user) : NULL;
    const char *why = !slot ? "4 sounds at once at most" : !file ? "no such file in the app" : NULL;
    if (!why && len > MAX_SOUND) why = "a sound is at most 2 MB (about 4 minutes)";
    int id = 0;
    if (why) free(file);
    else id = s->h.sound_play(file, len, o.volume, o.loop, &why, s->h.user);     /* (it owns the file now) */
    if (!id) {
        lua_pushnil(L);
        lua_pushfstring(L, "%s: %s", path, why ? why : "it does not play");
        return 2;
    }
    *slot = id;
    lua_pushinteger(L, id);
    return 1;
}

/* sound.stop([id]): one sound, or all of them */
static int l_sound_stop(lua_State *L)
{
    badge_script_t *s = self(L);
    int id = (int)luaL_optinteger(L, 1, 0);
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++) {          /* (not the video's sound track) */
        if (!s->sounds[i] || (id && s->sounds[i] != id)) continue;
        if (s->h.sound_stop) s->h.sound_stop(s->sounds[i], s->h.user);
        s->sounds[i] = 0;
    }
    return 0;
}

/* sound.playing([id]) -> bool: that sound, or any */
static int l_sound_playing(lua_State *L)
{
    badge_script_t *s = self(L);
    int id = (int)luaL_optinteger(L, 1, 0);
    bool yes = false;
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++) yes |= s->sounds[i] && (!id || s->sounds[i] == id);
    lua_pushboolean(L, yes);
    return 1;
}

/* ---- the app's video (video.play, gfx.video): the file stays in flash; gfx.video reads and
   decodes the frame due now (only when it changed). Its clock is its sound track's, as the speaker
   plays it (so it pauses with the sound while Jarvis speaks), or the badge's clock when silent. */
static void video_close(badge_script_t *s)
{
    if (s->video.sound && s->h.sound_stop) s->h.sound_stop(s->video.sound, s->h.user);
    image_mem(s->video.index, 0, s);
    image_mem(s->video.jpeg, 0, s);
    image_mem(s->video.px, 0, s);
    memset(&s->video, 0, sizeof s->video);
}

static uint32_t video_clock(badge_script_t *s)
{
    uint32_t now = now_ms(s);
    if (s->video.sound) {
        int ms = s->h.sound_ms ? s->h.sound_ms(s->video.sound, s->h.user) : -1;
        if (ms >= 0) {
            s->video.base_ms = (uint32_t)ms, s->video.base_at = now;
            return (uint32_t)ms;
        }
        s->video.sound = 0;                        /* it ended (the last of it is still queued) */
    }
    return s->video.base_ms + (now - s->video.base_at);
}

/* n bytes of the video's file from `at`; false when they could not be read. */
static bool video_read(badge_script_t *s, uint32_t at, void *buf, size_t n)
{
    return s->h.app_read && s->h.app_read(s->app, s->video.path, at, buf, n, s->h.user) == (long)n;
}

/* Open the video at path (closing the one before). NULL, or why not. */
static const char *video_open(badge_script_t *s, const char *path)
{
    video_close(s);
    if (!s->h.app_read) return "this badge plays no videos";
    long size = s->h.app_read(s->app, path, 0, NULL, 0, s->h.user);
    if (size < 0) return "no such file in the app";
    snprintf(s->video.path, sizeof s->video.path, "%s", path);
    uint8_t head[MEDIA_VIDEO_HEADER];
    media_video_t *v = &s->video.v;
    if (!video_read(s, 0, head, sizeof head)) return "not a video (the app builder converts them)";
    const char *why = media_video_parse(head, (size_t)size, v);
    if (why) return why;
    size_t n = ((size_t)v->frames + 1) * 4, largest = 0;
    s->video.index = image_mem(NULL, n, s);
    if (!s->video.index) return "no memory for the video";
    if (!video_read(s, MEDIA_VIDEO_HEADER, s->video.index, n)) return "a damaged video (cut short)";
    if ((why = media_video_index(v, s->video.index, &largest))) return why;
    s->video.jpeg = image_mem(NULL, largest, s);
    s->video.px = image_mem(NULL, (size_t)v->w * v->h * 2, s);
    if (!s->video.jpeg || !s->video.px) return "no memory for the video";
    memset(s->video.px, 0, (size_t)v->w * v->h * 2);
    s->video.shown = -1;
    return NULL;
}

/* Start the open video's sound track on the host's mixer. NULL, or why not. */
static const char *video_sound(badge_script_t *s, play_opts_t o)
{
    const media_video_t *v = &s->video.v;
    if (!o.sound || !v->audio_len || !s->h.sound_play) return NULL;          /* (silent) */
    if (v->audio_len > MAX_SOUND) return "its sound is over 2 MB";
    void *file = s->h.realloc ? s->h.realloc(NULL, v->audio_len) : malloc(v->audio_len);
    if (!file) return "no memory for its sound";
    if (!video_read(s, v->audio_at, file, v->audio_len)) {
        free(file);
        return "a damaged video (its sound)";
    }
    const char *why = NULL;
    s->video.sound = s->h.sound_play(file, v->audio_len, o.volume, o.loop, &why, s->h.user);   /* (it owns the file) */
    return s->video.sound ? NULL : why ? why : "its sound does not play";
}

/* video.play(path [, {loop = bool, volume = 0..100, sound = bool}]) -> id, w, h | nil, error */
static int l_video_play(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *path = app_path(L, 1, "videos");
    play_opts_t o = play_opts(L, 2);
    const char *why = video_open(s, path);
    if (!why) why = video_sound(s, o);
    const media_video_t *v = &s->video.v;
    if (why) {
        video_close(s);
        lua_pushnil(L);
        lua_pushfstring(L, "%s: %s", path, why);
        return 2;
    }
    s->video.id = ++s->next_video;
    if (s->next_video >= 0x3fffffff) s->next_video = 0;
    s->video.loop = o.loop;
    s->video.base_ms = 0, s->video.base_at = now_ms(s);
    lua_pushinteger(L, s->video.id);
    lua_pushinteger(L, v->w);
    lua_pushinteger(L, v->h);
    return 3;
}

/* video.stop([id]) */
static int l_video_stop(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_Integer id = luaL_optinteger(L, 1, 0);
    if (s->video.id && (!id || id == s->video.id)) video_close(s);
    return 0;
}

/* video.playing([id]) -> bool: still going (not ended, not stopped) */
static int l_video_playing(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_Integer id = luaL_optinteger(L, 1, 0);
    lua_pushboolean(L, s->video.id && !s->video.ended && (!id || id == s->video.id));
    return 1;
}

/* gfx.video(id, x, y) -> w, h: the video's frame due now with its top-left at x, y (the last one
   once it ended); nil when there is no such video (stopped, or another one started). */
static int l_gfx_video(lua_State *L)
{
    lua_Integer id = luaL_checkinteger(L, 1), x = luaL_checkinteger(L, 2), y = luaL_checkinteger(L, 3);
    badge_script_t *s = fb_of(L);
    if (!s->video.id || id != s->video.id) {
        lua_pushnil(L);
        return 1;
    }
    const media_video_t *v = &s->video.v;
    uint32_t f = s->video.ended ? v->frames - 1 : media_video_frame_at(v, video_clock(s), s->video.loop);
    if ((int32_t)f != s->video.shown) {
        uint32_t at = s->video.index[f], n = s->video.index[f + 1] - at;
        const char *why = video_read(s, at, s->video.jpeg, n) ? NULL : "it could not be read";
        if (!why) why = media_image_decode_into(s->video.jpeg, n, s->video.px, v->w, v->h);
        if (why) return luaL_error(L, "gfx.video %s: frame %d: %s", s->video.path, (int)f, why);
        s->video.shown = (int32_t)f;
    }
    const media_image_t frame = {.w = v->w, .h = v->h, .px = s->video.px};
    if (!blit(s, &frame, x, y, 0, 0, v->w, v->h)) return luaL_error(L, "gfx.video: a number out of range");
    lua_pushinteger(L, v->w);
    lua_pushinteger(L, v->h);
    return 2;
}

/* gfx.text(x, y, text, color [, size [, align]]) -> width. align "center" / "right": x is the
   middle / the right end. */
static int l_gfx_text(lua_State *L)
{
    lua_Integer x = luaL_checkinteger(L, 1), y = luaL_checkinteger(L, 2);
    const char *t = luaL_checkstring(L, 3);
    uint32_t rgb = color_at(L, 4);
    int size = luaL_optinteger(L, 5, 16) >= 24 ? 32 : 16;
    static const char *const ALIGN[] = {"left", "center", "right", NULL};
    int align = luaL_checkoption(L, 6, "left", ALIGN);
    badge_script_t *s = fb_of(L);
    if (!s->h.text || !*t) {
        lua_pushinteger(L, 0);
        return 1;
    }
    char buf[256];
    snprintf(buf, sizeof buf, "%s", t);
    utf8_clean(buf);
    int w = s->h.text(NULL, 0, 0, buf, 0, size, s->h.user);
    lua_Integer left = align == 1 ? x - w / 2 : align == 2 ? x - w : x;
    if (left < FB && left + w > 0 && y < FB && y > -48) {
        s->h.text(s->fb, (int)left, (int)y, buf, rgb, size, s->h.user);
        int x0, y0, x1, y1;
        if (clip(left, y, w, size == 32 ? 40 : 22, &x0, &y0, &x1, &y1)) dirty(s, x0, y0, x1, y1);
    }
    lua_pushinteger(L, w);
    return 1;
}

static int l_gfx_present(lua_State *L)
{
    badge_script_t *s = fb_of(L);
    s->held_draw = true;                            /* (the face comes back when the script goes) */
    if (s->dx0 >= s->dx1) return 0;
    if (s->h.present) s->h.present(s->fb, s->dx0, s->dy0, s->dx1, s->dy1, s->h.user);
    s->dx0 = s->dx1 = 0;
    if (s->touch.at != s->touch.seen) {             /* a touch shown: how long it took to here */
        s->perf.touch_ms = now_ms(s) - s->touch.at;
        s->touch.seen = s->touch.at;
    }
    return 0;
}

static int l_gfx_face(lua_State *L)
{
    badge_script_t *s = self(L);
    if (s->h.fb_face) s->h.fb_face(lua_toboolean(L, 1), s->h.user);
    return 0;
}

static int l_gfx_release(lua_State *L)
{
    badge_script_t *s = self(L);
    s->held_draw = false;
    if (s->h.draw) s->h.draw(NULL, s->h.user);
    return 0;
}

static int l_touch(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_pushboolean(L, s->touch.down);
    lua_pushinteger(L, s->touch.x);
    lua_pushinteger(L, s->touch.y);
    return 3;
}

static int l_imu(lua_State *L)
{
    badge_script_t *s = self(L);
    float v[10];
    if (!s->h.imu || !s->h.imu(v, s->h.user)) {
        lua_pushnil(L);
        return 1;
    }
    luaL_checkstack(L, 10, NULL);
    for (int i = 0; i < 9; i++) lua_pushnumber(L, v[i]);
    lua_pushboolean(L, v[9] != 0);
    return 10;
}

static int l_perf(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_createtable(L, 0, 9);
    lua_pushnumber(L, s->perf.fps);
    lua_setfield(L, -2, "fps");
    lua_pushnumber(L, s->perf.lua_ms);
    lua_setfield(L, -2, "lua_ms");
    lua_pushnumber(L, s->perf.max_lua_ms);
    lua_setfield(L, -2, "max_lua_ms");
    lua_pushinteger(L, s->perf.frames);
    lua_setfield(L, -2, "frames");
    lua_pushinteger(L, s->perf.over);
    lua_setfield(L, -2, "over");
    lua_pushinteger(L, s->perf.touch_ms);
    lua_setfield(L, -2, "touch_ms");
    lua_pushnumber(L, s->perf.screen_us / 1000.0);
    lua_setfield(L, -2, "screen_ms");
    lua_pushinteger(L, (lua_Integer)(s->used / 1024));
    lua_setfield(L, -2, "memory_kb");
    lua_pushinteger(L, (lua_Integer)(s->image_bytes / 1024));
    lua_setfield(L, -2, "image_kb");
    return 1;
}

static int l_hooks(lua_State *L)               /* the prelude hands over its internals, once */
{
    badge_script_t *s = self(L);
    luaL_checktype(L, 1, LUA_TTABLE);
    lua_pushvalue(L, 1);
    s->sys = luaL_ref(L, LUA_REGISTRYINDEX);
    lua_pushnil(L);
    lua_setglobal(L, "_hooks");
    return 0;
}

static const char PRELUDE[] =
    "local call = _call _call = nil\n"
    "function say(text) return call('say', {text = tostring(text)}) end\n"
    "function ask(prompt, fn) return call('ask', {prompt = tostring(prompt)}, fn) end\n"
    "function jarvis(tool, args, fn) return call('tool', {name = tostring(tool), args = args or {}}, fn) end\n"
    "function clock(fn) return call('clock', {}, fn) end\n"
    "function remember(key, value) return call('remember', {key = tostring(key), value = value}) end\n"
    "function recall(key, fn) return call('recall', {key = tostring(key)}, fn) end\n"
    "function fetch(url, fn) return call('fetch', {url = tostring(url)}, fn) end\n"
    "function tell(text) return call('turn', {text = tostring(text)}) end\n"
    "function status(text) return call('status', {text = text ~= nil and tostring(text) or nil}) end\n"
    "function picture(source, fn)\n"
    "  if source == nil then draw(nil) return true end\n"
    "  draw({{'fill', 'black'}})\n"                     /* the screen is the script's until draw(nil) */
    "  local ok = call('picture', {source = tostring(source)}, fn)\n"
    "  if not ok then draw(nil) end\n"                   /* not sent (offline): give the face back */
    "  return ok\n"
    "end\n"
    /* command(): a tool for Jarvis's language model, which calls fn(details) and gets its result */
    "local commands, dirty = {}, true\n"
    "local function sync()\n"
    "  if not dirty then return end\n"
    "  local list = {}\n"
    "  for name, c in pairs(commands) do list[#list + 1] = {name = name, description = c.d} end\n"
    "  if call('commands', {list = list}) then dirty = false end\n"
    "end\n"
    "function command(name, description, fn)\n"
    "  if type(name) ~= 'string' or not name:match('^[a-z][a-z0-9_]*$') or #name > 24 then\n"
    "    error('command name: a-z, 0-9 and _, starting with a letter, 24 at most', 2) end\n"
    "  if description == nil and fn == nil then commands[name] = nil else\n"
    "    if type(description) ~= 'string' or type(fn) ~= 'function' then\n"
    "      error('command(name, description, fn)', 2) end\n"
    "    local n = 0 for _ in pairs(commands) do n = n + 1 end\n"
    "    if not commands[name] and n >= 8 then error('8 commands at most', 2) end\n"
    "    commands[name] = {d = description:sub(1, 300), fn = fn} end\n"
    "  dirty = true sync()\n"
    "end\n"
    "local function invoke(id, name, args)\n"
    "  local c = commands[name]\n"
    "  if not c then call('result', {id = id, ok = false, error = 'no such command: ' .. tostring(name)}) return end\n"
    "  local ok, r = pcall(c.fn, args)\n"
    "  if ok then call('result', {id = id, ok = true, result = r})\n"
    "  else call('result', {id = id, ok = false, error = tostring(r)}) end\n"
    "end\n"
    "_hooks({sync = function() dirty = true sync() end, invoke = invoke})\n";

/* pcall, xpcall and coroutine.resume catch errors, so a script could catch "ran too long" and
   carry on forever. These versions pass that one error on. */
static int rethrow_if_over(lua_State *L)
{
    if (self(L)->over_steps) return luaL_error(L, "script ran too long");
    return 0;
}

static int l_pcall(lua_State *L)
{
    luaL_checkany(L, 1);
    int n = lua_gettop(L);
    int r = lua_pcall(L, n - 1, LUA_MULTRET, 0);
    rethrow_if_over(L);
    lua_pushboolean(L, r == LUA_OK);
    lua_insert(L, 1);
    return lua_gettop(L);
}

static int l_xpcall(lua_State *L)
{
    int n = lua_gettop(L);
    luaL_checktype(L, 2, LUA_TFUNCTION);
    lua_pushvalue(L, 1);                     /* f, msgh, args..., f */
    lua_rotate(L, 3, 1);                     /* f, msgh, f, args... */
    int r = lua_pcall(L, n - 2, LUA_MULTRET, 2);
    rethrow_if_over(L);
    lua_pushboolean(L, r == LUA_OK);
    lua_replace(L, 1);                       /* status, msgh, results... */
    lua_remove(L, 2);
    return lua_gettop(L);
}

static int l_resume(lua_State *L)
{
    int n = lua_gettop(L);
    lua_pushvalue(L, lua_upvalueindex(1));   /* the real coroutine.resume */
    lua_insert(L, 1);
    lua_call(L, n, LUA_MULTRET);
    rethrow_if_over(L);
    return lua_gettop(L);
}

/* In a protected call: it allocates. */
static int open_sandbox(lua_State *L)
{
    badge_script_t *s = self(L);
    static const luaL_Reg libs[] = {
        {LUA_GNAME, luaopen_base},          {LUA_STRLIBNAME, luaopen_string}, {LUA_TABLIBNAME, luaopen_table},
        {LUA_MATHLIBNAME, luaopen_math},    {LUA_UTF8LIBNAME, luaopen_utf8},  {LUA_COLIBNAME, luaopen_coroutine},
        {NULL, NULL},
    };
    for (const luaL_Reg *l = libs; l->func; l++) {
        luaL_requiref(L, l->name, l->func, 1);
        lua_pop(L, 1);
    }
    static const char *const removed[] = {"dofile", "loadfile", "load", "collectgarbage", NULL};
    for (const char *const *r = removed; *r; r++) {
        lua_pushnil(L);
        lua_setglobal(L, *r);
    }
    lua_getglobal(L, "string");
    lua_pushnil(L);
    lua_setfield(L, -2, "dump");            /* bytecode out; and load is gone, so none comes in */
    lua_pop(L, 1);
    static const luaL_Reg api[] = {
        {"print", l_print}, {"now", l_now},   {"after", l_after}, {"every", l_every}, {"cancel", l_cancel},
        {"on", l_on},       {"face", l_face}, {"light", l_light}, {"send", l_send},   {"show", l_show},
        {"draw", l_draw},   {"tone", l_tone}, {"melody", l_melody}, {"battery", l_battery}, {"_call", l_call},
        {"brightness", l_brightness}, {"mic_level", l_mic_level}, {"voice_level", l_voice_level}, {"_hooks", l_hooks}, {"use", l_use},
        {"touch", l_touch}, {"perf", l_perf}, {"imu", l_imu}, {"app", l_app}, {"readfile", l_readfile},
        {NULL, NULL},
    };
    lua_pushglobaltable(L);
    luaL_setfuncs(L, api, 0);
    static const luaL_Reg gfx[] = {
        {"clear", l_gfx_clear}, {"rect", l_gfx_rect}, {"pixels", l_gfx_pixels}, {"text", l_gfx_text},
        {"present", l_gfx_present}, {"release", l_gfx_release}, {"face", l_gfx_face}, {"image", l_gfx_image}, {"load", l_gfx_load},
        {"video", l_gfx_video}, {NULL, NULL},
    };
    luaL_newlib(L, gfx);
    lua_setfield(L, -2, "gfx");
    static const luaL_Reg sound[] = {
        {"play", l_sound_play}, {"stop", l_sound_stop}, {"playing", l_sound_playing}, {NULL, NULL},
    };
    luaL_newlib(L, sound);
    lua_setfield(L, -2, "sound");
    static const luaL_Reg video[] = {
        {"play", l_video_play}, {"stop", l_video_stop}, {"playing", l_video_playing}, {NULL, NULL},
    };
    luaL_newlib(L, video);
    lua_setfield(L, -2, "video");
    lua_pushcfunction(L, l_pcall);
    lua_setfield(L, -2, "pcall");
    lua_pushcfunction(L, l_xpcall);
    lua_setfield(L, -2, "xpcall");
    lua_pop(L, 1);
    lua_getglobal(L, "coroutine");
    lua_getfield(L, -1, "resume");
    lua_pushcclosure(L, l_resume, 1);
    lua_setfield(L, -2, "resume");
    lua_pop(L, 1);
    lua_newtable(L);
    s->handlers = luaL_ref(L, LUA_REGISTRYINDEX);
    lua_newtable(L);
    lua_setfield(L, LUA_REGISTRYINDEX, LIBS);
    if (luaL_loadbufferx(L, PRELUDE, sizeof PRELUDE - 1, "=prelude", "t") != LUA_OK) return lua_error(L);
    lua_call(L, 0, 0);
    return 0;
}

/* ------------------------------------------------------------------ lifecycle */
badge_script_t *badge_script_new(const badge_script_host_t *host)
{
    badge_script_t *s = calloc(1, sizeof *s);
    if (!s) return NULL;
    s->h = *host;
    if (!s->h.mem_limit) s->h.mem_limit = 256 * 1024;
    if (!s->h.step_limit) s->h.step_limit = 2000000;
    s->limit = s->h.step_limit;
    return s;
}

static void unload(badge_script_t *s)
{
    if (s->L) {
        lua_close(s->L);
        s->L = NULL;
    }
    memset(s->timers, 0, sizeof s->timers);
    memset(s->calls, 0, sizeof s->calls);          /* their functions went with the state */
    memset(&s->perf, 0, sizeof s->perf);
    images_clear(s);
    s->app[0] = 0;
    if (s->fb) {                                   /* a new script starts with a black buffer */
        memset(s->fb, 0, FB * FB * 2);
        s->dx0 = s->dy0 = 0;
        s->dx1 = s->dy1 = FB;
    }
    if (s->held_face && s->h.face) s->h.face(NULL, s->h.user);
    if (s->held_light && s->h.light) s->h.light(BADGE_SCRIPT_NO_STYLE, 0, s->h.user);
    if (s->held_show && s->h.show) s->h.show(NULL, 0, 0, s->h.user);
    if (s->held_draw && s->h.draw) s->h.draw(NULL, s->h.user);
    if (s->held_brightness && s->h.brightness) s->h.brightness(-1, s->h.user);
    video_close(s);                                /* its video and sounds go with it */
    for (int i = 0; i < MEDIA_MIXER_VOICES; i++) {
        if (s->sounds[i] && s->h.sound_stop) s->h.sound_stop(s->sounds[i], s->h.user);
        s->sounds[i] = 0;
    }
    s->held_face = s->held_light = s->held_show = s->held_draw = s->held_brightness = false;
    s->name[0] = 0;
}

static bool pop_event(badge_script_t *s, event_t *out);

const char *badge_script_load(badge_script_t *s, const char *name, const char *code)
{
    unload(s);
    event_t e;
    while (pop_event(s, &e)) ev_free(s, e.args);     /* events for the old script */
    s->err[0] = 0;
    if (!code || !*code) return NULL;
    size_t len = strlen(code);
    if (len > BADGE_SCRIPT_MAX_CODE) {
        snprintf(s->err, sizeof s->err, "script too large (%u bytes, at most %d)", (unsigned)len, BADGE_SCRIPT_MAX_CODE);
        return s->err;
    }
    s->used = 0;
    s->cap = s->h.mem_limit;
    s->L = lua_newstate(alloc, s);
    if (!s->L) {
        snprintf(s->err, sizeof s->err, "no memory for the script");
        return s->err;
    }
    snprintf(s->name, sizeof s->name, "%s", name && *name ? name : "main");
    lua_sethook(s->L, hook, LUA_MASKCOUNT, HOOK_EVERY);
    lua_gc(s->L, LUA_GCGEN, 0, 0);                  /* short pauses: frames should not stutter */
    s->send_tokens = SEND_BURST;
    s->send_tokens_ms = now_ms(s);
    lua_pushcfunction(s->L, open_sandbox);
    if (!call(s, 0, "start")) {
        char keep[256];
        snprintf(keep, sizeof keep, "%s", s->err);
        unload(s);
        snprintf(s->err, sizeof s->err, "%s", keep);
        return s->err;
    }
    /* Source text only ("t"): never precompiled bytecode, which can break the VM's safety. */
    if (luaL_loadbufferx(s->L, code, len, s->name, "t") != LUA_OK) {
        snprintf(s->err, sizeof s->err, "%s", lua_tostring(s->L, -1));
        logf_(s, "script %s: %s", s->name, s->err);
        if (s->h.error) s->h.error(s->err, s->h.user);
        char keep[256];
        snprintf(keep, sizeof keep, "%s", s->err);
        unload(s);
        snprintf(s->err, sizeof s->err, "%s", keep);
        return s->err;
    }
    if (!call(s, 0, "load")) {
        char keep[256];
        snprintf(keep, sizeof keep, "%s", s->err);
        unload(s);
        snprintf(s->err, sizeof s->err, "%s", keep);
        return s->err;
    }
    logf_(s, "script %s running (%u bytes of Lua, %u KB memory)", s->name, (unsigned)len, (unsigned)(s->used / 1024));
    badge_script_event(s, "start", NULL);
    return NULL;
}

void badge_script_event(badge_script_t *s, const char *name, const char *args_json)
{
    if (s->h.lock) s->h.lock(s->h.user);
    if (s->q_len < MAX_EVENTS) {
        event_t *e = &s->queue[(s->q_head + s->q_len) % MAX_EVENTS];
        snprintf(e->name, sizeof e->name, "%s", name);
        e->args = args_json ? ev_dup(s, args_json) : NULL;
        s->q_len++;
    }
    if (s->h.unlock) s->h.unlock(s->h.user);
}

static bool pop_event(badge_script_t *s, event_t *out)
{
    bool got = false;
    if (s->h.lock) s->h.lock(s->h.user);
    if (s->q_len) {
        *out = s->queue[s->q_head];
        s->q_head = (s->q_head + 1) % MAX_EVENTS;
        s->q_len--;
        got = true;
    }
    if (s->h.unlock) s->h.unlock(s->h.user);
    return got;
}

/* The event's handler with its arguments, in a protected call: looking it up and turning the JSON
   into Lua allocate, and the script's memory may be full. Arguments: the event name, the parsed
   JSON array (or NULL), as light userdata; the caller frees the JSON. */
static int dispatch_p(lua_State *L)
{
    badge_script_t *s = self(L);
    const char *name = lua_touserdata(L, 1);
    const cJSON *a = lua_touserdata(L, 2);
    lua_settop(L, 0);
    if (!strcmp(name, "_reply")) {                 /* [id, ok, data]: an answer from Jarvis */
        const cJSON *id = cJSON_GetArrayItem(a, 0), *ok = cJSON_GetArrayItem(a, 1), *data = cJSON_GetArrayItem(a, 2);
        for (int i = 0; i < MAX_CALLS; i++) {
            if (!s->calls[i].id || !cJSON_IsNumber(id) || s->calls[i].id != id->valueint) continue;
            lua_rawgeti(L, LUA_REGISTRYINDEX, s->calls[i].ref);
            luaL_unref(L, LUA_REGISTRYINDEX, s->calls[i].ref);
            s->calls[i].id = 0;
            if (cJSON_IsTrue(ok)) {
                push_json(L, data, 0);
                lua_call(L, 1, 0);
            } else {
                lua_pushnil(L);
                lua_pushstring(L, cJSON_IsString(data) ? data->valuestring : "failed");
                lua_call(L, 2, 0);
            }
            break;
        }
        return 0;
    }
    if (!strcmp(name, "sound_done")) {            /* [id]: the host's mixer finished one */
        const cJSON *id = cJSON_GetArrayItem(a, 0);
        int *slot = cJSON_IsNumber(id) && id->valueint ? sound_slot(s, id->valueint) : NULL;
        if (!slot) return 0;                       /* (the video's track, a sound of an earlier program, or stopped) */
        *slot = 0;
    }
    if (!strcmp(name, "_invoke")) {                /* [id, name, args]: Jarvis runs one of the script's commands */
        lua_rawgeti(L, LUA_REGISTRYINDEX, s->sys);
        lua_getfield(L, -1, "invoke");
        lua_remove(L, -2);
        int k = 0;
        for (const cJSON *x = cJSON_IsArray(a) ? a->child : NULL; x && k < 3; x = x->next, k++) push_json(L, x, 0);
        lua_call(L, k, 0);
        return 0;
    }
    if (!strcmp(name, "link")) {                   /* online again: tell Jarvis the commands */
        const cJSON *st = cJSON_GetArrayItem(a, 0);
        if (cJSON_IsString(st) && !strcmp(st->valuestring, "online")) {
            lua_rawgeti(L, LUA_REGISTRYINDEX, s->sys);
            lua_getfield(L, -1, "sync");
            lua_call(L, 0, 0);
            lua_settop(L, 0);
        }
    }
    lua_rawgeti(L, LUA_REGISTRYINDEX, s->handlers);
    lua_getfield(L, -1, name);
    if (!lua_isfunction(L, -1)) return 0;
    lua_remove(L, 1);
    int n = 0;
    if (cJSON_IsArray(a)) {
        n = cJSON_GetArraySize(a);
        luaL_checkstack(L, n + 3, "too many event arguments");
        for (const cJSON *x = a->child; x; x = x->next) push_json(L, x, 0);
    }
    lua_call(L, n, 0);
    return 0;
}

static void dispatch(badge_script_t *s, const event_t *e)
{
    char what[32];
    snprintf(what, sizeof what, "on %s", e->name);
    cJSON *a = e->args ? cJSON_Parse(e->args) : NULL;
    lua_pushcfunction(s->L, dispatch_p);
    lua_pushlightuserdata(s->L, (void *)e->name);
    lua_pushlightuserdata(s->L, a);
    call(s, 2, what);
    cJSON_Delete(a);
}

void badge_script_tick(badge_script_t *s)
{
    event_t e;
    while (pop_event(s, &e)) {
        if (s->L) dispatch(s, &e);
        ev_free(s, e.args);
    }
    if (!s->L) return;
    uint32_t now = now_ms(s);
    for (int i = 0; i < MAX_CALLS && s->L; i++) {   /* no answer for a minute: tell the script */
        if (!s->calls[i].id || now - s->calls[i].at < CALL_TIMEOUT_MS) continue;
        char args[48];
        snprintf(args, sizeof args, "[%d,false,\"timeout\"]", s->calls[i].id);
        event_t e = {.name = "_reply", .args = args};
        dispatch(s, &e);
    }
    if (s->video.id && !s->video.loop && !s->video.ended &&
        video_clock(s) >= media_video_ms(&s->video.v)) {          /* the video ended: tell the script */
        s->video.ended = true;
        char args[24];
        snprintf(args, sizeof args, "[%d]", s->video.id);
        event_t e = {.name = "video_done", .args = args};
        dispatch(s, &e);
    }
    for (int i = 0; i < MAX_TIMERS && s->L; i++) {
        timer_t_ *t = &s->timers[i];
        if (!t->id || (int32_t)(now - t->due) < 0) continue;
        int id = t->id;
        lua_rawgeti(s->L, LUA_REGISTRYINDEX, t->ref);
        if (t->period) {
            t->due += t->period;
            if ((int32_t)(now - t->due) >= 0) t->due = now + t->period;   /* fell behind: no burst */
        }
        bool ok = call(s, 0, "timer");
        /* once, or a periodic one that failed (it would fail again every period) */
        if (s->timers[i].id == id && (!s->timers[i].period || !ok)) drop_timer(s, i);
    }
}

void badge_script_touch(badge_script_t *s, bool down, int x, int y, uint32_t at_ms)
{
    if (s->h.lock) s->h.lock(s->h.user);
    if (down != s->touch.down || x != s->touch.x || y != s->touch.y) {
        s->touch.down = down;
        s->touch.x = x;
        s->touch.y = y;
        s->touch.at = at_ms;
    }
    if (s->h.unlock) s->h.unlock(s->h.user);
}

static uint32_t now_us(badge_script_t *s) { return s->h.now_us ? s->h.now_us(s->h.user) : now_ms(s) * 1000u; }

/* The handler for `name` pushed, or false (nothing pushed). In a protected call: getfield allocates. */
static int push_handler_p(lua_State *L)
{
    badge_script_t *s = self(L);
    lua_rawgeti(L, LUA_REGISTRYINDEX, s->handlers);
    lua_getfield(L, -1, "frame");
    return 1;
}

bool badge_script_wants_frames(badge_script_t *s)
{
    if (!s->L) return false;
    lua_pushcfunction(s->L, push_handler_p);
    bool yes = lua_pcall(s->L, 0, 1, 0) == LUA_OK && lua_isfunction(s->L, -1);
    lua_pop(s->L, 1);
    return yes;
}

void badge_script_frame(badge_script_t *s)
{
    if (!s->L) return;
    lua_pushcfunction(s->L, push_handler_p);
    if (lua_pcall(s->L, 0, 1, 0) != LUA_OK || !lua_isfunction(s->L, -1)) {
        lua_pop(s->L, 1);
        return;
    }
    uint32_t now = now_ms(s), t0 = now_us(s);
    uint32_t dt = s->perf.frames ? now - s->perf.last_frame_ms : 0;
    s->perf.last_frame_ms = now;
    lua_pushinteger(s->L, dt);
    lua_pushinteger(s->L, s->perf.frames + 1);
    s->limit = s->h.frame_step_limit ? s->h.frame_step_limit : s->h.step_limit;
    bool ok = call(s, 2, "frame");
    float ms = (float)(now_us(s) - t0) / 1000.0f;
    s->perf.frames++;
    if (!ok) s->perf.over++;
    s->perf.lua_ms = s->perf.frames == 1 ? ms : s->perf.lua_ms * 0.9f + ms * 0.1f;
    if (ms > s->perf.max_lua_ms) s->perf.max_lua_ms = ms;
    if (!s->perf.fps_since) s->perf.fps_since = now;
    s->perf.fps_frames++;
    if (now - s->perf.fps_since >= 1000) {
        s->perf.fps = (float)s->perf.fps_frames * 1000.0f / (float)(now - s->perf.fps_since);
        s->perf.fps_since = now;
        s->perf.fps_frames = 0;
    }
}

void badge_script_shown(badge_script_t *s, uint32_t present_to_screen_us) { s->perf.screen_us = present_to_screen_us; }

bool badge_script_running(const badge_script_t *s) { return s->L != NULL; }
const char *badge_script_name(const badge_script_t *s) { return s->name; }
size_t badge_script_memory(const badge_script_t *s) { return s->L ? s->used : 0; }

void badge_script_free(badge_script_t *s)
{
    if (!s) return;
    unload(s);
    event_t e;
    while (pop_event(s, &e)) ev_free(s, e.args);
    if (s->fb) {
        if (s->h.realloc) s->h.realloc(s->fb, 0);
        else free(s->fb);
    }
    free(s);
}

void badge_script_reply(badge_script_t *s, int id, bool ok, const char *data_json)
{
    size_t n = (data_json ? strlen(data_json) : 4) + 32;
    char *a = s->h.realloc ? s->h.realloc(NULL, n) : malloc(n);
    if (!a) return;
    snprintf(a, n, "[%d,%s,%s]", id, ok ? "true" : "false", data_json && *data_json ? data_json : "null");
    badge_script_event(s, "_reply", a);
    ev_free(s, a);
}
