# Badge scripts

Lua scripts for the ear badges: new behaviour without flashing new firmware.

```
badge_scripts/<helmet>/<node>.lua      the script that badge runs
badge_scripts/main/left-badge.lua      the wearer's left badge (none yet)
badge_scripts/sim/left-badge.lua       the web simulator's left badge
badge_scripts/examples/                scripts to copy (not sent anywhere)
badge_scripts/lib/<name>.lua           libraries every badge keeps: a program loads one with use("<name>")

Only examples/ and lib/ are in git: the rest is this Mac's own data (Jarvis writes and removes those files),
like devices.json. To give the simulator the demo:
    cp badge_scripts/examples/thinking-pulse.lua badge_scripts/sim/left-badge.lua
```

The file is the truth. When a badge connects, its hello names the SHA-256 of the script it
keeps; if that is not this file, Jarvis sends the file, signed with that badge's own key over
this connection's nonces (so nobody else can send one, and an old one cannot be replayed). The
badge keeps it in flash (a file in its appdata directory, up to 32 KB, replaced atomically and
CRC-checked; NVS, up to 8 KB, only on a firmware without the appdata partition) and runs it at
once, and after every restart. No file means no script: a badge that keeps one is
told to remove it.

When the badge refuses a script (a syntax error, an error at its top level), it goes on running
the one it had, and `/api/script` answers 422 with the error and puts the previous file back.
If the badge restarts after a crash while a script ran, it removes the script and says so in its
hello; Jarvis then does not send it by itself (send it again with `/api/script` once it is fixed).

## Jarvis writes them

Ask Jarvis for a badge behaviour ("make the side lights pulse while you think", "让徽章在你说话
的时候显示爱心"). It calls its `badge_program` tool: the local LLM (the `[llm]` server, Splash on
the Mac) gets the API below, the program the badge runs now and the request, and writes the Lua;
the badge checks it by loading it and running it for a moment (a syntax error or an error in its
first events comes back), and an error goes back to the LLM to fix, three tries at most. Only a
program the badge took is saved here; the one before goes to `<helmet>/.history/` (the last 20).
When none works, the badge keeps what it had. "Back to normal" removes the program. The prompt is
`GEN_SYSTEM` in `server/jarvis/scripts.py`.

## By hand

Change a script while Jarvis runs (local admin API):

```
curl -s localhost:8765/api/script -H 'content-type: application/json' \
     -d '{"helmet": "main", "node": "left-badge", "code": "on(\"start\", function() face(\"happy\") end)"}'
curl -s localhost:8765/api/script-msg -H 'content-type: application/json' \
     -d '{"helmet": "main", "node": "left-badge", "data": {"hello": 1}}'      # to on("message")
curl -s localhost:8765/api/scripts                                            # files, badges, events
```

`/api/script` saves the file and sends it to the badge now; `"code": ""` removes it.

## The API

The whole list is in `firmware/common/badge_script/include/badge_script.h`:

