/* Lua scripts on the badge (badge_script.h). SPDX-License-Identifier: Apache-2.0 */
#include "badge_script.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "lauxlib.h"
#include "lua.h"
#include "lualib.h"

enum {
    MAX_TIMERS = 16,
    MAX_EVENTS = 16,
    MIN_PERIOD_MS = 20,
    HOOK_EVERY = 1000,          /* VM instructions between step checks */
    MAX_DEPTH = 8,              /* JSON nesting */
    MAX_JSON = 4096,            /* bytes a send() may produce */
    SEND_BURST = 20,            /* send(): at most 20 at once, then 10 a second */
    SEND_PER_S = 10,
    MAX_DELAY_MS = 0x3fffffff,  /* timers: about 12 days, so the wrapping clock compares right */
};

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
    uint32_t steps;             /* VM instructions in the current call */
    bool over_steps;
    int handlers;               /* registry ref of the event -> function table */
    timer_t_ timers[MAX_TIMERS];
    int next_timer;
    event_t queue[MAX_EVENTS];
    int q_head, q_len;
    char name[32];
    char err[256];
    bool held_face, held_light;
    uint32_t send_tokens_ms;    /* send() rate: SEND_BURST tokens, one per 1000/SEND_PER_S ms */
    int send_tokens;
};

static uint32_t now_ms(badge_script_t *s) { return s->h.now_ms ? s->h.now_ms(s->h.user) : 0; }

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
    if (nsize > old && s->used - old + nsize > s->h.mem_limit) return NULL;    /* Lua raises "not enough memory" */
    void *p = s->h.realloc ? s->h.realloc(ptr, nsize) : realloc(ptr, nsize);
    if (p) s->used = s->used - old + nsize;
    return p;
}

static void hook(lua_State *L, lua_Debug *ar)
{
    (void)ar;
    badge_script_t *s = self(L);
    s->steps += HOOK_EVERY;
    if (s->steps > s->h.step_limit) {
        s->over_steps = true;
        luaL_error(L, "script ran too long (over %d instructions in one call)", (int)s->h.step_limit);
    }
}

/* lstrlib.c's match() (LUA_BADGE): pattern matching runs in C, where the count hook does not. */
void badge_script_match_step(lua_State *L)
{
    badge_script_t *s = self(L);
    if (++s->steps > s->h.step_limit) {
        s->over_steps = true;
        luaL_error(L, "script ran too long (a pattern match over %d steps in one call)", (int)s->h.step_limit);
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
    int r = lua_pcall(L, nargs, 0, base);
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
    luaL_Buffer b;
    luaL_buffinit(L, &b);
    int n = lua_gettop(L);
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
        {"on", l_on},       {"face", l_face}, {"light", l_light}, {"send", l_send},   {NULL, NULL},
    };
    lua_pushglobaltable(L);
    luaL_setfuncs(L, api, 0);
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
    return s;
}

static void unload(badge_script_t *s)
{
    if (s->L) {
        lua_close(s->L);
        s->L = NULL;
    }
    memset(s->timers, 0, sizeof s->timers);
    if (s->held_face && s->h.face) s->h.face(NULL, s->h.user);
    if (s->held_light && s->h.light) s->h.light(BADGE_SCRIPT_NO_STYLE, 0, s->h.user);
    s->held_face = s->held_light = false;
    s->name[0] = 0;
}

static bool pop_event(badge_script_t *s, event_t *out);

const char *badge_script_load(badge_script_t *s, const char *name, const char *code)
{
    unload(s);
    event_t e;
    while (pop_event(s, &e)) free(e.args);     /* events for the old script */
    s->err[0] = 0;
    if (!code || !*code) return NULL;
    size_t len = strlen(code);
    if (len > BADGE_SCRIPT_MAX_CODE) {
        snprintf(s->err, sizeof s->err, "script too large (%u bytes, at most %d)", (unsigned)len, BADGE_SCRIPT_MAX_CODE);
        return s->err;
    }
    s->used = 0;
    s->L = lua_newstate(alloc, s);
    if (!s->L) {
        snprintf(s->err, sizeof s->err, "no memory for the script");
        return s->err;
    }
    snprintf(s->name, sizeof s->name, "%s", name && *name ? name : "main");
    lua_sethook(s->L, hook, LUA_MASKCOUNT, HOOK_EVERY);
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
        e->args = args_json ? strdup(args_json) : NULL;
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
        free(e.args);
    }
    if (!s->L) return;
    uint32_t now = now_ms(s);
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

bool badge_script_running(const badge_script_t *s) { return s->L != NULL; }
const char *badge_script_name(const badge_script_t *s) { return s->name; }
size_t badge_script_memory(const badge_script_t *s) { return s->L ? s->used : 0; }

void badge_script_free(badge_script_t *s)
{
    if (!s) return;
    unload(s);
    event_t e;
    while (pop_event(s, &e)) free(e.args);
    free(s);
}
