# helmet-os · M0: Jarvis server + helmet simulator

The project lives at github.com/ngaut/helmet (public): this software, and the helmet's CAD in `cad/`
(parametric shell, visor drive, turret, checks; `cad/README.md`). On the Mac, `22-update-from-github.command`
brings this folder up to date.

Runs "the helmet speaks → Jarvis answers → the visor moves" on a Mac, with no hardware. Architecture: project doc `system_architecture.md`; measurements: `m0_results.md`; protocol: `protocol/PROTOCOL.md`.

```
helmet simulator (later: the left-ear badge)
   │  WebSocket :8765 (PCM 16 kHz + JSON, device key)
   ▼
Jarvis server (server/jarvis)
   ├─ ASR ─┐
   ├─ TTS ─┴→ mlx-audio :8001 (Qwen3-ASR-0.6B / Qwen3-TTS-0.6B)
   └─ LLM  → your existing server :8000 (Inkling-2-Mini)
```

## Running

Double-click in Finder (Terminal opens; output also goes to `logs/`):

| File | What it does |
| --- | --- |
| `0-keep-awake.command` | Keeps the Mac awake and the screen unlocked while its window is open |
| `1-speech-service.command` | ASR + TTS service (first run downloads the models: ASR ~1 GB, TTS ~2 GB) |
| `2-self-check.command` | Tests the LLM (incl. tool calling), TTS and ASR with latencies → `logs/check.log` |
| `3-jarvis-server.command` | Jarvis server; admin page at http://127.0.0.1:8765/ |
| `4-simulated-helmet.command` | A simulated helmet says seven things (two use the camera), English and Mandarin (Jarvis's voice plays on the Mac speaker) → `logs/sim.log` |
| `6-open-motion-game.command` | Opens the default motion game (Cyber Orb) in Chrome |
| `7-badge-inspect.command` | Read-only look at the badge on USB: chip, flash, partition table, installed app |
| `8-badge-flash.command` | Writes a badge firmware: right-ear motion or left-ear voice (shows the plan, asks, backs up first) |
| `15-splash-fast.command` | Restarts Splash with Jarvis's chat template and `--idle-release off` (see Latency) |
| `19-web-simulator.command` | Opens the web simulator in Chrome (see Web simulator) |
| `22-update-from-github.command` | Updates this folder from GitHub (fast-forward only; the first run asks you to sign in to GitHub) |
| `install-extension.command` | Opens Chrome's extensions page and the extension folder (see Motion games) |

Measurements, experiments and one-off upgrades are in `tools/` (same numbers as before):

| File | What it does |
| --- | --- |
| `tools/5-reasoning-test.command` | Compares parameters that shorten LLM reasoning → `logs/think.log` |
| `tools/9-vision-test.command` | Can the LLM read a test picture, and does the Mac camera work? → `logs/vision.log` |
| `tools/10-splash-info.command` | Read-only: how Splash (the Inkling server) was started, its vision options, `/v1/models` |
| `tools/11-splash-vision.command` | Upgrades Splash to 1.7.3 (Inkling vision) and restarts Inkling; asks before each step |
| `tools/12-splash-status.command` | Read-only: Splash's version, start options and `/status` (Neural Engine, cache, memory) → `logs/splash_status.log` |
| `tools/13-gpu-usage.command` | Read-only: GPU busy % and tokens/s with one answer and four at once → `logs/gpu_usage.log` |
| `tools/14-fast-reply-test.command` | Experiment: answers with and without the model's own reasoning (text completions) → `logs/fast_reply.log` |
| `tools/16-cache-diag.command` | Read-only: where the next prompt stops matching Splash's cache → `logs/cache_diag.log` |
| `tools/17-multi-turn-test.command` | Experiment: thought wordings over 11-turn conversations → `logs/multi_turn.log` |
| `tools/18-studio-record.command` | Records the product film's conversation (`sim/studio`) |
| `tools/20-llm-ab-test.command` | A candidate LLM against Jarvis's current one on Jarvis's own requests (`python -m jarvis.llm_ab`) |
| `tools/21-splash-upgrade.command` | Upgrades Splash (Homebrew) and measures whether Jarvis got faster |
| `tools/22-llm-speed.command` | How fast Jarvis's LLM is on Jarvis's own requests (`python -m jarvis.llm_speed`) |
| `tools/23-models.command` | Read-only: the models on this Mac, their sizes, and which ones Jarvis uses → `logs/models.log` |

Or from a terminal:

```bash
scripts/start_audio.sh
scripts/check.sh            # --think also runs the reasoning comparison
scripts/start_jarvis.sh     # -v for debug logging
scripts/sim.sh                         # interactive: type + Enter to talk; /r talk via the Mac mic (Enter stops); /stop interrupts; /q quits
scripts/sim.sh --text "Close the visor."
scripts/sim.sh --turret                # pretend a turret is installed
scripts/sim.sh --block-visor           # pretend the visor is blocked and see how Jarvis reports it
```

- Needs Python 3.11+ (`uv` preferred). The scripts create their own virtualenvs and reinstall when `requirements.txt` changes.
- The first run creates `config.toml` with a random device key (printed in the terminal; the helmet firmware uses the same key).
- If the TTS service is down, Jarvis falls back to macOS `say` and retries the service after a minute.
- Per-turn latencies go to `logs/turns.jsonl` and the admin page.

## The left-ear badge: Jarvis's face, microphone and speaker

`firmware/ear-voice/` joins the home Wi-Fi, finds Jarvis on the Mac by UDP broadcast (port 8766),
pairs once (approve the six-digit code shown on the badge on the admin page) and then uses the
protocol in `protocol/PROTOCOL.md`: hold the screen to talk. Details: `firmware/ear-voice/README.md`.
`python tests/test_badge_client.py` runs the badge's C client against this server.

### Lua scripts on the badge (no reflashing)

The badge runs one sandboxed Lua 5.4 script that can hold the face and the side lighting (both
ears), react to Jarvis's phases, the visor and the replies, run timers and talk to Jarvis. Put it
in `badge_scripts/<helmet>/<node>.lua` (e.g. `badge_scripts/main/left-badge.lua`): Jarvis sends it,
signed with the badge's key, when the badge connects, and `POST /api/script` changes it live (a
script the badge refuses is not kept, and the old one goes on). The badge keeps it across restarts. Or just ask Jarvis ("make the side lights pulse while you
think"): its `badge_program` tool has the local LLM write the program, which the badge checks before
it is kept. Libraries in `badge_scripts/lib/` are kept on the badge too (sent when they change) and
every program runs on `home`, the badge's own screen: Jarvis's `badge_show` tool puts a card, a
countdown, a counter, a list or a progress bar there at once, with no program. API, limits and examples: `badge_scripts/README.md`; the web
simulator's left badge runs `badge_scripts/sim/left-badge.lua` if there is one (copy
`badge_scripts/examples/thinking-pulse.lua` there: the arcs breathe while Jarvis thinks).

