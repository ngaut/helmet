# Helmet ↔ Jarvis server protocol (v1, M0)

WebSocket: `ws://<Mac address>:8765/helmet`. Defined in `server/jarvis/protocol.py`; the firmware C header will follow this document.

## Frames

- **Text frames**: JSON objects with at least `{"v": 1, "type": "..."}`. Anything that is not an object is ignored.
- **Binary frames**: the first byte is the kind, the rest is audio.
  - `0x01` up: microphone.
  - `0x02` down: Jarvis's voice.
- **Audio**: M0 uses `pcm16`: 16 kHz, mono, 16-bit little-endian, 20 ms per frame (640 bytes). `opus` comes later.

## Finding Jarvis and pairing (badges on the LAN)

- **Discovery**: the badge broadcasts `{"v":1,"type":"discover","node":"left-badge"}` to UDP port
  8766 (`server.discovery_port`). Jarvis answers the sender with
  `{"v":1,"type":"here","port":8765,"name":"Jarvis"}`. The badge collects every answer (up to 4)
  and tries them in turn: only one that passes the handshake below is used, so a device that
  merely answers discovery gets nothing.
- **Pairing**: a badge without a key sends, as its first WebSocket message,
  `{"v":1,"type":"pair","node":"left-badge","code":"482913"}` and shows the same six digits.
  The server answers `{"type":"pairing","state":"waiting"}` and lists the request on the admin page
  (local only). When the owner approves the code the badge shows, the server makes a key for this
  badge alone, keeps it in `devices.json` (private, mode 0600) and sends
  `{"type":"paired","device":"<12 hex>","key":"<64 hex>"}`, then closes. The badge stores both and
  connects with `hello`. Declined or expired requests (180 s) get an `error`. At most 4 requests
  wait at a time. First pairing trusts the Jarvis that answered discovery first.
- **Revoking**: the admin page lists paired badges; Revoke deletes the key and closes the badge's
  connection. The badge then reports "Jarvis does not know this badge" and keeps retrying slowly; it
  does not pair again by itself (a device on the network could otherwise make it pair with another
  "Jarvis"). Holding the badge's link dot for 3 s forgets the pairing and pairs again.

## Connecting

1. Within 10 s of connecting, the helmet sends `hello`. It names its key by id and never sends it:

   ```json
   {"v":1,"type":"hello","node":"left-badge","fw":"0.1","caps":["face","battery"],"device":"3f9a0c1d2e4b","cnonce":"<32 hex>","codec":"pcm16"}
   ```

   - `device` is the id from pairing, or `shared` for clients using `server.device_key` from
     `config.toml` (the terminal simulator). `cnonce` is 16 fresh random bytes, in hex.
   - `caps` lists what this helmet has right now. Jarvis only sees the matching tools (turret tools need `turret`).
   - After a reconnect with the same `node`, Jarvis still remembers the conversation.
   - The nodes of one helmet (the left badge, the turret) are one helmet to Jarvis: their caps
     add up and each command goes to the node that has the part. Which helmet a node belongs to
     comes from its device key: paired badges and the shared key are the wearer's helmet `main`,
     the web simulator's key is the helmet `sim` (a shared-key client may name another helmet with
     `"helmet": "<a-z0-9->"` in its hello). A node name is unique within its helmet: a newer
     connection replaces the older one, which gets `error {message: "replaced: …"}` and is closed.
     The badge then waits a minute before connecting again, so two devices claiming one node do
     not take turns kicking each other out.
   - An old `hello` carrying `key` is refused.
   - A badge that runs Lua scripts adds `"script": "<sha256 hex of the script it keeps, or \"\">"`
     (see Badge scripts). Without the field Jarvis sends it no scripts. `"script_note": "<text>"`
     says why it runs none (it removed its script after a crash): Jarvis then does not send one
     by itself. `"files": {"<name>": "<sha256 hex>", ...}` names the files it keeps (the scripts'
     libraries, below); without the field Jarvis sends it no files. `"apps": {"<name>": "<sha256
     hex of the manifest>", ...}` names the apps it keeps (below); without it, no apps.
