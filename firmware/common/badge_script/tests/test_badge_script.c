/* Host tests for badge_script: the API, the limits and the sandbox. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"

static int fails, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { fails++; printf("FAIL %s:%d ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint32_t clock_ms;
static char logbuf[16384], face[32], sent[2048], errors[2048];
static int light_style = -9, light_glow, n_errors;

static uint32_t now(void *u) { (void)u; return clock_ms; }
static void lg(const char *l, void *u) { (void)u; strncat(logbuf, l, sizeof logbuf - strlen(logbuf) - 2); strcat(logbuf, "\n"); }
static void fc(const char *m, void *u) { (void)u; snprintf(face, sizeof face, "%s", m ? m : "(none)"); }
static void lt(int s, int g, void *u) { (void)u; light_style = s; light_glow = g; }
static void sd(const char *n, const char *d, void *u) { (void)u; size_t l = strlen(sent); snprintf(sent + l, sizeof sent - l, "%s=%s;", n, d); }
static void er(const char *m, void *u) { (void)u; n_errors++; size_t l = strlen(errors); snprintf(errors + l, sizeof errors - l, "%s|", m); }

static void reset(void) { logbuf[0] = face[0] = sent[0] = errors[0] = 0; n_errors = 0; light_style = -9; }

static void run(badge_script_t *s, uint32_t ms)
{
    for (uint32_t t = 0; t < ms; t += 10) {
        clock_ms += 10;
        badge_script_tick(s);
    }
}

int main(void)
{
    badge_script_host_t h = {.now_ms = now, .log = lg, .face = fc, .light = lt, .send = sd, .error = er,
                             .mem_limit = 256 * 1024, .step_limit = 2000000};
    badge_script_t *s = badge_script_new(&h);

    /* load, print, start */
    reset();
    const char *e = badge_script_load(s, "hello", "print('hi', 1+1) on('start', function() send('started', {ok=true}) end)");
    CHECK(!e, "load: %s", e ? e : "");
    run(s, 20);
    CHECK(strstr(logbuf, "[hello] hi\t2"), "print: %s", logbuf);
    CHECK(strstr(sent, "started={\"ok\":true}"), "start event: %s", sent);

    /* syntax error: nothing runs */
    reset();
    e = badge_script_load(s, "bad", "this is not lua");
    CHECK(e && (strstr(e, "syntax error") || strstr(e, "expected")), "syntax: %s", e ? e : "(none)");
    CHECK(!badge_script_running(s), "not running after a syntax error");

    /* runtime error at the top level */
    reset();
    e = badge_script_load(s, "boom", "error('nope')");
    CHECK(e && strstr(e, "nope"), "top-level error: %s", e ? e : "");

    /* an endless loop is stopped, also through pcall / xpcall / coroutines */
    const char *loops[] = {
        "while true do end",
        "while true do pcall(function() while true do end end) end",
        "while true do xpcall(function() while true do end end, function(m) return m end) end",
        "while true do coroutine.resume(coroutine.create(function() while true do end end)) end",
    };
    for (int i = 0; i < 4; i++) {
        reset();
        e = badge_script_load(s, "loop", loops[i]);
        CHECK(e && strstr(e, "too long"), "loop %d: %s", i, e ? e : "(none)");
    }
    /* ... and in a handler: the badge carries on, the next event runs again */
    reset();
    e = badge_script_load(s, "slow", "n = 0 on('phase', function(p) n = n + 1 if p == 'spin' then while true do end end send('phase', {p, n}) end)");
    CHECK(!e, "slow load");
    badge_script_event(s, "phase", "[\"spin\"]");
    badge_script_event(s, "phase", "[\"idle\"]");
    run(s, 10);
    CHECK(n_errors == 1 && strstr(errors, "on phase") && strstr(errors, "too long"), "handler loop: %s", errors);
    CHECK(strstr(sent, "phase=[\"idle\",2]"), "next event still runs: %s", sent);

    /* memory */
    reset();
    e = badge_script_load(s, "mem", "local t = {} for i = 1, 1e7 do t[i] = ('x'):rep(100) .. i end");
    CHECK(e && strstr(e, "memory"), "memory bomb: %s", e ? e : "(none)");
    reset();
    e = badge_script_load(s, "mem2", "local s = ('x'):rep(10 * 1024 * 1024)");
    CHECK(e && strstr(e, "memory"), "huge string: %s", e ? e : "(none)");

    /* sandbox */
    reset();
    e = badge_script_load(s, "sb",
        "send('sb', {io = io == nil, os = os == nil, load = load == nil, require = require == nil, "
        "dofile = dofile == nil, debug = debug == nil, package = package == nil, dump = string.dump == nil, "
        "gc = collectgarbage == nil, math = math.floor(2.5), utf8 = utf8.len('héllo'), fmt = ('%05.1f'):format(3.14159)})");
    CHECK(!e, "sandbox load: %s", e ? e : "");
    CHECK(strstr(sent, "\"io\":true") && strstr(sent, "\"os\":true") && strstr(sent, "\"load\":true") &&
          strstr(sent, "\"require\":true") && strstr(sent, "\"debug\":true") && strstr(sent, "\"package\":true") &&
          strstr(sent, "\"dump\":true") && strstr(sent, "\"gc\":true") && strstr(sent, "\"math\":2") &&
          strstr(sent, "\"utf8\":5") && strstr(sent, "003.1"), "sandbox: %s", sent);
    reset();
    e = badge_script_load(s, "bc", "\x1bLua\x54\x00");
    CHECK(e && strstr(e, "binary"), "bytecode refused: %s", e ? e : "(none)");

    /* timers */
    reset();
    e = badge_script_load(s, "t", "n = 0 id = every(100, function() n = n + 1 if n == 3 then cancel(id) send('every', n) end end) "
                                  "after(250, function() send('after', now()) end)");
    CHECK(!e, "timers load");
    uint32_t t0 = clock_ms;
    run(s, 1000);
    char want[64];
    snprintf(want, sizeof want, "after=%u;", (unsigned)(t0 + 250));
    CHECK(strstr(sent, "every=3;") && strstr(sent, want), "timers: %s (want %s)", sent, want);
    CHECK(!strstr(sent, "every=4"), "cancelled");
    reset();
    e = badge_script_load(s, "tf", "n = 0 every(50, function() n = n + 1 send('n', n) error('boom') end) "
                                   "every(50, function() if n > 0 then send('other', 1) end end)");
    run(s, 500);
    CHECK(!e && n_errors == 1 && strstr(sent, "n=1;") && !strstr(sent, "n=2;") && strstr(sent, "other=1;") &&
          badge_script_running(s), "a failing every() stops, once, the others go on: %d %s", n_errors, sent);

    /* events with JSON arguments, messages */
    reset();
    e = badge_script_load(s, "ev", "on('message', function(d) send('echo', {n = d.n * 2, list = d.list, name = d.who.name}) end) "
                                   "on('text', function(k, t) send('text', k .. ':' .. t) end)");
    badge_script_event(s, "message", "[{\"n\": 21, \"list\": [1, 2, 3], \"who\": {\"name\": \"Jarvis\"}}]");
    badge_script_event(s, "text", "[\"reply\", \"hello\"]");
    run(s, 10);
    CHECK(strstr(sent, "echo={") && strstr(sent, "\"n\":42") && strstr(sent, "\"list\":[1,2,3]") && strstr(sent, "\"name\":\"Jarvis\""),
          "message: %s", sent);
    CHECK(strstr(sent, "text=\"reply:hello\""), "text: %s", sent);

    /* face and light are given back when the script goes */
    reset();
    e = badge_script_load(s, "fl", "face('happy') light('arcs', 128)");
    CHECK(!e && !strcmp(face, "happy") && light_style == 2 && light_glow == 128, "face/light: %s %d %d", face, light_style, light_glow);
    e = badge_script_load(s, "other", "x = 1");
    CHECK(!strcmp(face, "(none)") && light_style == BADGE_SCRIPT_NO_STYLE, "released on reload: %s %d", face, light_style);
    reset();
    e = badge_script_load(s, "badlight", "light('disco')");
    CHECK(e && strstr(e, "invalid option"), "bad style: %s", e ? e : "");

    /* removing the script */
    e = badge_script_load(s, "fl", "face('sad')");
    e = badge_script_load(s, NULL, "");
    CHECK(!e && !badge_script_running(s) && !strcmp(face, "(none)"), "unload");

    /* too large */
    char *big = malloc(BADGE_SCRIPT_MAX_CODE + 10);
    memset(big, ' ', BADGE_SCRIPT_MAX_CODE + 9);
    big[BADGE_SCRIPT_MAX_CODE + 9] = 0;
    e = badge_script_load(s, "big", big);
    CHECK(e && strstr(e, "too large"), "too large: %s", e ? e : "");
    free(big);

    /* the event queue holds 16 */
    reset();
    badge_script_load(s, "q", "n = 0 on('phase', function() n = n + 1 end) on('link', function() send('n', n) end)");
    for (int i = 0; i < 30; i++) badge_script_event(s, "phase", "[\"x\"]");
    run(s, 10);
    badge_script_event(s, "link", "[\"online\", \"\"]");
    run(s, 10);
    CHECK(strstr(sent, "n=15;"), "queue cap (16 incl. start): %s", sent);

    badge_script_free(s);
    printf("badge_script: %d/%d checks passed\n", checks - fails, checks);
    return fails ? 1 : 0;
}
