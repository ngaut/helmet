# Web simulator

A Chrome page, served by Jarvis at `http://127.0.0.1:8765/sim/` (local only, like the admin page).
Open it with `19-web-simulator.command` after starting `3-jarvis-server.command`.

## What runs where

| Piece | In the page | Source |
| --- | --- | --- |
| Left ear badge screen, touch pad (hold to talk, hold the dot 3 s to forget) | WebAssembly | `firmware/ear-voice/main/apps/ui_helloapp.c`, `ui_face.c`, LVGL 8.3 with the device's settings |
| Visor link: `visor_set` acks, the `visor` cap and state | WebAssembly | `jv_visor_link.c`, `jv_visor.c` |
| Visor receiver (ESP32-C3): channel scan, sessions and sequences, servo travel | WebAssembly | `sim/web/badges/sim_receiver.c` (same rules as the host test's `fake_receiver.c`) |
| Side lighting, leader on the left, follower with channel search on the right | WebAssembly | `firmware/common/helmet_light/` |
| Right ear badge screen | WebAssembly | `firmware/ear-motion/main/apps/ui_helloapp.c`, `ui_face.c` |
| Jarvis client: hello, HMAC handshake, turns, audio, commands | JavaScript | `server/jarvis/sim_web/client.js` (protocol/PROTOCOL.md) |
| Microphone up / voice down (pcm16, 16 kHz) | Web Audio | `audio.js` |
| Helmet in 3D: visor turned by the receiver's servo travel, pinions geared, badge screens in the bezels | three.js r128 (vendored) | `view3d.js`, model from the CAD parts |

The page plays only network, radio, microphone and speaker; everything the badges decide comes
from the firmware code. The page is its own device (`web-sim` on the admin page), with a key from
`/api/sim-key`; revoking it there locks the page out until it fetches a new one.

## Building

```
bash sim/web/badges/build.sh                                    # left.wasm, right.wasm (pip install ziglang)
python3 sim/web/build_model.py <helmet CAD folder> helmet_model.bin   # from parts/*.stl + helmet.py
```

`helmet_model.bin` lives beside `devices.json`; the page can also take one dropped onto it.

## Test

`python3 tests/test_sim_web.py`: headless Chrome against Jarvis with fake model services
(handshake, receiver discovery, typed turn with a firmware-acked `visor_set`, hold to talk with
the fake microphone, model import, revoke and recover, CORS and path checks).
