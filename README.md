# helmet-os: Jarvis for the helmet

The software of the helmet at github.com/ngaut/helmet (public), with the helmet's CAD in `cad/`
(`cad/README.md`). A Mac runs Jarvis; the helmet's ear badges talk to it over the LAN.
`22-update-from-github.command` brings the Mac's folder up to date.

```
left-ear badge (voice, face, visor)    right-ear badge (head tracking, BLE)    crown turret (camera)
        │  WebSocket :8765 (PCM 16 kHz + JSON, per-badge key)                         │
        ▼                                                                             ▼
Jarvis server (server/jarvis) ── ASR / TTS → mlx-audio :8001 (Qwen3-ASR-0.6B / Qwen3-TTS-0.6B)
                              └─ LLM       → Splash :8000 (Inkling-2-Mini-Prime)
```

Protocol: `protocol/PROTOCOL.md`. Architecture and measurements: the project docs
`system_architecture.md`, `m0_results.md`, `splash_inkling_speedup.md`.

## Running

Double-click in Finder (Terminal opens; output also goes to `logs/`):

| File | What it does |
| --- | --- |
| `0-keep-awake.command` | Keeps the Mac awake and the screen unlocked while its window is open |
| `1-speech-service.command` | ASR + TTS service (the first run downloads the models, about 3 GB) |
| `2-self-check.command` | Tests the LLM (with tool calls), TTS and ASR and their latencies → `logs/check.log` |
| `3-jarvis-server.command` | Jarvis; admin page at http://127.0.0.1:8765/ (pairing, devices, logs) |
| `4-simulated-helmet.command` | A simulated helmet says seven things in English and Mandarin → `logs/sim.log` |
| `6-open-motion-game.command` | Opens the default motion game (Cyber Orb) in Chrome |
| `7-badge-inspect.command` | Read-only look at a badge on USB: chip, flash, partition table, installed app |
| `8-badge-flash.command` | Writes a badge firmware, right-ear motion or left-ear voice (shows the plan, asks, backs up first) |
| `15-splash-fast.command` | Restarts Splash with Jarvis's chat template and `--idle-release off` (see Latency) |
| `19-web-simulator.command` | Opens the web simulator in Chrome |
| `22-update-from-github.command` | Updates this folder from GitHub (fast-forward only) |
| `install-extension.command` | Opens Chrome's extensions page and the extension folder |

From a terminal: `scripts/start_audio.sh`, `scripts/check.sh [--vision]`, `scripts/start_jarvis.sh
[-v]`, `scripts/sim.sh` (`--text "Close the visor."`, `--turret`, `--block-visor`). The scripts
make their own virtualenvs (Python 3.11+). The first run writes `config.toml` (from
`config.example.toml`) with a random device key. If the TTS service is down, Jarvis speaks with
macOS `say`. Per-turn latencies go to `logs/turns.jsonl` and the admin page.

## What Jarvis can do

Its tools, offered only for the parts that are online: `visor_set`, `turret_aim`, `turret_home`,
`look` (the turret's camera, or the Mac's webcam), `badge_face` (the mood), `badge_face_style`,
`badge_show`, `badge_ask`, `badge_app`, `status_get`, `time_now`. There is no laser tool. The
node that carries out a command checks it again (interlocks, limits).

## The badges

- **Left ear** (`firmware/ear-voice/`): joins the home Wi-Fi, finds Jarvis by UDP broadcast (port
  8766), pairs once (approve the six-digit code on the admin page), then hold the screen to talk.
  It commands the visor over ESP-NOW and broadcasts the visor state and the head pose for the
  turret. Today the visor's servos hang on an ESP32-C3 receiver, which must know the badge's MAC
  (`7-badge-inspect` says whether it does; otherwise `firmware/visor-receiver`); the helmet
  controller (`firmware/helmet-controller`, ESP32-C5: visor with read-back, battery, the turret's
  power) takes over from it with the same protocol. `firmware/ear-voice/README.md`.
- **Right ear** (`firmware/ear-motion/`): head tracking (IMU fusion, nod / shake) over BLE for the
  motion games, and the side lighting. `firmware/ear-motion/README.md`.
- **Screen**: the left badge runs one sandboxed Lua 5.4 program on its own home screen
  (`badge_scripts/lib/home.lua`), where Jarvis's `badge_show` puts a card, a countdown, a counter,
  a list or a progress bar, and `badge_ask` asks a question with options to tap. A program is a
  file, `badge_scripts/<helmet>/<node>.lua`, or an app, a folder in `badge_apps/` with modules,
  pictures, sounds and videos (`badge_app run`); both are written by people, signed per connection when
  Jarvis sends them, and kept on the badge. `badge_scripts/README.md`, `badge_apps/README.md`.
- **Face styles**: "make my face Matrix style, green code rain": the LLM describes the look as a
  short JSON spec, the badge's `facekit` library draws it in every mood and while Jarvis listens,
  thinks and speaks, and Jarvis keeps it by name in `face_styles/` ("switch to the matrix face",
  "normal face"). `server/jarvis/faces.py`, `badge_scripts/lib/facekit.lua`.

## Latency

| Turn | First audio | How |
| --- | --- | --- |
| "Close the visor." / "把面罩合上" | 0.10 s | matched locally, no LLM; the acknowledgement is spoken while the visor moves |
| "What is the battery level?" | 0.35 s | a live status note (battery, visor, time) goes with each question: no tool round |
| Spoken "take a look and tell me what you see" | 0.63 s after speech ends | partial transcripts start the camera early; the frame is prefilled while the wearer talks |

