# Badge scripts

Lua scripts for the ear badges: new behaviour without flashing new firmware.

```
badge_scripts/<helmet>/<node>.lua      the script that badge runs
badge_scripts/main/left-badge.lua      the wearer's left badge (none yet)
badge_scripts/sim/left-badge.lua       the web simulator's left badge
badge_scripts/examples/                scripts to copy (not sent anywhere)

Only examples/ is in git: the rest is this Mac's own data (Jarvis writes and removes those files),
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
| `on(event, fn)` | `start`, `phase` (listening / thinking / speaking / idle), `link`, `text` (transcript / reply), `message` (from Jarvis), `visor` ({online, open, moving}) |
| `face(mood)` / `face(nil)` | hold a mood on the screen while Jarvis is idle / give it back |
| `light(style, glow)` / `light(nil)` | hold the side lighting on both ears: `"core"`, `"ring"`, `"arcs"`, glow 0..255 / give it back to the visor |
| `send(name, data)` | a `script_event` to Jarvis (shows in its log and `/api/scripts`); at most 4 KB of JSON, 20 at once then 10 a second; returns false when not sent |

Plus `string`, `table`, `math`, `utf8`, `coroutine` and the safe base functions. No `io`, `os`,
`require`, `load` or `debug`: a script cannot touch files, the network, keys or audio.

A new script gets the current `link`, `phase` and `visor` right after `start` (they are otherwise
sent only when they change).

Limits on the badge: 32 KB of source, 256 KB of memory, 200 000 VM instructions per call (pattern
matching counts too), 40 nested C calls (`pcall`, callbacks from `gsub` or `table.sort`,
metamethods), 16 timers. Over a limit the call gets a Lua error; errors are reported to Jarvis as
`script_error` and the badge carries on. The script runs on its own task (96 KB stack in PSRAM).

Which badges run scripts: the left badge (ear-voice firmware) and the web simulator's left badge.
The right badge (ear-motion) does not yet; it follows the left badge's side lighting, so `light()`
shows on both ears.