### Face styles on request

Nothing is preset: ask Jarvis for a look ("make my face Matrix style, green code rain", "a
TiDB-themed face") and its `badge_face_style` tool has the local LLM describe the style as a short
JSON spec (palette, background, eye and mouth shapes, letters, motion, per-mood changes), which the
badge library `facekit` draws for every mood, listening, thinking, and speaking with the voice's
level. Writing a spec takes the model a few seconds and cannot crash; with `[llm] face_mode =
"code"` the model writes the whole style as Lua instead (`face.draw(s, dt)`: freer, but slower).
Jarvis tries it on the badge: `home` draws it once in every mood (and phase, for a code style) and
answers `face_ok` (about half a second for a spec) or `face_error`, and a style that fails is sent
back to the model with the error, up to three tries. Letter and glyph faces are alive: every block of a
letter is a particle on a spring, so the letters fly apart and land in each mood's shape (T and D
become O O when surprised, > < when angry, - - when sleepy, hearts in love) and squash, overshoot
and settle; happy letters hop in a wave (T, I, D, B in turn), sad ones droop and cry, sleepy ones
let Zs drift up, thinking spins a lit block round a letter, while Jarvis thinks a block of data
hops eye to eye like a replica, the mouth letter opens like a level meter with Jarvis's voice,
and now and then an idle letter scatters and snaps back, like a region rebalancing
(`motion.morph`, 0-2, sets how much; 0 keeps plain letters). Jarvis keeps a style by name in `face_styles/<name>.lua` (and
`<name>.json`, its spec; local data); "switch to the matrix face" picks a kept one, "normal face" goes back to the built-in face, and the choice stays after a
restart (`face_styles/current.txt`). The style in use goes to the badge as the library `face`, and
`home` draws it in the frame buffer; the firmware shows it in every phase (`gfx.face(true)`), gives
programs the face's mood (`on("mood")`) and Jarvis's voice level (`voice_level()`), and a press on
the face still talks to Jarvis. Code: `server/jarvis/faces.py`, `badge_scripts/lib/facekit.lua`, `badge_scripts/lib/home.lua`;
`tests/face_sheet.py` draws specs in every mood on the web simulator.