| | |
|---|---|
| `print(...)`, `now()` | log; milliseconds since boot |
| `after(ms, fn)`, `every(ms, fn)`, `cancel(id)` | timers (16; `every` at least 20 ms; a failing `every` stops) |
| `on(event, fn)` | `start`, `phase` (listening / thinking / speaking / idle), `link`, `text` (transcript / reply), `message` (from Jarvis), `visor` ({online, open, moving}), `touch` (tap / double_tap), `mood` (the face's mood as the screen shows it) |
| `face(mood)` / `face(nil)` | hold a mood on the screen while Jarvis is idle / give it back |
| `light(style, glow)` / `light(nil)` | hold the side lighting on both ears: `"core"`, `"ring"`, `"arcs"`, glow 0..255 / give it back to the visor |
| `show(text [, ms [, color]])` | a line of text on the screen |
| `draw(shapes)` / `draw(nil)` | its own picture instead of the face: fill, circle, rect, line, arc, text (0..239) |
| `picture(source)` | the camera's view (`"camera"`) or a public image, on the screen |
| `tone(freq, ms [, vol])`, `melody(notes)` | beeps and tunes through the speaker (not while Jarvis speaks) |
| `battery()`, `mic_level()`, `voice_level()`, `brightness(pct)` | the battery, how loud it is around, how loud Jarvis's voice is (0..100, 0 unless speaking), the backlight |
| `say(text)` | Jarvis says it aloud (phase `speaking` meanwhile; the wearer talking interrupts it) |
| `ask(prompt, fn)` | an answer from Jarvis's language model (prompt up to 64 KB, answer up to 16 KB, one question at a time) |
| `jarvis(tool, args, fn)` | a helmet action: visor_set, turret_aim, turret_home, look, badge_face, status_get, time_now |
| `tell(text)` | a whole conversation turn, like something the wearer said but marked "(from the badge program)" |
| `command(name, description, fn)` | teach Jarvis a new command: its language model calls `fn(details)` as a tool |
| `status(text)` | a line in Jarvis's status note, so it knows what the program is doing |
| `fetch(url, fn)` | a public web page or API through the Mac (never the Mac or the LAN, also checked when connecting); JSON up to 15 KB and 7 levels as a table, else the first 15 KB of text |
| `clock(fn)`, `remember(key, value)`, `recall(key, fn)` | the local time; values kept on the Mac |
| `send(name, data)` | a `script_event` to Jarvis (shows in its log and `/api/scripts`); 16 KB of JSON, 20 at once then 10 a second; false when not sent |

| `on("frame", fn(dt_ms, n))` | every display frame (up to 60 a second) while the program has it: realtime programs, games |
| `touch()` | the finger now: down, x, y on the 240 x 240 canvas (a press inside it is the program's while it holds the screen; the ring around it still talks to Jarvis) |
| `gfx.clear`, `gfx.rect`, `gfx.text`, `gfx.pixels`, `gfx.present`, `gfx.release` | a 240 x 240 frame buffer: draw, then `present()` shows what changed; text in the badge's fonts (16 px, or 32 for English and digits) |
| `gfx.face(on)` | the frame buffer is the face (a face style, `home` uses it): shown while Jarvis listens, thinks and speaks too, and presses on it talk to Jarvis |
| `imu()` | the head now: pitch, roll, yaw (degrees; yaw drifts slowly), rates (deg/s) and acceleration (g) in the head frame, still; nil without an IMU |
| `on("gesture", fn(name))` | `"nod"`, `"shake"` from the badge's own detector (Jarvis gets them too: standing instructions on `nod` / `shake`) |
| `perf()` | frames, fps, Lua time per frame, frames over budget, touch to present, present to screen |
| `use(name)` | a library kept on the badge (below), run once; returns what it returns |

The requests through Jarvis are rate-limited per badge (`RATES` in `server/jarvis/scripts.py`).

Plus `string`, `table`, `math`, `utf8`, `coroutine` and the safe base functions. No `io`, `os`,
`require`, `load` or `debug`: a script cannot touch files, the network, keys or audio.

A new script gets the current `link`, `phase` and `visor` right after `start` (they are otherwise
sent only when they change).

Realtime: the screen asks for a frame every display frame (60 Hz while a program has
`on("frame")`; the platform's fast loop is on then) and the script's task runs it at once: the
latest touch (read fresh at the start of the frame), the program's handler, `gfx.present()`, and
the screen redraws only the rectangle that changed. In the web simulator a press or a move reaches
the screen in the next frame (`tests/test_sim_web.py` counts it); on the badge the frame is the
same, the milliseconds are not measured yet. A frame has its own budget (60 000 instructions); the
Lua state uses generational garbage collection, for short pauses.

Limits on the badge: 32 KB of source, 256 KB of memory, 200 000 VM instructions per call (pattern
matching counts too), 40 nested C calls (`pcall`, callbacks from `gsub` or `table.sort`,
metamethods), 16 timers. Over a limit the call gets a Lua error; errors are reported to Jarvis as
`script_error` and the badge carries on. The script runs on its own task (96 KB stack in PSRAM).

## Libraries and the home screen

`lib/` holds Lua libraries Jarvis keeps on every badge that takes files (PROTOCOL.md "Files"): it
sends the ones the badge does not have or has in another version, before the program, and the
program loads one with `use "<name>"` (once; later calls return the same value). They run with the
program's globals and count against its limits. Change one here and every badge gets it at its
next connection, without new firmware.

| | |
|---|---|
| `core` | `on(event, fn)` stays one handler per event for the program, while libraries add their own with `core.listen(event, fn)`; the program holds the screen from `draw(shapes)` until `draw(nil)` |
| `ui` | shape lists for `draw()`: `ui.countdown{title, left, total, color}`, `ui.card{title, text}`, `ui.counter{title, value}`, `ui.list{title, items}`, `ui.progress{title, value, max}`; `ui.clock(ms)` |
| `sfx` | `sfx.play(name)`: beep, tick, ok, error, chime, alarm, win, lose |
| `home` | the badge's own screen under every program: shows Jarvis's `badge_show` widgets (a tap closes one; a countdown rings, can have Jarvis say something, and tells Jarvis `widget_done`); while the program holds the screen, a widget is one line of text |

Every program runs on `home` (Jarvis puts `use "home"; ` in front of its first line; `[scripts]
home = false` turns that off), so "show a 25-minute countdown" needs no program at all: Jarvis's
`badge_show` tool sends the widget and it shows at once. A program written for the badge only
needs to do what the widgets cannot.

The badge's 16 px text draws ASCII and 1074 more characters: the platform font's and the Wi-Fi
setup font's 1052 common Chinese characters, chained (`server/jarvis/data/badge_builtin16.txt`
lists them). Large text (size 32) is ASCII only. Rarer characters are not drawn (boxes), and there
is no plan to send fonts: `badge_show` refuses text it cannot draw, and the model says it with
other words.

The left badge reads its own IMU (the QMI8658, through `sugarat_imu` on the touch controller's I2C
bus, 100 Hz) into the same fusion and nod / shake detector as the right badge
(`firmware/common/motion`); in the web simulator both are fed from the page's head pose.

Which badges run scripts: the left badge (ear-voice firmware) and the web simulator's left badge.
The right badge (ear-motion) does not yet; it follows the left badge's side lighting, so `light()`
shows on both ears.