2. The server proves it knows the key: `challenge {snonce, proof}` with a fresh `snonce` (32 hex) and
   `proof = HMAC-SHA256(key, "jarvis-server:" + cnonce + ":" + snonce)` as lowercase hex. An unknown
   device gets `error {message: "unknown device"}` instead. The client checks `proof` (constant
   time) and sends nothing more to a server that fails it.
3. The client proves it: `auth {mac}`, `mac = HMAC-SHA256(key, "jarvis-client:" + snonce + ":" + cnonce)`.
   A wrong `mac` gets `error {message: "bad key"}`; either error closes the connection.
4. The server answers `welcome`: `{"session": 3, "tools": ["visor_set", …]}`.
5. The helmet may send `state` at any time. Its fields are merged into the session state, e.g. `{"battery": 87, "visor": "closed"}`; the `status_get` tool reads it. A `caps` list in `state` replaces the capabilities.

The handshake keeps the key off the network and stops impersonation in both directions. It does
not encrypt the connection: audio and text after `welcome` are plain WebSocket, readable by a device
that can intercept the LAN traffic.

## A turn

| Direction | Message | Meaning |
| --- | --- | --- |
| helmet → | `turn {action:"start"}` | The wearer starts talking. Interrupts any reply in progress (the server sends `audio_flush`) |
| helmet → | binary `0x01` + pcm | The speech, up to 30 s |
| helmet → | `turn {action:"end"}` | Done talking (under 0.25 s counts as an accidental press) |
| helmet → | `turn {action:"cancel"}` | Never mind / interrupt |
| helmet → | `text {text}` | Typed text (debugging; skips speech recognition) |
| ← server | `status {phase}` | `listening` / `thinking` / `speaking` / `idle`. The badge changes its face accordingly; `idle` comes only after the audio has played |
| ← server | `transcript {text}` | What was heard |
| ← server | `reply {text}` | One sentence Jarvis is about to say |
| ← server | binary `0x02` + pcm | Audio, paced to playback, at most 0.6 s ahead |
| ← server | `audio_end` | All audio for this turn has been sent |
| ← server | `audio_flush` | Drop audio that has not been played yet |
| ← server | `metrics {…}` | Per-stage latency of this turn (ms) |
| ← server | `error {message}` | Something failed (Jarvis also speaks a short apology) |

## Tool calls

The server sends `cmd`; the helmet executes it and answers `ack`. With no ack within 6 s the call counts as failed.

```json
{"v":1,"type":"cmd","id":7,"name":"visor_set","args":{"open":false}}
{"v":1,"type":"ack","id":7,"ok":true,"result":{"visor":"closing"}}
{"v":1,"type":"ack","id":7,"ok":false,"error":"visor blocked: motor current limit, stopped"}
```

| Tool | Needs cap | Arguments |
| --- | --- | --- |
| `visor_set` | `visor` | `open`: true = open fully, false = close (the visor has no positions in between) |
| `badge_face` | `face` | `mood`: neutral, happy, sad, angry, surprised, sleepy, thinking, love |
| `turret_aim` | `turret` | `yaw` −170–170 (+ right), `pitch` −35–60 (+ up); laser stays off |
| `turret_home` | `turret` | — |
| `camera_snap` | `camera` | — (not an LLM tool: Jarvis sends it to take one picture, see below) |
| `status_get` | — | Handled by the server: reads `state` |
| `time_now` | — | Handled by the server |