## Standing instructions: everyday agents without code

Tell Jarvis what to do later or again, and it keeps a standing instruction (`server/jarvis/standing.py`):
"remind me in 20 minutes to stretch", "every morning at 8 tell me the weather", "when I close the
visor, say the battery". Each is a trigger (once, daily with weekdays, every N minutes, or an event:
the helmet coming online, the visor opening or closing, a nod or a head shake, or the badge's
program sending a named message) and one sentence. When it is due, the sentence goes to Jarvis as a
turn of its own, so it can use every tool; nothing new runs on the Mac. Jarvis manages them with its
tools `standing_add` / `standing_list` / `standing_remove` and sees them in its status note;
`GET /api/standing` lists them. They live in `standing.json` (local data). A timed one waits while the
wearer or Jarvis talks, or while the helmet is offline or in `[standing] quiet` hours, and is skipped
if that lasts over 30 minutes; event ones run at most once a minute (the online one once an hour).

## The helmet without the reactor controller

The two ear badges are enough. The left badge also drives the visor: it talks to the visor's
ESP32-C3 receiver over ESP-NOW on the home Wi-Fi's channel, so `visor_set {"open": true|false}`
goes Jarvis → left badge → receiver, and the visor state (closed / open / closing / opening)
comes back the same way. Both badges show the reactor's side lighting while the visor is closed.
The reactor controller is optional: with `firmware/reactor` it finds the badges' channel and
takes over the lighting and its sound cues. The receiver must list the left badge's MAC
(`7-badge-inspect` says whether it does; otherwise `firmware/visor-receiver`).

## Latency

What a turn costs, and what the server does about it (measured on the Mac, 2026-11-25):

| Turn | First audio | How |
| --- | --- | --- |
| "Close the visor." / "把面罩合上" | 0.10 s | plain visor orders are matched locally (`local_command`): no LLM; the acknowledgement is spoken while the visor moves |
| "What is the battery level?" | 0.35 s (0.7 s before the thought and prewarm below) | a live status note (battery, visor, time) goes with each question, so no tool round |
| "现在几点？" | 0.7-1.35 s (1.2 s before) | same; slower when the model still adds a thought of its own, which "你好，现在几点？" often gets |
| Spoken "take a look and tell me what you see" | 0.63 s after speech ends (1.3 s before prewarm) | partial transcripts while talking start the camera early; the frame is prefilled while the wearer is still talking |

- Splash reuses its cached prompt only for a strict prefix, so the conversation is append-only:
  the status notes stay in the history, and the history is cut by half at once, not a turn at a time.
- It also forbids announcing an action without its tool call, which the earlier "acknowledge in
  the same reply" wording sometimes caused.

### Inkling without its reasoning (2026-11-26)

Inkling 2 opens its own messages and writes a thinking message before every answer, even at
`reasoning_effort = "none"` (about 200 characters, 0.4 s). Splash's code shows why nothing stops
it: the effort only reaches the model as a "Thinking effort level: 0" line, `enable_thinking: false`
renders the same, and a thinking budget acts only where generation starts inside a thinking block,
which never happens for this model (`server/chat_format.py`, `docs/server.md` in Splash 1.7.3).

So Jarvis writes the thought itself. `server/jarvis/templates/inkling2_jarvis.jinja` is Inkling's
own template plus one variable, `jarvis_thought`: when a request sets it, the prompt ends with
that thinking message already closed, and the model's first token is its answer or a tool call.
Requests that do not set it (any other app using Splash) render exactly as before. Jarvis sends
the thought back as each reply's `reasoning_content`, which renders the same tokens, so the next
prompt still extends the cached one. `[llm] thought` / `thought_zh` set the wording; a Chinese
question gets a Chinese thought, because with the English one the model added reasoning of its
own in 10 of 15 Chinese turns (0 of 15 with the Chinese one).

