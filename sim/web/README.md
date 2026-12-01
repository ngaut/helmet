# Web simulator

A Chrome page, served by Jarvis at `http://127.0.0.1:8765/sim/` (local only, like the admin page).
Open it with `19-web-simulator.command` after starting `3-jarvis-server.command`.

## What runs where

| Piece | In the page | Source |
| --- | --- | --- |
| Left ear badge screen, touch pad (hold to talk, hold the dot 3 s to forget) | WebAssembly | `firmware/ear-voice/main/apps/ui_helloapp.c`, `ui_face.c`, LVGL 8.3 with the device's settings |
| Left badge's Jarvis client: discovery, pairing, HMAC handshake, turns with 300 ms pre-roll, audio, acks, state and caps, reconnect back-off, forgetting the key; its voice glue (phases, limiter and low-pass for the amplifier, transcript on the screen) | WebAssembly + Asyncify | `firmware/ear-voice/main/voice.c`, `jarvis/jv_client.c`, `jv_crypto.c`, unchanged |
| Visor link: `visor_set` acks, the `visor` cap and state, the visor status broadcast for the turret | WebAssembly | `jv_visor_link.c`, `jv_visor.c`, `jv_visor_status.c` |
| Visor receiver (ESP32-C3): channel scan, sessions and sequences, servo travel | WebAssembly | `sim/web/badges/sim_receiver.c` (same rules as the host test's `fake_receiver.c`) |
| Side lighting, leader on the left, follower with channel search on the right | WebAssembly | `firmware/common/helmet_light/` |
| Right ear badge screen | WebAssembly | `firmware/ear-motion/main/apps/ui_helloapp.c`, `ui_face.c` |
| Under the client: the WebSocket, the discovery answer, the clock, the key (in place of NVS) | JavaScript | `sim/web/badges/sim_ws.c`, `sim_net.c`, `sim_jv_port.c`, `badges.js` |
| The crown turret's own computer (XIAO ESP32S3 Sense): a second Jarvis node (`turret`, `camera`) with the same jv_client.c, its stage IMU fused and turned back by the yaw servo, the visor interlock from the badge's broadcast | WebAssembly + Asyncify | `firmware/turret/core`, `firmware/common/turret_ctl`, `common/motion/motion_fusion.c` (`badges/turret_wasm.c`) |
| Microphone up / voice down (pcm16, 16 kHz) | Web Audio | `audio.js` |
| Crown turret: aim / home confirmed on arrival, servo speeds and steps, visor interlock, tracking with IMU feed-forward, breakaway, camera light | WebAssembly | `firmware/common/turret_ctl`, inside the turret node |
| Turret camera: live view, pictures for Jarvis (`camera_snap`), the detector (~6 a second, 120 ms late) | three.js | `view3d.js`, `app.js` |
| The room it looks at: whiteboard, table with a mug and a book, plant, mannequin, two target stickers (one on a moving cart) | three.js | `scene.js` |
| Helmet in 3D: visor turned by the receiver's servo travel, pinions geared, turret, badge screens in the bezels | three.js r128 (vendored) | `view3d.js`, model from the CAD parts |

The page plays only network, radio, microphone, speaker and the hardware around the firmware
(the head's true pose, from which the modules simulate their IMUs; the camera and its detections;
the turret's power, which is the magnetic mount); everything the badges and the turret decide
comes from the firmware code.

Two nodes reach Jarvis, as on the real helmet, both running firmware: `left-badge` (`face`,
`battery`, and `visor` once the receiver answers; typed text goes in here, through the badge's
`voice_text()`) and `turret` (`turret`, and `camera` while the camera works; the node exists
only while the turret is plugged in, and boots afresh when it is put back). Jarvis treats them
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
one (the turret fetches its new key by itself).

## Sensors

Realistic by default (Hardware: "Ideal sensors" turns it off):
- **Right badge IMU** (QMI8658 as sugarat_imu delivers it): gyro noise 0.09 °/s and accel noise
  1 mg RMS, and what is left of the gyro bias after it was learned (up to 0.15 °/s, wandering).
- **Turret IMU** (6-axis, on the stage next to the XIAO): the same noise, a raw gyro bias of up to
  2.2 deg/s that wanders, the board tilted 2.5 deg on the stage, and the yaw's lever arm (15 mm off
  the axis). The turret's firmware calibrates bias and tilt itself (it turns once round after its
  first still second; kept in localStorage like NVS). It turns with the stage, so the turret's firmware fuses it and
  turns the result back by the yaw servo's read-back position to get the head's angles for its
  feed-forward; its noise and drift reach the turret.
- **Turret servos** follow the controller's setpoint with a ~35 ms lag and are read back in their
  own steps (0.088° / 0.29°); the camera sees where the sensor head really points.
- **Turret camera**: the fixed-focus OV5640 the Sense now ships with (assumed 55° x 42°, a usual
  4.1 mm lens; Seeed publishes none), VGA JPEG.
- **A real camera instead** (Crown turret: Camera, Find): any camera Chrome can open, such as an
  iPhone through macOS Continuity Camera. Jarvis's pictures (`camera_snap`) then come from it, cut
  to 640 x 480 from the middle; the inset shows it live. The simulated detector is off then (it
  only knows the 3D room), and the vision check refuses to run (it scores the 3D room). The choice
  is remembered in this browser.
- **Visor interlock**: the turret holds still while the left badge's visor status broadcast
  (ESP-NOW, `jv_visor_status.h`) says the visor may be moving: from the command until the
  receiver's servo pulse has arrived, so also while a blocked visor stalls.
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
Whenever the animation frames fall behind (the page is hidden, or drawing is slow) the beat also
steps the firmware without drawing, so the firmware's timing never depends on the drawing.
The 3D view takes at most about a fifth of the page's main thread: `view3d.js` measures what a
frame costs, draws less often when it is slow, and lowers its resolution (down to a third) while
a frame takes over 30 ms. Where WebGL runs on the CPU (headless Chrome, no usable GPU) it draws
without antialiasing. On the virtual clock every frame is drawn in full.

`virtual.js` puts the page on a virtual clock instead, with a scripted Jarvis that speaks the real
protocol: a run no longer depends on the machine's speed and gives the same result every time. The
film (`sim/studio/web`) is shot that way, and `tests/test_sim_virtual.py` checks the firmware's
timing to the millisecond with it.

`jarvis_link.js` is the Jarvis end of the protocol in the page (handshake, nodes, commands and
acks, voice to the badge, signed scripts), shared by `virtual.js` and the web version's Jarvis
(`sim/cloud/cloud.js`). Load it before either.

## Building

```
bash sim/web/badges/build.sh       # left.wasm, right.wasm, turret.wasm (pip install ziglang; npm install binaryen)
python3 sim/web/build_model.py cad helmet_model.bin   # from cad/parts/*.stl + cad/helmet.py
```

`helmet_model.bin` lives beside `devices.json`; the page can also take one dropped onto it.

## Test

`python3 tests/test_sim_virtual.py`: on the virtual clock against a scripted Jarvis (visor
timing, the turret interlock, two runs identical).

`python3 tests/test_sim_web.py`: headless Chrome against Jarvis with fake model services
(the firmware client's discovery and handshake, receiver discovery, a typed turn whose `visor_set`
is routed to the badge and acked by its firmware, hold to talk through the firmware with the fake
microphone, turret and camera routed to the turret node, model import, revoke and re-pair by holding
the dot, path and upload checks).