- **The finished thought**: Inkling writes a thinking message before every answer, whatever the
  settings. `server/jarvis/templates/inkling2_jarvis.jinja` (Inkling's template plus
  `jarvis_thought`) lets Jarvis hand it a finished one (`[llm] thought` / `thought_zh`), so the
  first token is the answer: first output 557 → 168 ms. `15-splash-fast.command` starts Splash
  with that template, and with `--idle-release off` (else the first question after 10 idle
  minutes waits about a second more).
- **Prewarm**: after each turn, when a helmet connects and when the wearer starts talking, Jarvis
  prefills the next prompt (system prompt, history, status note, an early camera frame), so a
  question adds only its own words. Splash reuses its cache only for a strict prefix, so the
  conversation is append-only and cut by half at once. `priority = "foreground"` puts Jarvis's
  turns ahead of other apps' requests.
- What does not help (measured): the Neural Engine (Inkling is a mixture of experts), `temperature 0`,
  more parallel GPU work. Details: project doc `splash_inkling_speedup.md`.

## Vision

The turret's camera when the helmet has one (cap `camera`), otherwise the Mac's webcam. When the
words suggest eyes are needed (`wants_eyes` in `turn.py`), the camera starts as soon as the
transcript is ready and the frame goes into the first LLM request; otherwise the model can call
`look`. Inkling reads images itself (Splash 1.7.3+). The camera opens only for a look; no picture
is stored unless `[vision] save_last = true`, and none leaves the Mac. macOS asks once whether
Terminal may use the camera. `scripts/check.sh --vision` checks the model and the camera.

## Motion games

`extension/` is a Chrome / Edge extension that turns the right badge's head tracking into the
phone motion events web games read. Install with `install-extension.command` (Developer mode,
then drag the folder in; `extension/README.md`). First target: Cyber Orb,
https://orb.enclavegames.com/.

## Security

- The server listens on the LAN and refuses to start there with the default device key.
- The admin page and `/api` answer localhost only (they show conversations and can speak for the
  helmet), refuse unexpected `Host` headers and non-JSON POSTs. `server.admin_from_lan = true` opens them.
- Every badge has its own key (`devices.json`, mode 0600), revocable on the admin page. No key
  crosses the network: both sides prove it with HMAC-SHA256 over fresh nonces
  (`server/jarvis/auth.py`). A badge tries every discovery answer until one proves the key, and
  never pairs again by itself (holding its link dot for 3 s does).
- Badge programs are Lua source, signed per connection, sandboxed (no files, network, keys or
  audio), with memory and instruction limits.
- Not covered yet: the connection after the handshake is not encrypted; the first pairing trusts
  the first Jarvis that answers; the badge keeps its key in NVS without flash encryption.
- Keys and passwords never go in the repository: they live in `config.toml` (git-ignored, like
  `devices.json`, `face_styles/`, `logs/`).

## Models and voice

In `config.toml`: `[llm] model` (Splash downloads a new one when `15-splash-fast.command`
restarts it), `[asr] model` (e.g. `mlx-community/Qwen3-ASR-1.7B-8bit`: more accurate, slower),
`[tts] model`, `voice` (English: Ryan, Aiden; Mandarin: Vivian, Serena, Uncle_Fu, Dylan, Eric)
and `instruct` (the speaking style, 1.7B models only). Jarvis answers in the wearer's language.

## Web simulator

`19-web-simulator.command` opens http://127.0.0.1:8765/sim/: both ear badges running their
firmware (WebAssembly), the helmet controller, the crown turret with its camera, the 3D helmet from
the CAD and the room the camera sees, talking to this Jarvis. `sim/web/README.md`.

## Tests (no models needed)

```bash
bash tests/run_all.sh                  # every suite
.venv/bin/python tests/test_e2e.py     # fake LLM / ASR / TTS + the real server + the simulator
```

`test_badge_client.py` runs the badge's C client against the server, `test_sim_web.py` and
`test_sim_virtual.py` the web simulator in headless Chrome (live, and on a virtual clock),
`test_extension.py` the extension in Chrome; the firmware has host tests (`run_all.sh` lists them).

## Layout

```
server/jarvis/   gateway (WebSocket + admin page), turns, tools, ASR / LLM / TTS backends, self-check
server/jarvis/sim_web/  the web simulator page and its WebAssembly modules
firmware/        ear-voice (left badge), ear-motion (right badge), turret/core (the turret node),
                 common/ (shared by the badges: platform, LVGL, face, data store, Lua sandbox,
                 media, motion fusion, side lighting, turret controller), visor-receiver,
                 helmet-controller (ESP32-C5)
badge_scripts/   Lua the badges run (<helmet>/<node>.lua) and the libraries every badge keeps (lib/)
badge_apps/      apps for the badges (demo/)
extension/       the Helmet Motion browser extension
sim/             helmet_sim.py (the terminal simulator) and the web simulator's sources (sim/web)
protocol/        the protocol
scripts/         start scripts (the *.command files are their double-click versions)
tests/           fake services and the test suites
cad/             the helmet's CAD
```

## Not done yet

- Opus encoding; server-side endpointing (today: hold to talk); echo cancellation.
- Persistent memory (the history is lost on restart).
- Encrypting the badge connection.