| Measured | Model's own reasoning | Our thought |
| --- | --- | --- |
| First output, 30 single questions (`5-reasoning-test`) | 557 ms | 168 ms |
| Answer done | 679 ms | 317 ms |
| Right answer or tool | 30/30 | 29/30 (asked about a bike ride, it chose to `look` at the weather) |
| 11-turn conversations, later turns that still reasoned (`17-multi-turn-test`) | all | 2 of 30 |
| Tool choice in those conversations | | 33/33 |

`15-splash-fast.command` restarts Splash with `--chat-template-file` pointing at that template, and
with `--idle-release off`: by default Splash frees the model after 10 minutes without a request,
and the next question then waits about 1 s (`Weights restored in 1.01 s`, longer if macOS has
dropped the files from memory). Without our template the thought is ignored and Inkling reasons
as before.

### Prewarm: prefill before the question (2026-11-26)

Splash prefills about 90 ms plus 0.9 ms a token (fit over 107 requests), and keeps a conversation's
state only at whole 32-token pages, so every turn used to prefill 100-400 tokens: the end of the
previous reply, a local visor turn, the new status note, the question. Now Jarvis sends a
one-token request with everything up to where the next question goes (system prompt, history, a
status note) after each turn, when a helmet connects and when the wearer starts talking; an early
camera frame goes in as a message of its own right before the question, so it is prefilled while
the wearer is still talking (about 600 tokens, 0.75 s). The question then adds only its own words
and the thought, about 50 tokens. The turn reuses the status note made when the wearer started
talking, so the prompt matches even if the minute changes. With `priority = "foreground"` Jarvis's
turns go ahead of other apps' requests and the prewarm runs as `background`. A prefill that is
already running still delays a turn that starts during it (Splash runs one at a time), so the one
at connect waits 1.5 s and is dropped if a turn has started.

What does not help (measured or read in Splash's code): the Neural Engine (Splash uses it only for
long prompts of dense models; Inkling-2-Mini is a mixture of experts, `/status` says "the target's
FFN layers are not all dense"); `temperature 0` (within noise); a bigger GPU share (one answer
already keeps the GPU 99% busy at about 96 tokens/s; four at once reach 191 tokens/s, so a single
reply is limited by the time of each decode step, not by free cores). What remains per turn is
prefilling the new part of the prompt (the previous reply, the status note, the question and the
thought, about 80-130 tokens, 150-250 ms) and the answer itself.

## Vision: the helmet's camera, or the Mac's

A helmet with its own camera (the crown turret's: cap `camera`, cmd `camera_snap`, see
PROTOCOL.md) is looked through first; otherwise Jarvis looks through the Mac's webcam. Ask "what
do you see?", "what am I holding?", "read this for me". Today only the web simulator has the
turret camera.

- When the words suggest eyes are needed (English or Chinese, `wants_eyes` in `turn.py`), the
  camera starts the moment the transcript is ready and the frame goes into the first LLM
  request: one model call, with the conversation and tools, no tool round. A false guess costs
  a camera blink and ~0.3 s of image prefill.
- Otherwise the model can still call the `look` tool: one frame, a vision call, and that answer
  is spoken directly.
- The camera waits for auto-exposure by watching the frames' brightness (`settle_s` is only the
  upper limit), not a fixed delay.

The vision model is Inkling-2-Mini itself, on the same server as the conversation (it reads
images natively), so no second model is needed. Splash 1.7.2 serves Inkling as text only;
1.7.3 adds its vision tower and downloads the 0.64 GB projector at the next start
(`tools/11-splash-vision.command` does the upgrade and restart). A separate vision model can
be configured in `[vision]` (`scripts/start_vision.sh` runs mlx-vlm on port 8002), but is not needed.

- The camera opens only for a look and is released right after (about a second of camera light).
  Set `keep_open = true` in `[vision]` for faster looks with the light always on.
- No picture is stored unless `save_last = true`. Pictures never leave the Mac.
- macOS asks once whether Terminal may use the camera; allow it, then restart the Jarvis server.
- `tools/9-vision-test.command` checks that the model reads a test picture (text "HELMET 42", a red
  square) and that the camera works.

## Motion games: the Helmet Motion extension

