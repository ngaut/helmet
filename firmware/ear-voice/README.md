# Ear-badge voice firmware (left ear)

Makes the left-ear Sugarat badge Jarvis's face, microphone and speaker. It joins the home Wi-Fi,
finds the Jarvis server on the Mac by itself, pairs once, and then talks to it with the
WebSocket protocol in `../../protocol/PROTOCOL.md` (16 kHz PCM both ways, no cloud).

![Voice face states](docs/voice_face_states.png)

## Using it

1. **Wi-Fi**: on first start the badge shows the kit's Wi-Fi setup: pick the network on the
   badge and type the password, or join the badge's open hotspot from a phone and use the page.
   It reconnects by itself after that. Tap the small dot at the bottom of the face for Wi-Fi
   settings later.
2. **Pairing** (once): the badge finds Jarvis (UDP broadcast to port 8766) and shows a
   six-digit code. Open the admin page on the Mac (`http://127.0.0.1:8765/`), check the code
   is the same, and click **Approve**. Jarvis makes a key for this badge alone; the badge keeps
   it in NVS and never sends it again: each connection is a challenge-response in which Jarvis
   proves the key first (`protocol/PROTOCOL.md`). A device that answers discovery without the key
   is skipped ("a device here pretends to be Jarvis"). Revoked on the admin page, the badge says
   "Jarvis does not know this badge" and waits; **hold the link dot for 3 s** to pair again.
3. **Talking**: hold anywhere in the middle of the screen, speak, lift the finger. Holding
   also interrupts Jarvis. The 0.3 s before the press is sent too, so the first syllable is
   not lost. There is no waiting for silence: lifting the finger ends the turn at once.

| Eyes | Meaning |
| --- | --- |
| sleepy | looking for Jarvis |
| the code above the eyes | waiting for approval on the Mac |
| wide open | listening |
| looking up and aside | thinking; the caption shows what Jarvis heard |
| pulsing with the voice | Jarvis is speaking |
| sad, red caption | offline; it retries by itself (1 s, doubling to 15 s) |
| a mood from Jarvis | `badge_face` (happy, love, ...); kept until the next turn changes it |

The badge reports itself as `left-badge` with capabilities `face` and `battery`, and sends
the battery percentage every 30 s for Jarvis's status note.

## The visor

The visor's two servos are driven by an ESP32-C3 Super Mini, the *visor receiver*
(JonahXplorer/esp32c3supermini, `esp32c3/`). This badge talks to it directly over ESP-NOW on the
home Wi-Fi's channel, so Jarvis can open and close the visor:

- It asks the receiver for its state every 0.5 s. While the receiver answers, the badge adds
  `visor` to its capabilities and reports `"visor": "closed" / "open" / "closing" / "opening"`;
  when the receiver has been silent for 5 s the visor leaves the capabilities again, so Jarvis
  never offers a visor it cannot move.
- `visor_set {"open": true|false}` is resent every 180 ms until the receiver confirms the target,
  then acked (a few ms on a quiet channel, while the servos still move: about 0.83 s to open,
  1.4 s to close). With no confirmation within 5.5 s (the receiver may be searching channels)
  the ack says why it failed.
- Speed: the receiver has a single servo speed (`SET_SPEED`, µs of pulse per 10 ms; 90° takes
  10000 / speed ms), which it saves. The stock receiver takes 10-50 (at most 1 s); built with
  `../visor-receiver/build.sh` it takes 5-50. A receiver that refuses a speed below 10 gets 10. Closing should be gentler than opening, so before each move
  the badge first sets that direction's speed if the receiver reports a different one (one extra
  packet, about 10 ms), then sends the position. The receiver writes the new speed to its flash
  0.75 s later: two small writes per open-close cycle.
- The receiver only accepts controllers whose Wi-Fi STA MAC is in its build-time list (three
  slots). The badge logs its MAC at start, and `7-badge-inspect` prints it and says whether it is
  in the list. If it is not, rebuild the receiver with `../visor-receiver/build.sh <MAC>`.
- Settings (`idf.py menuconfig`, "Helmet ear voice"): `JV_VISOR` on/off, the receiver's MAC,
  `JV_VISOR_OPEN_SPEED` (12, about 0.83 s) and `JV_VISOR_CLOSE_SPEED` (7, about 1.4 s; a stock
  receiver goes no slower than 10, 1 s).
- While it drives the visor, Wi-Fi power save stays off (also when Jarvis is offline), since the
  receiver's replies arrive unannounced. This costs battery.