- Commands carry a target value (`visor_set(open)`), never a toggle, so a retry is harmless.
- The `visor` state is `"closed"`, `"open"`, `"closing"` or `"opening"`. The left badge acks
  `visor_set` once the visor receiver has confirmed the new target (the servos are then still
  moving: about 0.83 s to open, 1.4 s to close), and offers the `visor` cap only while the
  receiver answers. The receiver has one servo speed; the badge sets it before each move when it
  differs (`CONFIG_JV_VISOR_OPEN_SPEED` 12 / `CONFIG_JV_VISOR_CLOSE_SPEED` 7, in µs of pulse per
  10 ms: 90° takes 10000 / speed ms; a stock receiver goes no slower than 10).
- The node that carries out a command (the left badge for the visor, the turret for its servos) must check it
  again (interlocks, limits, current) and may refuse it.
- There is no laser tool.
- Turret commands are acked when the sensor head has arrived (about 0.5 s for 90°), so a picture
  taken right after shows the new direction. While the visor moves the turret holds still and the
  command waits. The helmet reports `state {"turret": {"yaw", "pitch", "moving", "mode", "laser": false}}`
  (`mode`: idle, moving, tracking, target lost); a turret that breaks away (magnetic mount) drops
  the `turret` and `camera` caps and fails the command in flight.

## Badge scripts

A badge that names `script` in its hello runs one Lua script (sandboxed Lua 5.4; the API is in
`firmware/common/badge_script/include/badge_script.h`, the files in `badge_scripts/`). Jarvis
sends it after `welcome` when the hello's hash is not the hash of its file for that badge, and
again whenever the file changes through `POST /api/script`:

```json
{"v":1,"type":"script","name":"left-badge","code":"on('start', function() face('happy') end)","sig":"<64 hex>"}
```

- `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":" + name + ":" + sha256hex(code))`,
  with this connection's handshake nonces: only the server that proved the key can send a
  script, and a captured one does not verify on a later connection. `name` is 1-31 characters.
- `code` is Lua source (never bytecode), at most 32 KB; `""` removes the script.
- The badge answers `script_status {name, ok, error?, hash}`. `hash` is what it runs and keeps
  now: after a refusal (a syntax error, an error at the top level) it runs the script it had. It
  keeps the script across restarts and runs it at once.
- The whole `script` message must fit the badge's 64 KB frame limit; Jarvis checks before sending.
- `script_msg {data}` (Jarvis → badge): any JSON value for the script's `on("message")`.
- `script_event {name, data}` (badge → Jarvis): the script's `send(name, data)` (at most 16 KB of
  JSON). `name` `script_error` carries a run-time error as text; the badge carries on.
- `script_call {id, op, args}` (badge → Jarvis): what a script asks of Jarvis (`say`, `ask`,
  `clock`, `remember`, `recall`, `status`), answered `script_reply {id, ok, result | error}`.

### Files: the scripts' libraries

A badge whose hello has `files` keeps named files Jarvis sends: the Lua libraries a script loads
with `use("<name>")` (`badge_scripts/lib/<name>.lua`). After `welcome` Jarvis sends each file whose
hash differs from the hello's, and an empty one for each the badge keeps but Jarvis no longer has:

```json
{"v":1,"type":"file","name":"ui","data":"-- ui: ...","sig":"<64 hex>"}
```

- `name`: a-z, 0-9 and `_`, starting with a letter, at most 24. `data` is text; bytes that are not
  UTF-8 go as `b64` (base64) instead. Empty removes the file. At most 32 KB, 16 files.
- `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":file:" + name + ":" + sha256hex(bytes))`:
  like a script's, over `"file:" + name` (a node name has no `:`, so neither can stand for the other).
- The badge answers `file_status {name, ok, error?, hash}` (`hash` `""`: removed). It keeps the
  files in flash (appdata) and in PSRAM; without appdata it holds them until it restarts.
- Jarvis sends the files before the script that uses them, and sends the script again when a
  library changed (a running script keeps the library it loaded).
- With `[scripts] home = true` (the default) and a `home` library, the script Jarvis sends is the
  program with `use "home"; ` in front of its first line (line numbers stay): the badge's home
  screen, which shows what Jarvis's `badge_show` tool sends as `script_msg {widget: {...}}`.