`extension/` is a Chrome / Edge extension that turns the helmet's head tracking into phone-style motion sensor events for third-party web motion games. Install: double-click `install-extension.command`, then turn on Developer mode and drag the folder in (`extension/README.md`). First target game: Cyber Orb, https://orb.enclavegames.com/.

```bash
python tests/test_extension.py /path/to/Cyber-Orb   # real extension + real game in Chrome, incl. a cross-origin iframe, 23 checks
```

The head tracking comes from the right-ear badge: `firmware/ear-motion/` (ESP-IDF 5.5.4) fuses its
IMU and serves the BLE motion service of `protocol/PROTOCOL.md`; the extension's "Connect helmet"
button pairs with it directly. Build, host test and flashing: `firmware/ear-motion/README.md`.

## Security

- The server listens on the LAN (the helmet must reach it), so the device key must not be the default: the server refuses to start on the LAN with `change-me`.
- The admin page and `/api` answer localhost only, because they show conversations and can speak for the helmet (which moves the visor). They also refuse unexpected `Host` headers (DNS rebinding) and non-JSON POSTs (cross-site requests). Set `server.admin_from_lan = true` to open them to the LAN.
- Jarvis only gets tools for parts the helmet reported; there is no laser tool. The node that carries out a command re-checks it.
- Every badge gets its own key when it is paired (`devices.json`, beside `config.toml`, mode 0600)
  and can be revoked on the admin page. The simulator and the mainboard use `server.device_key` as
  device `shared`.
- No key crosses the network: `hello` names the device, the server proves it knows the key
  (`challenge`), then the client proves it (`auth`), both HMAC-SHA256 over fresh nonces
  (`server/jarvis/auth.py`, `protocol/PROTOCOL.md`). A device on the LAN that answers the badge's
  discovery broadcast gets no key and no audio; the badge tries every answer until one proves the
  key. A badge never pairs again by itself; holding its link dot for 3 s does.
- Badge scripts (`badge_scripts/`) are signed per connection (only the Jarvis that proved the key,
  no replay), are Lua source only (no bytecode), and run sandboxed: no files, network, keys or
  audio, with memory and instruction limits.
- Not covered yet: the connection is not encrypted (audio and text after the handshake can be read
  by a device that intercepts LAN traffic); the first pairing trusts the first Jarvis that answers;
  the badge keeps its key in NVS without flash encryption.
- Transcripts and replies are logged in `logs/turns.jsonl` and `logs/jarvis.log`; camera pictures are
  never saved unless `vision.save_last` is on.

## LLM settings (measured with Inkling-2-Mini)

- `reasoning_effort = "none"` in `[llm] extra` shortens Inkling's reasoning (about 2.5 s to about
  1.5 s to the first text, median of 5); the finished thought above removes it.
- Reasoning counts against `max_tokens`, so it is set high (16384). A truncated answer logs a warning.

## Changing models / voice

In `config.toml`:

- `[llm] model`: `nokeepai/Inkling-2-Mini-Prime-GGUF:Q4_K_M`. Prime v1.1 since 2026-11-29: the same
  26.4B MoE (3.4B active), a retrained Prime add-on against thinking loops (by its developer: loops
  1.6% -> 0.8% of 640 held-out runs, median thinking 318 -> 137 tokens, 15/15 hard debugging tasks);
  Q4_K_M is 17.78 GB. Taken without our own A/B test. Splash follows the repository's default branch:
  restarting it with `15-splash-fast.command` downloads the new file.
- No local model (a Mac without the memory for Inkling): `[llm] provider = "cloud"` with `url` and
  `model` of any OpenAI-compatible service that does tool calls (and images, for the camera). Its key
  goes in the environment, not in a file: `export JARVIS_LLM_API_KEY=...` in `~/.zprofile`, then a new
  Terminal window. Splash's own request fields are then not sent, and `max_tokens` is capped at
  `cloud_max_tokens` (4096). Speech recognition and synthesis stay local (`1-speech-service.command`,
  about 3 GB).
- `[asr] model`: e.g. `mlx-community/Qwen3-ASR-1.7B-8bit` (more accurate, slower).
- Jarvis speaks English by default and switches to the wearer's language when spoken to in another one (`lang_code = "auto"` lets the TTS follow).
- `[tts] model`, `voice`, `instruct`:
  - English voices: Ryan (default), Aiden. Mandarin voices: Vivian, Serena, Uncle_Fu, Dylan (Beijing), Eric (Sichuan).
  - `instruct` sets the speaking style (1.7B models only).
  - To design Jarvis's voice from a text description, use `…-1.7B-VoiceDesign-bf16` and put the description in `instruct`.