- For the crown turret it broadcasts, on the same channel, the visor status (`jv_visor_status.h`,
  so the turret's servos hold still while the visor moves) and the head pose from its IMU every
  20 ms (`jv_head_pose.h`: the turret has no IMU of its own).

## Side lighting

The Sugarat Reactor's side lighting (three styles of reactor art) runs on both ear badges
(`../common/helmet_light`):

- This badge leads it: from the visor state it sends the reactor's 16-byte lighting frames as an ESP-NOW broadcast (every 50 ms while something changes,
  500 ms otherwise), with the reactor's own brightness rule. The right badge follows them.
- The screen shows the lighting instead of the face while the visor is closed and Jarvis is idle:
  it glows as the visor closes and fades out as it opens. Holding to talk, or Jarvis listening,
  thinking or speaking, brings the face back at once.
- This badge never yields the lighting to another sender.
- A Lua script (below) can hold the lighting with `light(style, glow)`: this badge then leads
  with the script's style and glow instead of the visor's (both ears, the reactor's fades) until
  `light(nil)`.

## Lua scripts

Jarvis can send this badge one Lua 5.4 script (`../../badge_scripts/`, `PROTOCOL.md` "Badge
scripts"), signed with the badge's own key over the connection's nonces. The badge keeps it as
`/appdata/helmet_ear_voice/script.lua` and runs it at every start, so new face and lighting
behaviour needs no reflashing. Storage (`../common/app_data_store/app_data_store.c`, `main/jarvis/jv_port_esp.c`):

- appdata is mounted when the script store is first used (`app_data_store_open`, after LVGL, so
  the mount's few internal-RAM objects do not split the display's DMA block; FATFS's own buffers
  are in PSRAM, `CONFIG_FATFS_ALLOC_PREFER_EXTRAM`). Its log line gives the internal RAM it cost.
  No boot counter is written (the platform demo's `app_data_store_init` did one flash write per
  boot).
- A file is written to `<name>.new` with a header (magic, length, CRC-32), fsync'd, then renamed
  over the old one; a restart in between leaves the complete `.new`, which is read. A damaged
  file (CRC) is ignored. POSIX I/O, so no 4 KB stdio buffer in internal RAM.
- Every flash write (the script, the device key) is inside the touch layer's flash window
  (`sdgoods_input.h`): without it, touch I2C during an erase has reset the badge.
- An unchanged script is not written again. Without an appdata partition the script goes to NVS
  (8 KB at most); one kept in NVS by an earlier firmware moves to the file.
- Large blocks of cJSON (a 32 KB script arrives as one JSON string) and of queued script events
  go to PSRAM; internal RAM (~156 KB) is the display's and Wi-Fi's.

`tests/host/run_app_data_store.sh` runs the file store on a PC (replace, a restart between unlink
and rename, a flipped byte, a truncated file, removal). `main/script.c` connects it:
phases, link, texts and the visor state go in as events (the current ones again after a load);
`face()` overrides the idle mood, `light()` the side lighting, `send()` goes to Jarvis as a
`script_event`.

- The script runs on its own task with a 96 KB stack in PSRAM: a nested C call in Lua (a `pcall`,
  a `gsub` callback, a metamethod) takes up to ~1.3 KB of C stack on the S3 (measured with
  `-fstack-usage`), and 40 are allowed. That task never touches flash; the network task loads and
  saves the kept script.
- The sandbox (`../common/badge_script`) has no files, network or keys, keeps the source-only
  loader, and limits memory (256 KB, in PSRAM), VM instructions (200 000 per call, pattern
  matching included) and nested C calls (40). Errors are reported to Jarvis; the badge carries on.
- A refused new script leaves the kept one running. A kept script that fails at start is removed;
  so is one that was running when the badge crashed (panic or watchdog, an RTC mark), and hello
  tells Jarvis why (`script_note`), so it does not send it again by itself.

Lua and the sandbox add about 105 KB to the firmware.

## On the Mac

- Jarvis must listen on the LAN (`host = "0.0.0.0"` in `config.toml`, the default) with a
  non-default `device_key` (the server refuses to start otherwise).
- The first time, macOS asks whether Python may accept incoming network connections: allow it,
  or the badge cannot find or reach Jarvis.
- The Mac and the badge must be on the same network (no guest isolation).

## Inside

| Part | File |
| --- | --- |
| WebSocket client (RFC 6455, plain ws, SHA-1 handshake check, ping/pong) | `main/jarvis/jv_ws.c` |
| SHA-256 and HMAC-SHA256 for the Jarvis handshake (checked against Python's) | `main/jarvis/jv_crypto.c` |
| Protocol client: discovery, pairing, hello, hold-to-talk with pre-roll, commands, reconnects | `main/jarvis/jv_client.c` |
| Platform port (FreeRTOS, NVS, PSRAM) | `main/jarvis/jv_port_esp.c` |
| Audio glue: `sugarat_audio` streaming, peak limiter (9000) and [1 2 1] low-pass for this amplifier, Wi-Fi power save off while online | `main/voice.c` |
| Visor receiver protocol (20-byte packets, retries, confirmation; byte layout checked against the receiver's own struct) | `main/jarvis/jv_visor.c` |
| Visor commands, state and caps for Jarvis | `main/jarvis/jv_visor_link.c` |
| ESP-NOW: visor receiver and side lighting | `main/visor.c` |
| Screen: Wi-Fi setup, face, captions, hold-to-talk pad | `main/apps/ui_helloapp.c`, `../common/badge_face/ui_face.c` |
| Lua script: events in, face and lighting out, kept in flash | `main/script.c`, `../common/badge_script`, `../common/lua` |

`jv_ws.c` and `jv_client.c` use only BSD sockets and cJSON, so the same code runs on a PC.
`tests/host/build.sh` builds it with AddressSanitizer, and `../../tests/test_badge_client.py`
runs it against the real Jarvis server (with fake speech and LLM services): discovery, pairing
through the admin API, the challenge-response handshake, a hold-to-talk turn with pre-roll,
Jarvis's voice coming back, phases, `badge_face`, battery state, restart with a stored key,
revocation (no automatic re-pairing), pairing again on request, and a rogue "Jarvis" answering
discovery (it gets no key and no audio; the badge goes on to the real one), and the visor through
a simulated receiver (`tests/host/fake_receiver.c`, the receiver's rules): the visor cap appears
once it answers, `visor_set` is confirmed, the state follows the movement, a silent receiver
means no visor tool, a receiver lost mid-command fails with a reason before Jarvis's timeout, and
after a reconnect an answer meant for the old connection is dropped (Jarvis numbers commands per
connection, so it would otherwise answer the new connection's command with the same number). That test found a real bug: writing to a socket the server had closed raised SIGPIPE.

The web simulator (`sim/web`) runs this firmware's screen on a PC with the project's own LVGL
(`docs/voice_face_states.png` and `docs/voice_face.gif` came from an earlier PC preview).

## Build

ESP-IDF 5.5.4, target esp32s3, from the Sugarat kit 0.3.7 base template with `sugarat-audio`,
`wifi-provisioning`, `sugarat-wifi-ui` and `sugarat-battery`. The partition table is the kit's
unchanged single-app table (the same as the ear-motion firmware).

```sh
idf.py build
```

The platform, LVGL, the face and the data store are shared with ear-motion (`../common/`).
Changes outside `main/`: `../common/sdgoods_board/src/sdgoods_audio.c` switches the amplifier
only for the BSP's own music, as the `sugarat_audio` README recommends, so changing the volume
does not pop Jarvis's voice. `sdkconfig.defaults` moves Wi-Fi/LWIP buffers and task stacks to
PSRAM and drops their IRAM optimizations (as the kit's `deotaland-agent-link` README advises),
caps Wi-Fi transmit power at 15 dBm, and adds the 32 px font for the pairing code.

## Verification status

| Stage | Status |
| --- | --- |
| Build (ESP-IDF 5.5.4) | passed, no warnings, image 3.4 MB (1.75 MB of it lighting art), static internal RAM 73 % |
| Client against the real Jarvis server on a PC (24 checks, AddressSanitizer, incl. the visor) | passed |
| Side lighting logic on a PC (`../common/helmet_light/tests/run.sh`, 20 checks) | passed |
| Visor receiver over ESP-NOW on the real hardware; the receiver accepting this badge's MAC | not done yet |
| Screen rendered on a PC (LVGL heap peak 5.5 of 32 KiB) | passed |
| Flash, Wi-Fi setup, discovery and pairing on the badge | not done yet |
| Microphone level and speaker loudness on the real hardware | not verified |
| Internal RAM with Wi-Fi + display + audio running | not verified; the kit reports about 48 KiB free with Wi-Fi, TLS and voice, and this firmware uses no TLS |
| Hold-to-talk feel and end-to-end latency over Wi-Fi | not measured |