### Apps: programs with many files

A badge whose hello has `apps` keeps apps: folders on the Mac (`badge_apps/<name>/`: `main.lua`,
Lua modules, pictures, data; `server/jarvis/apps.py`) that a script runs with `app "<name>"`.
Jarvis installs an app before the script that runs it, updates one whose folder changed when the
badge connects, and removes one whose folder is gone. An install:

1. Jarvis → badge: the manifest, signed:

   ```json
   {"v":1,"type":"app","name":"demo","manifest":"{\"files\":{\"main.lua\":{\"sha256\":\"…\",\"size\":1562},…},\"memory_kb\":512,\"name\":\"demo\",\"version\":\"1\"}","sig":"<64 hex>"}
   ```

   - `manifest` is JSON text: `{name, version, memory_kb, files: {path: {size, sha256}}}`. `name` as
     for files (a-z, 0-9, `_`, at most 24); `memory_kb` the Lua memory the app may use (0 = the
     default 256 KB, at most 2048); paths are letters, digits, `_ - .` and `/` (no hidden parts, at
     most 63); at most 256 files, 12 MB a file, 14 MB in all, 48 KB of manifest; `main.lua` is one.
     Sizes are whole bytes; an empty file has the SHA-256 of no bytes and is never asked for (the
     badge makes it). A badge keeps 32 apps at most and refuses a new one beyond that. `manifest`
     `""` removes the app.
   - `sig = HMAC-SHA256(key, "jarvis-script:" + snonce + ":" + cnonce + ":app:" + name + ":" + sha256hex(manifest))`.
2. Badge → Jarvis: `app_need {name, files: [{sha, size, have}]}`, the files it does not keep. It
   keeps files by SHA-256 (shared between apps, kept across versions), so an update needs only the
   files that changed; `have` is how much of a file an earlier, interrupted install left.
3. Jarvis → badge: `app_data {name, sha, offset, b64}`, a piece of a file (at most 32 KB before
   base64) from `have` on; the badge answers each with `app_ack {name, sha, have}` (its bytes of
   that file now; a piece out of step is not written, and `have` says where to go on). The pieces
   are not signed: each file is checked against its SHA-256 in the signed manifest once complete.
4. Badge → Jarvis: `app_status {name, ok, error?, hash}`, at once when nothing is needed, else after
   the last piece. `hash` is the manifest's SHA-256 (`""`: removed). The manifest is written last,
   so until then the version before, if any, is the one that runs; files no manifest names are
   then deleted. Refusals (bad signature, no room, a damaged file) come as `ok: false`.

## Helmet camera