## Web simulator

`19-web-simulator.command` opens `http://127.0.0.1:8765/sim/` in Chrome: both ear badges running
their firmware (WebAssembly; the left one with its own Jarvis client, voice.c and jv_client.c),
the visor receiver, the crown turret with its controller and camera,
the 3D helmet from the CAD and the room the camera sees, talking to this Jarvis. See
`sim/web/README.md`.

The same simulator also runs as a website, without a Mac: on Vercel, with its own Jarvis in the
page and a cloud model behind an access code (`sim/cloud/README.md`: how to deploy it).

## Version control

The project is on GitHub (`ngaut/helmet`, public), the CAD in `cad/`. `22-update-from-github.command`
brings a Mac up to date (fast-forward only, so local edits are never overwritten). `.gitignore` keeps
private and generated files out (config.toml, devices.json, grants.json, standing.json, face_styles,
logs, helmet_model.bin, venvs, builds). Keys, passwords and the like never go in the repository: on a
Mac they live in config.toml or the environment, on Vercel in the project's environment variables.

## Tests (no models needed)

```bash
bash tests/run_all.sh                  # every suite below
.venv/bin/python tests/test_e2e.py     # fake LLM / ASR / TTS + real server + simulator, 97 checks
```

Covers:
- typed and spoken input; English and Mandarin; tool calls; tool calls written into the text; bad arguments (non-object, NaN);
- a blocked visor reported honestly; LLM failure (error event + spoken apology);
- barge-in while generating and while the reply is still playing; interrupted exchanges kept in history;
- wrong device key; junk messages; history across reconnects;
- reasoning / Markdown removal; sentence splitting; TTS sample-rate probing; continuous chunked resampling;
- admin guards (cross-site POST, bad JSON, DNS rebinding);
- standing instructions (`tests/test_standing.py`): triggers, the tools, runs after a turn, quiet hours, events, restarts.

## Layout

```
extension/       Helmet Motion browser extension (motion games)
firmware/        ear-motion: right-ear badge head tracker (BLE motion service) + side lighting
                 ear-voice: left-ear badge, Jarvis's face, microphone and speaker (Wi-Fi), drives the visor
                 common/: what both badges share: the platform (sdgoods_board, sdgoods_launcher, lvgl with
                   lvgl_patches, jpegenc, sugarat_imu), the face (badge_face), the data store (app_data_store),
                   the motion fusion (motion) and the reactor side lighting (helmet_light)
                 common/badge_script, common/lua: the badge's Lua sandbox (Lua 5.4.7)
                 common/turret_ctl: the crown turret's motion controller (the turret node: firmware/turret/core)
                 reactor: optional reactor controller patch (follow the badges' channel)
                 visor-receiver: rebuild the visor's ESP32-C3 with the left badge's MAC
badge_scripts/   Lua scripts the badges run (<helmet>/<node>.lua), pushed by Jarvis
server/jarvis/   gateway (WebSocket + admin page), turn pipeline, tools, backends (ASR / LLM / TTS), self-check
sim/             helmet simulator (helmet_sim.py), film studio, web simulator sources (sim/web)
server/jarvis/sim_web/  the web simulator page and its WebAssembly modules
protocol/        protocol description
tests/           fake services + end-to-end test
scripts/         start scripts (*.command are the double-click versions)
tools/           double-click measurements, experiments and one-off upgrades
```

## Not done yet (later milestones)

- Opus encoding (for the real badge).
- Server-side endpointing (today the helmet sends `turn end`; on the badge: push-to-talk, or wake word + silence detection).
- Persistent memory (history is in memory and lost on restart).
- Echo cancellation / talking over Jarvis.
- Multi-node routing (several helmet nodes at once). Today the left-ear badge is the only node: it
  drives the visor receiver itself (`visor` cap), so no routing is needed yet.
- Encrypting the badge connection (see Security).
- Mail, calendar and similar tools: the first round keeps the finished thought (fast), rounds after
  a tool result let the model reason, and slow tools get a spoken "let me check" first.
