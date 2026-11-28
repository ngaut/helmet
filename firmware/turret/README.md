# Crown turret firmware

The turret is a plug-in with its own computer: the XIAO ESP32S3 Sense in the stage's right arm,
with a 6-axis IMU board next to it (the Sense board has a camera, a microphone and a microSD slot,
no IMU). The helmet only gives it power through the pogo pins of the magnetic mount, so the turret
is there exactly while it is plugged in. No ESP-IDF project yet (it waits for the parts); what
exists is the portable core, which runs in the web simulator.

## Why its own node (decided 2026-11-27)

- **Pictures** have to go over Wi-Fi anyway: the slip ring's serial line (115200 or less) is far
  too slow for them. So the XIAO joins the home Wi-Fi and is a Jarvis node of its own (`turret`),
  with the same client as the left badge and the same device key (same helmet).
- **Servos**: the yaw (STS3032, in the base) and pitch (SCS0009, in the stage) servos share one
  Feetech serial bus, which runs through the slip ring; the XIAO drives it and reads both
  positions back. No helmet mainboard is needed for the turret.
- **Head angles** for the tracking feed-forward come from the turret's own IMU, not from the right
  ear badge (whose IMU goes to the browser over BLE, and would add a radio hop). The IMU is on the
  yawing stage, so the firmware turns its attitude back by the yaw servo's position.
- **Visor interlock**: only the left badge commands the visor receiver, so it broadcasts the visor
  status on ESP-NOW (`ear-voice/main/jarvis/jv_visor_status.h`, 14 bytes, on its Wi-Fi channel,
  which is the turret's too). While it says the visor may be moving (from the command until the
  receiver's servo pulse has arrived, a blocked visor included), the turret's servos hold still:
  with both running the battery side would pass 3 A. Badge gone: the hold runs out (at most the
  travel time + 0.3 s).
- **Laser** (not built): its second enable stays on the helmet side (pogo pin), for a future
  helmet board.

## The core (`core/`)

`turret_node.h` / `turret_node.c`:
- **Jarvis node** `turret`: the left badge's client (`ear-voice/main/jarvis/jv_client.c`:
  discovery, handshake, acks, state, reconnects).
- **Motion**: `common/turret_ctl`.
- **Head**: `ear-motion/main/motion_fusion.c` on the stage IMU, turned back by the yaw servo.
- **Interlock**: `jv_visor_status.c` (listener).
- **Detections** are matched with the head angles and servo positions of the moment the picture
  was taken (the last 640 ms are kept).

What it offers Jarvis:
- **caps**: `turret`; `camera` while the camera works.
- **turret_aim / turret_home**: acked when the sensor head has arrived; the `turret` state is sent
  first, so Jarvis knows the pose when the ack comes.
- **camera_snap**: one JPEG, acked with `{"jpg": base64, "w", "h"}`; the status light turns on.
- **state `turret`**: `{"yaw", "pitch", "moving", "mode", "laser": false}`.

The board glue runs `turret_node_run()` on a network task and `turret_node_tick()` every 10 ms on a
control task with the IMU sample and the servos' read-back positions; it passes in ESP-NOW
broadcasts (`turret_node_espnow()`), the detector's results and a JPEG callback for the camera.
The core needs only `jv_port.h` (clock, sleep, mutex, key storage) and cJSON.

## Where it runs today

The web simulator compiles it to WebAssembly (`sim/web/badges/turret_wasm.c`, `build.sh`). The
glue simulates the stage IMU from the head's true pose and the yaw servo (noise, bias, lever arm),
the servos' lag and read-back steps, and the camera (the 3D view from the lens; the OV5640 the
Sense now ships with). Taking the turret off cuts its power; putting it back boots it afresh.

Open questions for the hardware: the IMU part and its I2C pins next to the Sense board; the
OV5640's real field of view (assumed 55° x 42°).