A helmet with its own camera (the crown turret's) lists `camera` in its caps. Jarvis then looks
through it instead of the computer's webcam (only when a vision model is configured): for the
`look` tool and for the early picture taken while the wearer is still talking, it sends
`cmd camera_snap {}` and the helmet answers

```json
{"v":1,"type":"ack","id":9,"ok":true,"result":{"jpg":"<base64 JPEG>","w":640,"h":480}}
```

within 4 s (at most 2 MB). The camera's status light is on while a picture is taken.

# Visor receiver radio (left badge ↔ ESP32-C3, ESP-NOW)

The visor servos are driven by an ESP32-C3 Super Mini (firmware: JonahXplorer/esp32c3supermini,
`esp32c3/`). The left badge talks to it directly with ESP-NOW on the home Wi-Fi channel
(`firmware/ear-voice/main/jarvis/jv_visor.c`); the receiver searches the channels and stays on the
one its controllers use. It accepts only controllers whose Wi-Fi STA MAC is in its build-time list
(at most three). The protocol has no encryption or authentication beyond that list.

20 bytes, little-endian: `protocol` u32 = `0x33565253`, `session` u32 (random per controller start),
`sequence` u32, then u8 `type`, `position`, `speed`, `moving`, `angle_deg`, `angle_limit_deg`,
`channel`, `light`.

| `type` | Meaning |
| --- | --- |
| 1 QUERY | ask for the state |
| 2 SET_POSITION | `position` 0 = closed (A), 1 = open (B) |
| 3 SET_SPEED | speed 10–50 µs per 10 ms (5–50 with `firmware/visor-receiver`'s patch and on the helmet controller); the badge sends it before a move when the direction's speed differs |
| 4 SET_ANGLE / 6 SET_LIGHT | B angle, light 1 off / 2 on (the badge does not send these) |
| 5 STATE | the reply: target `position`, `moving`, `speed`, B angle and its limit, `light` |

- A command runs once: when its session is new or its sequence is higher than the last one run.
  Every command (and query) is answered with STATE carrying the same session and sequence.
- `channel` must equal the receiver's current channel, or it drops the packet.
- The badge resends a command every 180 ms until the matching STATE (at most 5.5 s, the receiver
  may be scanning), and queries every 0.5 s otherwise, which keeps the receiver on its channel.
- The helmet controller (`firmware/helmet-controller`, ESP32-C5) answers the same packets in the
  receiver's place. It obeys the left badge's MAC only, reads the servos back (`moving` is the
  real motion; a blocked close reopens, a blocked open stops) and starts no move under 3.4 V.

# Helmet radio: the left badge's broadcasts (ESP-NOW)

On the badge's Wi-Fi channel, to the broadcast address, little-endian. No encryption or
authentication: a listener must not let them do more than hold still or steady its aim.

| Packet | Bytes | When | For |
| --- | --- | --- | --- |
| Visor status `HVS1` (`jv_visor_status.h`) | 14: magic, boot u32, sequence u32, flags u8 (1 online, 2 open, 4 moving), hold u8 (10 ms units) | on a change, every 100 ms while moving, every second otherwise | the turret holds its servos while the visor may be moving (the two together would pass the battery's 3 A) |
| Head pose `HHP1` (`jv_head_pose.h`) | 16: magic, sequence u32, yaw, pitch i16 (0.01°), yaw rate, pitch rate i16 (0.1°/s) | every 20 ms | the turret's tracking feed-forward (run forward at most 60 ms; stale after 250 ms) |
| Side lighting (`firmware/common/helmet_light`) | 16: the Sugarat Reactor's lighting frame | every 50 ms while changing, 500 ms otherwise | the right badge's side art |

# Right-ear badge BLE motion service (for the "Helmet Motion" browser extension)

The browser connects to the right-ear badge directly with Web Bluetooth (no server involved).

| | UUID | |
| --- | --- | --- |
| Service | `6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a01` | advertised, so the browser's device picker can filter on it |
| Pose | `6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a02` | notify, 50–100 Hz, 22 bytes |
| Gesture | `6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a03` | notify, 1 byte: `1` nod, `2` shake, `3` recenter (long press) |

Pose packet, little-endian:

| Offset | Type | Field |
| --- | --- | --- |
| 0 | u16 | sequence number |
| 2 | i16 × 4 | orientation quaternion w, x, y, z, Q14 (16384 = 1.0) |
| 10 | i16 × 3 | angular rate x, y, z, 0.1 °/s |
| 16 | i16 × 3 | acceleration x, y, z, mg |

- The badge advertises as `Helmet Motion R` (left-ear build: `Helmet Motion L`) with the service UUID in the advertising data; one central at a time.
- Both characteristics can also be read (last value). The badge asks for a 15–30 ms connection interval; the central decides.
- Recenter (gesture 3) comes from a long press on the badge screen.
- The quaternion is the head orientation in a head frame: **x right, y forward, z up**, already remapped from the badge's mounting (each ear badge has its own axis map).
- Yaw drifts (no magnetometer); the extension treats the first packet after connecting, and every recenter, as "straight ahead".
- The extension converts it to pitch (+ nod down), roll (+ right ear down) and yaw (+ turn right), using the rotation order yaw (z), pitch (x), roll (y).
