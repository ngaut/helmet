/* Host tests for badge_script: the API, the limits and the sandbox. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "badge_script.h"
#include "test_images.h"
#include "test_sounds.h"
#include "test_videos.h"
#include <math.h>
#include "media_sound.h"
#include "media_video.h"

static int fails, checks;
#define CHECK(cond, ...) do { checks++; if (!(cond)) { fails++; printf("FAIL %s:%d ", __FILE__, __LINE__); printf(__VA_ARGS__); printf("\n"); } } while (0)

static uint32_t clock_ms;
static char logbuf[16384], face[32], sent[2048], errors[2048];
static int light_style = -9, light_glow, n_errors;

static uint32_t now(void *u) { (void)u; return clock_ms; }
static void lg(const char *l, void *u) { (void)u; strncat(logbuf, l, sizeof logbuf - strlen(logbuf) - 2); strcat(logbuf, "\n"); }
static void fc(const char *m, void *u) { (void)u; snprintf(face, sizeof face, "%s", m ? m : "(none)"); }
static void lt(int s, int g, void *u) { (void)u; light_style = s; light_glow = g; }
static bool send_refuses;
static bool sd(const char *n, const char *d, void *u)
{
    (void)u;
    if (send_refuses) return false;
    size_t l = strlen(sent);
    snprintf(sent + l, sizeof sent - l, "%s=%s;", n, d);
    return true;
}
static void er(const char *m, void *u) { (void)u; n_errors++; size_t l = strlen(errors); snprintf(errors + l, sizeof errors - l, "%s|", m); }

static char shown[128], drawn[2048], sounded[1024], called[2048];
static int show_ms, battery_pct = 73, calls_ok = 1, last_call_id;
static void sh(const char *t, int ms, uint32_t rgb, void *u) { (void)u; snprintf(shown, sizeof shown, "%s|%d|%06x", t ? t : "(none)", ms, (unsigned)rgb); show_ms = ms; }
static void dr(const char *j, void *u) { (void)u; snprintf(drawn, sizeof drawn, "%s", j ? j : "(none)"); }
static bool so(const char *j, void *u) { (void)u; snprintf(sounded, sizeof sounded, "%s", j); return true; }
static int bt(void *u) { (void)u; return battery_pct; }
static int bright = -9;
static void br(int p, void *u) { (void)u; bright = p; }
static int ml(void *u) { (void)u; return 42; }
static bool ca(int id, const char *op, const char *a, void *u)
{
    (void)u;
    if (!calls_ok) return false;
    size_t l = strlen(called);
    snprintf(called + l, sizeof called - l, "%d:%s:%s;", id, op, a);
    last_call_id = id;
    return true;
}
/* gfx: what was presented, and a text drawer that marks its box */
static int presented[4] = {-1, -1, -1, -1}, presents, text_x;
static uint16_t shown_px[240 * 240];
static void pr(const uint16_t *fb, int x0, int y0, int x1, int y1, void *u)
{
    (void)u;
    presented[0] = x0, presented[1] = y0, presented[2] = x1, presented[3] = y1;
    presents++;
    memcpy(shown_px, fb, sizeof shown_px);
}
static int tx(uint16_t *fb, int x, int y, const char *t, uint32_t rgb, int size, void *u)
{
    (void)u, (void)rgb;
    int w = (int)strlen(t) * (size == 32 ? 16 : 8);
    if (fb) {
        text_x = x;
        if (x >= 0 && x < 240 && y >= 0 && y < 240) fb[y * 240 + x] = 0xffff;
    }
    return w;
}
static bool imu_ok = true;
static bool im(float v[10], void *u)
{
    (void)u;
    static const float k[10] = {10.5f, -2, 30, 1, 2, 3, 0, 0.1f, 0.99f, 1};
    for (int i = 0; i < 10; i++) v[i] = k[i];
    return imu_ok;
}
static uint32_t us_extra, us_step;            /* us_step: each read moves the clock on (time spent) */
static uint32_t nus(void *u) { (void)u; us_extra += us_step; return clock_ms * 1000u + us_extra; }

/* Libraries for use(): name -> source */
static int lib_loads;
static char *lb(const char *name, size_t *len, void *u)
{
    (void)u;
    static const struct { const char *name, *src; } L[] = {
        {"greet", "local M = {} function M.hi(x) return 'hi ' .. x end counter = (counter or 0) + 1 return M"},
        {"plain", "plain_ran = true"},
        {"loopa", "use 'loopb' return 1"},
        {"loopb", "use 'loopa' return 2"},
        {"broken", "this is not lua"},
        {"fails", "error('lib failed')"},
        {"spin", "while true do end"},
        {"two", "local g = use 'greet' return {g = g}"},
    };
    for (size_t i = 0; i < sizeof L / sizeof L[0]; i++)
        if (!strcmp(L[i].name, name)) {
            lib_loads++;
            *len = strlen(L[i].src);
            return strdup(L[i].src);
        }
    return NULL;
}


