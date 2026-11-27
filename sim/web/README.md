# Web simulator

A Chrome page, served by Jarvis at `http://127.0.0.1:8765/sim/` (local only, like the admin page).
Open it with `19-web-simulator.command` after starting `3-jarvis-server.command`.

## What runs where

| Piece | In the page | Source |
| --- | --- | --- |
| Left ear badge screen, touch pad (hold to talk, hold the dot 3 s to forget) | WebAssembly | `firmware/ear-voice/main/apps/ui_helloapp.c`, `ui_face.c`, LVGL 8.3 with the device's settings |
| Left badge's Jarvis client: discovery, pairing, HMAC handshake, turns with 300 ms pre-roll, audio, acks, state and caps, reconnect back-off, forgetting the key; its voice glue (phases, limiter and low-pass for the amplifier, transcript on the screen) | WebAssembly + Asyncify | `firmware/ear-voice/main/voice.c`, `jarvis/jv_client.c`, `jv_crypto.c`, unchanged |
| Visor link: `visor_set` acks, the `visor` cap and state | WebAssembly | `jv_visor_link.c`, `jv_visor.c` |
| Visor receiver (ESP32-C3): channel scan, sessions and sequences, servo travel | WebAssembly | `sim/web/badges/sim_receiver.c` (same rules as the host test's `fake_receiver.c`) |
| Side lighting, leader on the left, follower with channel search on the right | WebAssembly | `firmware/common/helmet_light/` |
| Right ear badge screen | WebAssembly | `firmware/ear-motion/main/apps/ui_helloapp.c`, `ui_face.c` |
| Under the client: the WebSocket, the discovery answer, the clock, the key (in place of NVS) | JavaScript | `sim/web/badges/sim_ws.c`, `sim_net.c`, `sim_jv_port.c`, `badges.js` |
| The helmet mainboard: a second Jarvis node (`turret`, `camera`) with the same jv_client.c | WebAssembly + Asyncify | `firmware/mainboard/core`, `firmware/common/turret_ctl` (`badges/mainboard_wasm.c`) |
| Microphone up / voice down (pcm16, 16 kHz) | Web Audio | `audio.js` |
| Crown turret: aim / home confirmed on arrival, servo speeds and steps, visor interlock, tracking with IMU feed-forward, breakaway, camera light | WebAssembly | `firmware/common/turret_ctl`, inside the mainboard |
| Turret camera: live view, pictures for Jarvis (`camera_snap`), the detector (~6 a second, 120 ms late) | three.js | `view3d.js`, `app.js` |
| The room it looks at: whiteboard, table with a mug and a book, plant, mannequin, two target stickers (one on a moving cart) | three.js | `scene.js` |
| Helmet in 3D: visor turned by the receiver's servo travel, pinions geared, turret, badge screens in the bezels | three.js r128 (vendored) | `view3d.js`, model from the CAD parts |

The page plays only network, radio, microphone, speaker and the helmet mainboard (it hands
Jarvis's turret commands, the head pose and the camera's detections to the turret controller);
everything the badges and the turret decide comes from the firmware code.

Two nodes reach Jarvis, as on the real helmet, both running firmware: `left-badge` (`face`,
`battery`, and `visor` once the receiver answers; typed text goes in here, through the badge's
`voice_text()`) and `mainboard` (`turret` and `camera` while the turret is on). Jarvis treats them
as one helmet and routes each command to the node that has its cap (`server/jarvis/helmet.py`).
The simulator is its own helmet ("sim"), never mixed with the wearer's real one; opened in a
second tab or browser, the newer one takes over and the older page lets go.

How the badge's blocking network task runs in a browser: the firmware's waits (`jv_sleep_ms`,
`jv_ws_connect`, `jv_ws_poll`, `jv_key_load`) are imports that return a promise to the page;
Binaryen's Asyncify pass unwinds the task back to the page at each one and rewinds it into the
same place when the promise settles. jv_client.c is compiled unchanged; only its UDP discovery
calls are pointed at `sim_net.c` (a forced include), which answers like Jarvis's discovery does,
with the page's own host. The browser does the WebSocket framing (jv_ws.c has its own host tests).
The CAD frame is left-handed (wearer's right = +x); the view mirrors it so that the world and the
camera's pictures are right-handed. The simulator is its own device (`web-sim` on the admin page), with a key from `/api/sim-key`
that the badge loads as it would from NVS. Revoked there, the badge says "Jarvis does not know
this badge" and waits; holding the link dot 3 s makes the firmware forget the key and load a new
one (the mainboard fetches its new key by itself).

## Sensors

Realistic by default (Hardware: "Ideal sensors" turns it off):
- **Right badge IMU** (QMI8658 as sugarat_imu delivers it): gyro noise 0.09 °/s and accel noise
  1 mg RMS, and what is left of the gyro bias after it was learned (up to 0.15 °/s, wandering).
  The mainboard gets the head's angles from the badge's own fusion, as on the helmet, so its
  noise and drift reach the turret's feed-forward.
- **Turret servos** follow the controller's setpoint with a 30 ms lag; the camera sees where the
  sensor head really points.
- **Detector**: frame interval ±20 ms, latency 120 ±30 ms, box centre jitter 0.4°, misses 8% of
  pictures (much more when the target moves fast across the picture or is far), and finds
  something that is not the target in 2% of them. The turret controller gates detections:
  one far from where the target should be is held back unless the next agrees.
All of it is seeded, so a run on the virtual clock repeats exactly.

## Rooms and the vision check

Crown turret → Room: "Random" builds a room from a seed (`?scene=<seed>` in the address does the
same): five to seven things on stands around the wearer (mugs, books, bottles, balls, boxes,
cones, plants, lamps, signs with words), in random colours and places, under random light, with
a manifest of what is where. "Standard" brings back the usual room.

`__eval.run([1, 2, 3])` in the page's console is the vision check. For each thing in those rooms
it aims the turret at it by hand, then asks Jarvis through the badge, as the wearer would ("What
is the turret camera looking at right now? Name the object and its colour", or "Read me the sign
…"). It scores each answer against the manifest (the kind of thing, its colour, a sign's words)
and returns the rates and every answer. On the Mac it measures the real models.

## Faults

The Faults panel breaks things the way they break on the helmet, and the firmware has to cope:
each node's Wi-Fi going down, network delay (each way, with jitter), ESP-NOW packet loss between
the badge and the receiver (and the lighting frames), a blocked visor, a broken turret camera,
and Jarvis restarting (every connection drops). Receiver power, battery and the turret's magnetic
mount are under Hardware and Crown turret. Two things it shows about the real hardware:
- The visor receiver drives the servos open loop: it cannot sense a blocked visor and reports the
  move done. Only a sensor on the visor (or the servo current) would tell.
- With heavy radio loss the receiver can miss the badge for a second and go back to scanning the
  channels; it then answers again only when its scan comes round (up to 13 s).

## Clock

The firmware's waits and ticks run on `clock.js`: a worker beats every 10 ms, so they keep their
time in a hidden tab, where the browser stops animation frames and slows timers to once a second.
While the page is hidden the beat also steps the firmware without drawing.

`virtual.js` puts the page on a virtual clock instead, with a scripted Jarvis that speaks the real
protocol: a run no longer depends on the machine's speed and gives the same result every time. The
film (`sim/studio/web`) is shot that way, and `tests/test_sim_virtual.py` checks the firmware's
timing to the millisecond with it.

## Building

```
bash sim/web/badges/build.sh       # left.wasm, right.wasm, mainboard.wasm (pip install ziglang; npm install binaryen)
python3 sim/web/build_model.py <helmet CAD folder> helmet_model.bin   # from parts/*.stl + helmet.py
```

`helmet_model.bin` lives beside `devices.json`; the page can also take one dropped onto it.

## Test

`python3 tests/test_sim_virtual.py`: on the virtual clock against a scripted Jarvis (visor
timing, the turret interlock, two runs identical).

`python3 tests/test_sim_web.py`: headless Chrome against Jarvis with fake model services
(the firmware client's discovery and handshake, receiver discovery, a typed turn whose `visor_set`
is routed to the badge and acked by its firmware, hold to talk through the firmware with the fake
microphone, turret and camera routed to the mainboard, model import, revoke and re-pair by holding
the dot, path and upload checks).