/* An app on the "badge": app name -> files */
static unsigned char sprite[12 + 4 * 2 * 2 + 4 * 2];
static int app_reads;
static int ai(const char *name, void *u)
{
    (void)u;
    return !strcmp(name, "game") ? 1024 : !strcmp(name, "tiny") ? 0 : -1;
}
static char *af(const char *app, const char *path, size_t *len, void *u)
{
    (void)u;
    static const struct { const char *app, *path, *src; } F[] = {
        {"game", "main.lua", "local e = use 'enemies' local p = use 'lib/path' local g = use 'greet' "
                             "print('main', e.n, p.step(), g.hi('app'), readfile('level.txt')) return 'main value'"},
        {"game", "enemies.lua", "return {n = 3}"},
        {"game", "lib/path.lua", "return {step = function() return 7 end}"},
        {"game", "level.txt", "#..#"},
        {"game", "bad.png", "not a picture"},
        {"tiny", "main.lua", "big = ('x'):rep(400 * 1024)"},
    };
    app_reads++;
    const unsigned char *data = NULL;
    size_t n = 0;
    if (!strcmp(app, "game") && !strcmp(path, "ship.png")) data = sprite, n = sizeof sprite;
    if (!strcmp(app, "game") && !strcmp(path, "bg.jpg")) data = JPG, n = sizeof JPG;
    if (!strcmp(app, "game") && !strcmp(path, "prog.jpg")) data = JPG_PROG, n = sizeof JPG_PROG;
    if (!strcmp(app, "game") && !strcmp(path, "tone.wav")) data = TONE_IMA, n = sizeof TONE_IMA;
    if (!strcmp(app, "game") && !strcmp(path, "flat.wav")) data = FLAT_PCM, n = sizeof FLAT_PCM;
    if (!strcmp(app, "game") && !strcmp(path, "clip.mp4")) data = RGB_TONE, n = sizeof RGB_TONE;
    if (!strcmp(app, "game") && !strcmp(path, "quiet.mp4")) data = RGB_SILENT, n = sizeof RGB_SILENT;
    for (size_t i = 0; !data && i < sizeof F / sizeof F[0]; i++)
        if (!strcmp(F[i].app, app) && !strcmp(F[i].path, path)) data = (const unsigned char *)F[i].src, n = strlen(F[i].src);
    if (!data) return NULL;
    char *out = malloc(n + 1);
    memcpy(out, data, n);
    out[n] = 0;
    *len = n;
    return out;
}

/* A speaker: media_sound's mixer, rendered by the test */
static media_mixer_t mixer;
static int plays, stops_all;
static void mixer_free(void *f) { free(f); }
static int sp(void *file, size_t len, int volume, bool loop, const char **why, void *u)
{
    (void)u;
    plays++;
    return media_mixer_play(&mixer, file, len, volume, loop, why);
}
static void ss(int id, void *u)
{
    (void)u;
    int done[MEDIA_MIXER_VOICES];
    if (!id) stops_all++;
    media_mixer_stop(&mixer, id, done);
}

/* app_read: a window of what app_file has (the badge reads flash the same way) */
static long range_reads, range_bytes;
static long ar(const char *app, const char *path, size_t off, void *buf, size_t n, void *u)
{
    size_t len = 0;
    char *all = af(app, path, &len, u);
    app_reads--;
    if (!all) return -1;
    long got = (long)len;
    if (buf) {
        got = off >= len ? 0 : (long)(len - off < n ? len - off : n);
        memcpy(buf, all + (off < len ? off : len), (size_t)got);
        range_reads++, range_bytes += got;
    }
    free(all);
    return got;
}
/* sound_ms: what the mixer rendered (this speaker has no queue) */
static int sm(int id, void *u)
{
    (void)u;
    int64_t n = media_mixer_played(&mixer, id);
    return n < 0 ? -1 : (int)(n * 1000 / 16000);
}
static void render(badge_script_t *s, size_t n)                   /* the speaker plays n samples */
{
    int16_t out[4000];
    int done[MEDIA_MIXER_VOICES];
    while (n) {
        size_t k = n > 4000 ? 4000 : n;
        memset(out, 0, sizeof out);
        int ended = media_mixer_render(&mixer, out, k, done);
        for (int i = 0; i < ended; i++) {
            char args[24];
            snprintf(args, sizeof args, "[%d]", done[i]);
            badge_script_event(s, "sound_done", args);
        }
        n -= k;
    }
}
static bool reddish(uint16_t p) { return (p >> 11) > 24 && ((p >> 5) & 63) < 12 && (p & 31) < 6; }
static bool greenish(uint16_t p) { return (p >> 11) < 6 && ((p >> 5) & 63) > 48 && (p & 31) < 6; }
static bool bluish(uint16_t p) { return (p >> 11) < 6 && ((p >> 5) & 63) < 12 && (p & 31) > 24; }

static void reset(void) { logbuf[0] = face[0] = sent[0] = errors[0] = shown[0] = drawn[0] = sounded[0] = called[0] = 0; n_errors = 0; light_style = -9; }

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
                             .show = sh, .draw = dr, .sound = so, .battery = bt, .call = ca,
                             .brightness = br, .mic_level = ml, .lib = lb, .app_info = ai, .app_file = af, .sound_play = sp, .sound_stop = ss, .sound_ms = sm, .app_read = ar, .present = pr, .text = tx, .now_us = nus, .imu = im,
                             .frame_step_limit = 50000,
                             .mem_limit = 256 * 1024, .step_limit = 2000000};
    badge_script_t *s = badge_script_new(&h);

    /* load, print, start */
    reset();
    const char *e = badge_script_load(s, "hello", "print('hi', 1+1) on('start', function() send('started', {ok=true}) end)");
    CHECK(!e, "load: %s", e ? e : "");
    run(s, 20);
    CHECK(strstr(logbuf, "[hello] hi\t2\n"), "print: %s", logbuf);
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

    /* a backtracking pattern runs in C, where the count hook does not: its steps count too */
    reset();
    e = badge_script_load(s, "pat", "local s = ('a'):rep(3000) return s:find('.-.-.-.-b')");
    CHECK(e && strstr(e, "too long") && strstr(e, "pattern"), "pattern stopped: %s", e ? e : "(none)");

    /* nested C calls stop at the C-call limit with an error, not a stack overflow */
    reset();
    e = badge_script_load(s, "cs", "local function f(n) local ok, m = pcall(f, n + 1) return ok and m or n end "
                                   "local d = f(1) local g = 0 "
                                   "local function h(x) g = g + 1 return (string.gsub('a', 'a', h)) end "
                                   "local ok, m = pcall(h, 1) send('cs', {d = d, ok = ok, m = tostring(m):match('stack overflow') ~= nil})");
    CHECK(!e && strstr(sent, "\"ok\":false") && strstr(sent, "\"m\":true"), "C stack: %s %s", e ? e : "", sent);

    /* an event when the script's memory is full: an error for that event, the badge carries on */
    reset();
    e = badge_script_load(s, "full", "t = {} on('message', function(d) send('got', #d) end) "
                                     "on('link', function() t = nil send('freed', 1) end) "
                                     "pcall(function() for i = 1, 1e7 do t[i] = ('x'):rep(200) .. i end end)");
    CHECK(!e, "full load: %s", e ? e : "");
    char big_arg[6000] = "[\"";
    memset(big_arg + 2, 'y', 5000);
    strcpy(big_arg + 5002, "\"]");
    badge_script_event(s, "message", big_arg);
    badge_script_event(s, "link", "[\"online\", \"\"]");
    badge_script_event(s, "message", "[\"abc\"]");
    run(s, 10);
    CHECK(n_errors >= 1 && strstr(errors, "on message") && strstr(errors, "memory") && strstr(sent, "freed=1;")
          && strstr(sent, "got=3;"), "memory full: %s / %s", errors, sent);

    /* send(): what JSON cannot hold becomes null, no Lua error (no leak), valid UTF-8, a size cap */
    reset();
    e = badge_script_load(s, "js", "local t = {} local c = t for i = 1, 20 do c.x = {} c = c.x end "
                                   "local cyc = {} cyc.me = cyc "
                                   "send('deep', t) send('cyc', cyc) send('fn', {f = print, n = 1}) "
                                   "send('utf', '\\xff\\xfeok \\xe4\\xbd\\xa0') send('key', {['\\xff'] = 1, [2.5] = 2}) "
                                   "send('big', ('x'):rep(20000))");
    CHECK(e && strstr(e, "too large"), "big send refused: %s", e ? e : "(none)");
    CHECK(strstr(sent, "deep={\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":{\"x\":null}}}}}}}}")
          && strstr(sent, "cyc={\"me\":{\"me\":") && strstr(sent, "fn={") && strstr(sent, "\"n\":1")
          && strstr(sent, "utf=\"??ok \xe4\xbd\xa0\"") && strstr(sent, "\"?\":1") && strstr(sent, "\"2.5\":2"),
          "json: %s", sent);
    reset();
    e = badge_script_load(s, "e8", "error('bad \\xff byte')");
    CHECK(e && strstr(errors, "bad ? byte"), "error text is valid UTF-8: %s", errors);

    /* send(): 20 at once, then 10 a second; false when refused */
    reset();
    e = badge_script_load(s, "rate", "local n = 0 for i = 1, 30 do if send('r', i) then n = n + 1 end end "
                                     "after(1000, function() local m = 0 for i = 1, 30 do if send('s', i) then m = m + 1 end end "
                                     "print('rate', n, m) end)");
    run(s, 1010);
    CHECK(!e && strstr(logbuf, "rate\t20\t10"), "rate: %s", logbuf);
    reset();
    send_refuses = true;
    e = badge_script_load(s, "refused", "print('queued', send('x', 1))");
    send_refuses = false;
    CHECK(!e && strstr(logbuf, "queued\tfalse"), "host refuses: %s", logbuf);

    /* a delay too long for the 32-bit clock is clamped, not wrapped to "now" */
    reset();
    e = badge_script_load(s, "far", "after(1e12, function() send('fired', 1) end)");
    run(s, 200);
    CHECK(!e && !strstr(sent, "fired"), "far timer: %s", sent);

    /* the screen: text, a picture, given back when the script goes */
    reset();
    e = badge_script_load(s, "scr", "show('Hi \\xff', 2000, 'cyan') draw({{'fill', 'black'}, {'circle', 120, 120, 50, '#ff0000', true}, "
                                    "{'text', 60, 200, 'ok', 'white'}, {'line', 0, 0, 239, 239, 'green', 3}})");
    CHECK(!e && !strcmp(shown, "Hi ?|2000|64d2ff"), "show: %s %s", e ? e : "", shown);
    CHECK(strstr(drawn, "[\"fill\",0]") && strstr(drawn, "[\"circle\",120,120,50,16711680,1]") &&
          strstr(drawn, "[\"text\",60,200,\"ok\",16777215]") && strstr(drawn, "[\"line\",0,0,239,239,3458905,3]"), "draw: %s", drawn);
    badge_script_load(s, "x", "x = 1");
    CHECK(!strcmp(drawn, "(none)") && !strncmp(shown, "(none)", 6), "given back: %s / %s", drawn, shown);
    reset();
    e = badge_script_load(s, "badshape", "draw({{'star', 1, 2}})");
    CHECK(e && strstr(e, "kind is fill"), "bad shape: %s", e ? e : "");
    e = badge_script_load(s, "badcolor", "draw({{'circle', 1, 2, 3, 'mauve'}})");
    CHECK(e && strstr(e, "colour"), "bad colour: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "show2", "show('two args', 0) show(42)");
    CHECK(!e && !strcmp(shown, "42|3000|ffffff"), "show with fewer arguments: %s %s", e ? e : "", shown);
    e = badge_script_load(s, "badcolor2", "show('x', 100, 'mauve')");
    CHECK(e && strstr(e, "colour"), "bad show colour: %s", e ? e : "");

    /* sound and the battery */
    reset();
    e = badge_script_load(s, "snd", "print(tone(440, 200), battery()) melody({{523, 100}, {0, 50}, {659, 100, 30}})");
    CHECK(!e && strstr(logbuf, "true\t73") && !strcmp(sounded, "[[523,100,60],[0,50,60],[659,100,30]]"), "sound: %s / %s", logbuf, sounded);
    e = badge_script_load(s, "snd2", "tone(20, 100)");
    CHECK(e && strstr(e, "freq"), "tone range: %s", e ? e : "");
    e = badge_script_load(s, "snd3", "local n = {} for i = 1, 20 do n[i] = {440, 500} end melody(n)");
    CHECK(e && strstr(e, "8 s"), "melody length: %s", e ? e : "");

    /* requests to Jarvis: the wrappers, answers, errors, timeouts, the 8 waiting */
    reset();
    e = badge_script_load(s, "calls",
        "say('hello') ask('why?', function(a, err) send('asked', {a = a, err = err}) end) "
        "jarvis('visor_set', {open = true}, function(r) send('tool', r) end) "
        "clock(function(t, err) send('clock', {t = t, err = err}) end) remember('k', {1, 2}) "
        "recall('k', function(v) send('recall', v) end)");
    CHECK(!e && strstr(called, ":say:{\"text\":\"hello\"}") && strstr(called, ":ask:{\"prompt\":\"why?\"}") &&
          strstr(called, ":tool:{") && strstr(called, "\"name\":\"visor_set\"") && strstr(called, "\"args\":{\"open\":true}") &&
          strstr(called, ":clock:") && strstr(called, ":remember:{") && strstr(called, "\"value\":[1,2]") &&
          strstr(called, ":recall:{\"key\":\"k\"}"),
          "calls: %s %s", e ? e : "", called);
    int first = last_call_id - 5;              /* say, ask, tool, clock, remember, recall */
    badge_script_reply(s, first + 1, true, "\"because\"");
    badge_script_reply(s, first + 2, true, "{\"ok\":true,\"result\":{\"visor\":\"opening\"}}");
    badge_script_reply(s, first + 5, true, "[1,2]");
    badge_script_reply(s, 9999, true, "1");                           /* nobody waits: ignored */
    run(s, 10);
    CHECK(strstr(sent, "asked={\"a\":\"because\"}") && strstr(sent, "tool={") && strstr(sent, "\"result\":{\"visor\":\"opening\"}") &&
          strstr(sent, "recall=[1,2]"), "answers: %s", sent);
    run(s, 61000);
    CHECK(strstr(sent, "clock={\"err\":\"timeout\"}"), "timeout after a minute: %s", sent);
    reset();
    e = badge_script_load(s, "many", "local n = 0 for i = 1, 12 do if ask('q', function() end) then n = n + 1 end end print('waiting', n)");
    CHECK(!e && strstr(logbuf, "waiting\t8"), "8 at most: %s", logbuf);
    reset();
    e = badge_script_load(s, "err", "ask('q', function(a, err) send('e', err) end)");
    badge_script_reply(s, last_call_id, false, "\"the model is busy\"");
    run(s, 10);
    CHECK(strstr(sent, "e=\"the model is busy\""), "an error answer: %s", sent);
    reset();
    calls_ok = 0;
    e = badge_script_load(s, "off", "print('sent', say('x'))");
    calls_ok = 1;
    CHECK(!e && strstr(logbuf, "sent\tfalse"), "offline: %s", logbuf);
    reset();
    e = badge_script_load(s, "hidden", "print(_call == nil)");
    CHECK(!e && strstr(logbuf, "true"), "_call is not left to scripts: %s", logbuf);

    /* commands: new tools for Jarvis, run when Jarvis calls them */
    reset();
    e = badge_script_load(s, "cmd",
        "command('pomodoro', 'Start a 25 minute focus timer', function(d) return {started = true, note = d} end) "
        "command('fail', 'Always fails', function() error('broken on purpose') end) "
        "on('link', function(st) send('link', st) end)");
    CHECK(!e && strstr(called, ":commands:{\"list\":[") && strstr(called, "\"name\":\"pomodoro\"") &&
          strstr(called, "Start a 25 minute focus timer"), "commands sent: %s %s", e ? e : "", called);
    reset();
    badge_script_event(s, "link", "[\"online\",\"\"]");
    badge_script_event(s, "_invoke", "[77,\"pomodoro\",\"until lunch\"]");
    badge_script_event(s, "_invoke", "[78,\"fail\",null]");
    badge_script_event(s, "_invoke", "[79,\"nothing\",null]");
    run(s, 10);
    CHECK(strstr(called, ":commands:") && strstr(sent, "link=\"online\""), "online again: sent again, the script's own handler too: %s / %s", called, sent);
    CHECK(strstr(called, ":result:{") && strstr(called, "\"id\":77") && strstr(called, "\"started\":true") &&
          strstr(called, "\"note\":\"until lunch\"") && strstr(called, "broken on purpose") && strstr(called, "no such command: nothing"),
          "invoked: %s", called);
    reset();
    e = badge_script_load(s, "badcmd", "command('Bad Name', 'x', function() end)");
    CHECK(e && strstr(e, "command name"), "bad command name: %s", e ? e : "");
    e = badge_script_load(s, "toomany", "for i = 1, 9 do command('c' .. i, 'x', function() end) end");
    CHECK(e && strstr(e, "8 commands"), "8 at most: %s", e ? e : "");

    /* the rest of the wrappers, brightness and the microphone level */
    reset();
    e = badge_script_load(s, "more", "fetch('https://example.com/x', function() end) tell('what time is it?') "
                                     "brightness(150) print('mic', mic_level())");
    CHECK(!e && strstr(called, ":fetch:{\"url\":\"https://example.com/x\"}") && strstr(called, ":turn:{\"text\":\"what time is it?\"}") &&
          bright == 100 && strstr(logbuf, "mic\t42"), "fetch/tell/brightness/mic: %s %d %s", called, bright, logbuf);
    badge_script_load(s, NULL, "");
    CHECK(bright == -1, "brightness given back: %d", bright);

    /* draw text: a size and an alignment */
    reset();
    e = badge_script_load(s, "text", "draw({{'text', 120, 98, '1:05', 'orange', 32, 'center'}, {'text', 10, 10, 'a', 'white', 16, 'sideways'}})");
    CHECK(!e && strstr(drawn, "[\"text\",120,98,\"1:05\",16752394,32,\"center\"]") && strstr(drawn, "[\"text\",10,10,\"a\",16777215,16]"),
          "text size and align (an unknown align is left out): %s %s", e ? e : "", drawn);

    /* use(): libraries kept on the badge */
    reset();
    lib_loads = 0;
    e = badge_script_load(s, "uses", "local g = use 'greet' local again = use 'greet' local t = use 'two' "
                                     "print(g.hi('you'), again == g, t.g == g, counter, use 'plain', plain_ran)");
    CHECK(!e && strstr(logbuf, "hi you\ttrue\ttrue\t1\ttrue\ttrue\n") && lib_loads == 3,
          "use: runs a library once, returns its value (true if none), libraries use libraries: %s %s %d", e ? e : "",
          logbuf, lib_loads);
    e = badge_script_load(s, "nolib", "use 'nothing'");
    CHECK(e && strstr(e, "no library nothing"), "a missing library: %s", e ? e : "");
    e = badge_script_load(s, "badname", "use '../x'");
    CHECK(e && strstr(e, "library name"), "a bad name: %s", e ? e : "");
    e = badge_script_load(s, "cycle", "use 'loopa'");
    CHECK(e && strstr(e, "uses itself"), "a cycle is an error, not a loop: %s", e ? e : "");
    e = badge_script_load(s, "broken", "use 'broken'");
    CHECK(e && strstr(e, "lib:broken:1"), "a library's syntax error names it: %s", e ? e : "");
    e = badge_script_load(s, "fails", "local ok, err = pcall(use, 'fails') print(ok, err) use 'fails'");
    CHECK(e && strstr(e, "lib:fails:1: lib failed") && strstr(logbuf, "false"), "a library's error, caught or not: %s", e ? e : "");
    e = badge_script_load(s, "spin", "pcall(use, 'spin')");
    CHECK(e && strstr(e, "too long"), "a library that loops cannot be caught and resumed: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "fresh", "print(counter, use('greet') ~= nil, counter)");
    CHECK(!e && strstr(logbuf, "nil\ttrue\t1"), "a new program starts with no library loaded: %s", logbuf);


    /* apps: app() runs the app's main.lua; use() finds its modules first; readfile; memory */
    reset();
    lib_loads = 0;
    e = badge_script_load(s, "app", "print(app 'game', app 'game')");
    CHECK(!e && strstr(logbuf, "main\t3\t7\thi app\t#..#") && strstr(logbuf, "main value\tmain value"),
          "app(): main.lua with its modules (a folder too), the badge's libraries, its files; once: %s %s", e ? e : "", logbuf);
    e = badge_script_load(s, "app2", "app 'game' app 'other'");
    CHECK(e && strstr(e, "the app game already"), "one app per program: %s", e ? e : "");
    e = badge_script_load(s, "noapp", "app 'missing'");
    CHECK(e && strstr(e, "no app missing"), "an app the badge lacks: %s", e ? e : "");
    e = badge_script_load(s, "nomod", "app 'game' use 'nothing_here'");
    CHECK(e && strstr(e, "no library nothing_here"), "a module neither in the app nor a library: %s", e ? e : "");
    e = badge_script_load(s, "badpath", "app 'game' readfile('../x')");
    CHECK(e && strstr(e, "a path in the app"), "paths stay in the app: %s", e ? e : "");
    e = badge_script_load(s, "rfnoapp", "readfile('level.txt')");
    CHECK(e && strstr(e, "files come from an app"), "readfile outside an app: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "rfmiss", "app 'game' print(readfile('none.txt'))");
    CHECK(!e && strstr(logbuf, "nil\tno none.txt in the app game"), "a missing file: %s", logbuf);
    e = badge_script_load(s, "memdef", "big = ('x'):rep(400 * 1024)");
    CHECK(e && strstr(e, "memory"), "400 KB is over the default 256 KB: %s", e ? e : "(none)");
    e = badge_script_load(s, "memapp", "app 'game' big = ('x'):rep(400 * 1024) print(perf().memory_kb > 400)");
    CHECK(!e, "an app's manifest asks for 1 MB: %s", e ? e : "");
    e = badge_script_load(s, "memtiny", "app 'tiny'");
    CHECK(e && strstr(e, "memory"), "an app that asks for nothing has the default: %s", e ? e : "(none)");
    e = badge_script_load(s, "memback", "big = ('x'):rep(400 * 1024)");
    CHECK(e && strstr(e, "memory"), "the next program is back to the default: %s", e ? e : "(none)");

    /* pictures: a sprite with alpha over what is there, a JPEG, a part of a sheet, the cache */
    {
        unsigned char *p = sprite;
        memcpy(p, "SPR1", 4);
        p[4] = 4, p[5] = 0, p[6] = 2, p[7] = 0, p[8] = 1;
        uint16_t px[8] = {0xf800, 0xf800, 0x07e0, 0x07e0, 0x001f, 0x001f, 0xffff, 0xffff};
        for (int i = 0; i < 8; i++) p[12 + 2 * i] = (unsigned char)px[i], p[13 + 2 * i] = (unsigned char)(px[i] >> 8);
        unsigned char a[8] = {255, 0, 128, 255, 255, 255, 255, 0};
        memcpy(p + 12 + 16, a, 8);
    }
    reset();
    app_reads = 0;
    e = badge_script_load(s, "pics", "app 'game' print(gfx.load('ship.png')) gfx.clear('black') "
                                     "gfx.image('ship.png', 10, 10) gfx.image('ship.png', 238, 20) "
                                     "print(gfx.image('bg.jpg', 100, 100)) gfx.image('ship.png', 50, 50, 2, 1, 2, 1) gfx.present() "
                                     "print(perf().image_kb)");
    CHECK(!e && strstr(logbuf, "4\t2\n") && strstr(logbuf, "32\t16\n"), "gfx.load / gfx.image give the size: %s %s", e ? e : "", logbuf);
    CHECK(shown_px[10 * 240 + 10] == 0xf800 && shown_px[10 * 240 + 11] == 0 && shown_px[10 * 240 + 13] == 0x07e0 &&
          shown_px[11 * 240 + 13] == 0 && shown_px[11 * 240 + 12] == 0xffff && shown_px[11 * 240 + 10] == 0x001f,
          "a sprite: solid pixels drawn, clear ones not: %04x %04x %04x %04x", shown_px[10 * 240 + 10], shown_px[10 * 240 + 11],
          shown_px[10 * 240 + 13], shown_px[11 * 240 + 13]);
    unsigned half = shown_px[10 * 240 + 12];
    CHECK(half != 0 && half != 0x07e0 && (half & 0x07e0) > 0x0300 && (half & 0x07e0) < 0x0500,
          "half alpha: half green over black: %04x", half);
    CHECK(shown_px[20 * 240 + 238] == 0xf800 && shown_px[20 * 240 + 239] == 0, "a sprite clipped at the edge");
    unsigned left = shown_px[108 * 240 + 104], right = shown_px[108 * 240 + 124];
    CHECK((left >> 11) > 28 && (left & 0x1f) < 4 && (right & 0x1f) > 28 && (right >> 11) < 4,
          "a JPEG decoded: red left, blue right: %04x %04x", left, right);
    CHECK(shown_px[50 * 240 + 50] == 0xffff && shown_px[50 * 240 + 51] == 0 && shown_px[51 * 240 + 50] == 0,
          "a part of a sprite sheet: %04x %04x", shown_px[50 * 240 + 50], shown_px[50 * 240 + 51]);
    CHECK(app_reads == 7, "main.lua, 2 modules, a file, then each picture read once and held: %d", app_reads);
    reset();
    e = badge_script_load(s, "picerr", "app 'game' print(gfx.load('bad.png')) print(gfx.load('prog.jpg')) print(gfx.load('no.png')) gfx.image('no.png', 0, 0)");
    CHECK(e && strstr(e, "gfx.image no.png: no such file") && strstr(logbuf, "nil\tbad.png: not a picture") &&
          strstr(logbuf, "nil\tprog.jpg: a progressive JPEG") && strstr(logbuf, "nil\tno.png: no such file"),
          "pictures that are not there or cannot be read: %s | %s", e ? e : "", logbuf);
    e = badge_script_load(s, "picnoapp", "gfx.image('ship.png', 0, 0)");
    CHECK(e && strstr(e, "come from an app"), "pictures outside an app: %s", e ? e : "");


    /* sounds: decoded as they play (IMA ADPCM, PCM), mixed, looped, stopped; ends come as events */
    {
        media_sound_t snd;
        const char *why = media_sound_parse(TONE_IMA, sizeof TONE_IMA, &snd);
        CHECK(!why && snd.format == MEDIA_SOUND_IMA && snd.samples == 3200 && snd.block_samples == 505,
              "IMA ADPCM WAV: %s %u", why ? why : "", (unsigned)snd.samples);
        CHECK(media_sound_parse(JPG, sizeof JPG, &snd) != NULL, "a JPEG is not a sound");
        media_mixer_init(&mixer, 256, mixer_free);
        void *f = malloc(sizeof TONE_IMA);
        memcpy(f, TONE_IMA, sizeof TONE_IMA);
        int id = media_mixer_play(&mixer, f, sizeof TONE_IMA, 100, false, &why);
        int16_t out[3400] = {0};
        int done[MEDIA_MIXER_VOICES];
        int ended = media_mixer_render(&mixer, out, 3400, done);
        double sig = 0, err = 0;
        for (int i = 0; i < 3200; i++) {
            double want = (double)(int16_t)(sin(2 * 3.14159265358979 * 440 * i / 16000.0) * 12000);
            sig += want * want;
            err += (out[i] - want) * (out[i] - want);
        }
        double snr = 10 * log10(sig / err);
        CHECK(id > 0 && ended == 1 && done[0] == id && snr > 25 && out[3300] == 0 && !media_mixer_active(&mixer),
              "the decoder matches the Mac's encoder: %.1f dB, then silence; the end reported", snr);
        f = malloc(sizeof FLAT_PCM);
        memcpy(f, FLAT_PCM, sizeof FLAT_PCM);
        int a = media_mixer_play(&mixer, f, sizeof FLAT_PCM, 50, true, &why);
        f = malloc(sizeof FLAT_PCM);
        memcpy(f, FLAT_PCM, sizeof FLAT_PCM);
        int b = media_mixer_play(&mixer, f, sizeof FLAT_PCM, 100, false, &why);
        int16_t mix[500];
        for (int i = 0; i < 500; i++) mix[i] = 100;
        ended = media_mixer_render(&mixer, mix, 500, done);
        CHECK(mix[0] == 100 + 500 + 1000 && mix[250] == 100 + 500 && mix[450] == 100 + 500 && ended == 1 && done[0] == b
              && media_mixer_playing(&mixer, a), "mixed with what was there, at their volumes; a loop goes on: %d %d %d",
              mix[0], mix[250], mix[450]);
        CHECK(media_mixer_stop(&mixer, 0, done) == 1 && !media_mixer_active(&mixer), "stopped");
    }
    media_mixer_init(&mixer, 256, mixer_free);
    reset();
    plays = stops_all = 0;
    e = badge_script_load(s, "snd", "app 'game' local a = sound.play('tone.wav') local b = sound.play('flat.wav', {volume = 50, loop = true}) "
                                    "print('ids', a ~= nil, b ~= nil, sound.playing(), sound.playing(a)) "
                                    "print(sound.play('nothing.wav')) print(sound.play('level.txt')) "
                                    "on('sound_done', function(id) print('done', id == a, sound.playing(a), sound.playing(b)) "
                                    "  sound.stop(b) print('after', sound.playing()) end)");
    CHECK(!e && strstr(logbuf, "ids\ttrue\ttrue\ttrue\ttrue") && strstr(logbuf, "nil\tnothing.wav: no such file") &&
          strstr(logbuf, "nil\tlevel.txt: not a WAV file"), "sound.play / sound.playing, and what cannot play: %s | %s",
          e ? e : "", logbuf);
    {
        int16_t out[4000] = {0};
        int done[MEDIA_MIXER_VOICES];
        int ended = media_mixer_render(&mixer, out, 4000, done);
        for (int i = 0; i < ended; i++) {
            char args[24];
            snprintf(args, sizeof args, "[%d]", done[i]);
            badge_script_event(s, "sound_done", args);
        }
        run(s, 1);
    }
    CHECK(strstr(logbuf, "done\ttrue\tfalse\ttrue") && strstr(logbuf, "after\tfalse") && !media_mixer_active(&mixer),
          "on('sound_done', id) when one ends; sound.stop stops the loop: %s", logbuf);
    e = badge_script_load(s, "snd2", "app 'game' sound.play('flat.wav', {loop = true})");
    stops_all = 0;
    badge_script_load(s, "after", "x = 1");
    CHECK(!e && stops_all == 1 && !media_mixer_active(&mixer), "a program's sounds stop when it goes");
    e = badge_script_load(s, "snd3", "sound.play('tone.wav')");
    CHECK(e && strstr(e, "come from an app"), "sounds come from an app: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "snd4", "app 'game' for i = 1, 4 do sound.play('flat.wav', {loop = true}) end print(sound.play('flat.wav'))");
    CHECK(!e && strstr(logbuf, "nil\tflat.wav: 4 sounds at once at most"), "four at once: %s", logbuf);
    badge_script_load(s, "after2", "x = 1");

    /* videos: the format, then video.play / gfx.video on the sound track's clock */
    {
        media_video_t v;
        const char *why = media_video_parse(RGB_TONE, sizeof RGB_TONE, &v);
        uint32_t index[4];
        size_t largest = 0;
        memcpy(index, RGB_TONE + MEDIA_VIDEO_HEADER, sizeof index);
        const char *bad = why ? why : media_video_index(&v, index, &largest);
        CHECK(!why && !bad && v.w == 32 && v.h == 24 && v.frames == 3 && v.frame_us == 100000 && v.audio_len > 0 &&
              largest > 100 && media_video_ms(&v) == 300 && media_video_frame_at(&v, 150, false) == 1 &&
              media_video_frame_at(&v, 999, false) == 2 && media_video_frame_at(&v, 350, true) == 0,
              "a video's header and index: %s", why ? why : bad ? bad : "");
        CHECK(media_video_parse(TONE_IMA, sizeof TONE_IMA, &v) && media_video_parse(RGB_TONE, 40, &v),
              "a WAV is not a video; a cut one is refused");
    }
    media_mixer_init(&mixer, 256, mixer_free);
    reset();
    range_reads = range_bytes = 0;
    e = badge_script_load(s, "vid", "app 'game' local v, w, h = video.play('clip.mp4') "
                                    "print('vid', v ~= nil, w, h, video.playing(v), sound.playing()) "
                                    "on('frame', function() gfx.video(v, 10, 20) gfx.present() end) "
                                    "on('sound_done', function() print('not mine') end) "
                                    "on('video_done', function(id) print('vdone', id == v, video.playing(v)) end) "
                                    "print(video.play('level.txt')) v = video.play('clip.mp4')");
    CHECK(!e && strstr(logbuf, "vid\ttrue\t32\t24\ttrue\tfalse") && strstr(logbuf, "nil\tlevel.txt: not a video") &&
          media_mixer_active(&mixer), "video.play: its id and size; its sound is not one of the program's: %s | %s",
          e ? e : "", logbuf);
    badge_script_frame(s);
    bool first_frame = reddish(shown_px[20 * 240 + 10]) && reddish(shown_px[43 * 240 + 41]) && shown_px[44 * 240 + 10] == 0;
    long reads_first = range_reads;
    badge_script_frame(s);
    CHECK(first_frame && range_reads == reads_first, "the first frame drawn at 10, 20 (32 x 24); the same frame is not read again: %04x %ld %ld",
          shown_px[20 * 240 + 10], range_reads, reads_first);
    run(s, 150);
    badge_script_frame(s);
    CHECK(reddish(shown_px[20 * 240 + 10]), "the clock is the sound's: nothing played yet, the first frame still: %04x",
          shown_px[20 * 240 + 10]);
    render(s, 1700);                                                   /* 106 ms heard */
    badge_script_frame(s);
    CHECK(greenish(shown_px[20 * 240 + 10]), "106 ms of the sound heard: the second frame: %04x", shown_px[20 * 240 + 10]);
    render(s, 3000);                                                   /* 293 ms */
    badge_script_frame(s);
    CHECK(bluish(shown_px[20 * 240 + 10]) && !strstr(logbuf, "vdone"), "the last frame, not yet the end: %04x | %s",
          shown_px[20 * 240 + 10], logbuf);
    render(s, 200);                                                    /* the sound track ends at 300 ms */
    run(s, 30);
    CHECK(strstr(logbuf, "vdone\ttrue\tfalse") && !strstr(logbuf, "not mine"),
          "on('video_done', id) at its end; the sound track's end is not the program's: %s", logbuf);
    badge_script_frame(s);
    CHECK(bluish(shown_px[20 * 240 + 10]) && range_bytes < 3 * (long)sizeof RGB_TONE,
          "the last frame stays; the file is read a frame at a time: %ld bytes", range_bytes);

    reset();
    e = badge_script_load(s, "vid2", "app 'game' v = video.play('quiet.mp4', {loop = true}) "
                                     "on('frame', function() print('frame', gfx.video(v, 0, 0)) gfx.present() end) "
                                     "on('video_done', function() print('vdone') end)");
    run(s, 150);
    badge_script_frame(s);
    CHECK(!e && greenish(shown_px[0]) && !media_mixer_active(&mixer), "a silent video runs on the badge's clock: %s %04x",
          e ? e : "", shown_px[0]);
    run(s, 200);
    badge_script_frame(s);
    CHECK(reddish(shown_px[0]) && !strstr(logbuf, "vdone"), "looping: the first frame again at 350 ms, no end: %04x",
          shown_px[0]);
    reset();
    e = badge_script_load(s, "vid3", "app 'game' v = video.play('clip.mp4', {loop = true}) sound.play('flat.wav') sound.stop() "
                                     "print('left', sound.playing(), video.playing(v)) video.stop(v) "
                                     "print('stopped', video.playing(), gfx.video(v, 0, 0))");
    CHECK(!e && strstr(logbuf, "left\tfalse\ttrue") && strstr(logbuf, "stopped\tfalse\tnil") && !media_mixer_active(&mixer),
          "sound.stop() leaves the video's sound; video.stop stops it; gfx.video of a stopped one draws nothing: %s | %s",
          e ? e : "", logbuf);
    e = badge_script_load(s, "vid4", "app 'game' video.play('clip.mp4', {loop = true})");
    badge_script_load(s, "after3", "x = 1");
    CHECK(!e && !media_mixer_active(&mixer), "a program's video stops with it");
    e = badge_script_load(s, "vid5", "video.play('clip.mp4')");
    CHECK(e && strstr(e, "videos come from an app"), "videos come from an app: %s", e ? e : "");
    reset();
    e = badge_script_load(s, "vid6", "app 'game' v = video.play('clip.mp4', {sound = false}) print('quiet', v ~= nil, sound.playing())");
    CHECK(!e && strstr(logbuf, "quiet\ttrue\tfalse") && !media_mixer_active(&mixer), "sound = false: no sound track: %s", logbuf);
    badge_script_load(s, "after4", "x = 1");

    /* gfx: a frame buffer the script draws into and presents */
    reset();
    presents = 0;
    e = badge_script_load(s, "gfx", "gfx.clear('black') gfx.present() "
                                    "gfx.rect(10, 20, 5, 4, 0xff0000) gfx.present() "
                                    "gfx.rect(-5, -5, 10, 10, 'white') gfx.rect(300, 0, 5, 5, 'red') gfx.present() "
                                    "gfx.present()");
    CHECK(!e && presents == 3 && presented[0] == 0 && presented[1] == 0 && presented[2] == 5 && presented[3] == 5,
          "present shows only what changed, clipped; nothing to show is nothing: %s %d [%d %d %d %d]", e ? e : "",
          presents, presented[0], presented[1], presented[2], presented[3]);
    CHECK(shown_px[20 * 240 + 10] == 0xf800 && shown_px[23 * 240 + 14] == 0xf800 && shown_px[24 * 240 + 14] == 0 &&
          shown_px[0] == 0xffff, "pixels: red is 0xf800 in RGB565: %04x %04x", shown_px[20 * 240 + 10], shown_px[0]);
    e = badge_script_load(s, "px", "gfx.pixels(238, 0, 4, 1, string.char(0x1f, 0, 0xe0, 7, 0, 0xf8, 0xff, 0xff)) gfx.present()");
    CHECK(!e && shown_px[238] == 0x001f && shown_px[239] == 0x07e0 && presented[2] == 240,
          "gfx.pixels: little endian, clipped at the edge: %s %04x %04x", e ? e : "", shown_px[238], shown_px[239]);
    e = badge_script_load(s, "pxbad", "gfx.pixels(0, 0, 4, 1, 'xx')");
    CHECK(e && strstr(e, "w * h pixels"), "gfx.pixels checks the size: %s", e ? e : "");
    e = badge_script_load(s, "txt", "print(gfx.text(120, 10, 'abcd', 'cyan', 16, 'center'))");
    CHECK(!e && text_x == 104 && strstr(logbuf, "\t32") == NULL && strstr(logbuf, "[txt] 32"), "gfx.text centred on x (width 32): %d %s", text_x, logbuf);
    e = badge_script_load(s, "badcol", "gfx.rect(0, 0, 1, 1, 'nocolour')");
    CHECK(e && strstr(e, "a colour"), "a bad colour: %s", e ? e : "");

    /* frames: on("frame") every frame with dt; the latest touch; a frame's own instruction budget */
    reset();
    clock_ms = 100000;
    e = badge_script_load(s, "frames",
        "on('frame', function(dt, n) local d, x, y = touch() "
        "  if d then gfx.rect(x, y, 2, 2, 'green') gfx.present() end print('f', n, dt, d) end)");
    CHECK(!e && badge_script_wants_frames(s), "a script with on('frame') wants frames");
    badge_script_frame(s);
    clock_ms += 16;
    badge_script_touch(s, true, 50, 60, clock_ms);
    clock_ms += 5;
    badge_script_frame(s);
    CHECK(strstr(logbuf, "f\t1\t0\tfalse") && strstr(logbuf, "f\t2\t21\ttrue") && shown_px[60 * 240 + 50] != 0 && shown_px[59 * 240 + 50] == 0,
          "frames: n and dt; the touch read in the next frame and drawn: %s", logbuf);
    e = badge_script_load(s, "perfq", "print(perf().frames)");
    reset();
    e = badge_script_load(s, "spin", "local k = 0 on('frame', function() k = k + 1 if k == 2 then while true do end end "
                                     "gfx.rect(0, 0, 1, 1, 'red') gfx.present() end) "
                                     "on('message', function() local p = perf() send('perf', p) end)");
    clock_ms += 16;
    badge_script_touch(s, true, 1, 1, clock_ms);
    clock_ms += 7;
    for (int i = 0; i < 3; i++) {
        us_step = i == 0 ? 2500 : 0;
        badge_script_frame(s);
        us_step = 0;
        clock_ms += 16;
    }
    badge_script_shown(s, 12000);
    badge_script_event(s, "message", "[1]");
    run(s, 1);
    CHECK(strstr(errors, "frame: ") && strstr(errors, "too long") && strstr(sent, "\"frames\":3") && strstr(sent, "\"over\":1") &&
          strstr(sent, "\"touch_ms\":7") && strstr(sent, "\"screen_ms\":12") && strstr(sent, "\"max_lua_ms\":2.5"),
          "a frame over its budget fails alone (the next runs); perf: frames, over, touch to present, present to screen, "
          "Lua time: %s | %s", errors, sent);
    CHECK(!badge_script_load(s, "none", "x = 1") && !badge_script_wants_frames(s), "no on('frame'): no frames wanted");

    /* the IMU, and gestures as events */
    reset();
    e = badge_script_load(s, "imu", "local p, r, y, gx, gy, gz, ax, ay, az, still = imu() print(p, y, gz, az, still) "
                                    "on('gesture', function(g) print('gesture', g) end)");
    badge_script_event(s, "gesture", "[\"nod\"]");
    run(s, 1);
    imu_ok = false;
    badge_script_load(s, "noimu", "print('no imu', imu())");
    imu_ok = true;
    CHECK(!e && strstr(logbuf, "10.5\t30.0\t3.0\t0.99000000953674\ttrue") && strstr(logbuf, "gesture\tnod") &&
          strstr(logbuf, "no imu\tnil"), "imu() and gestures: %s", logbuf);

    /* release, and a new script gives the screen back */
    reset();
    e = badge_script_load(s, "rel", "gfx.rect(0, 0, 1, 1, 'red') gfx.present() gfx.release()");
    CHECK(!e && strstr(drawn, "(none)"), "gfx.release gives the screen back: %s", drawn);
    e = badge_script_load(s, "rel2", "gfx.rect(0, 0, 1, 1, 'red') gfx.present()");
    drawn[0] = 0;
    badge_script_load(s, NULL, "");
    CHECK(strstr(drawn, "(none)"), "the screen is given back when the script goes: %s", drawn);

    badge_script_free(s);
    printf("badge_script: %d/%d checks passed\n", checks - fails, checks);
    return fails ? 1 : 0;
}
