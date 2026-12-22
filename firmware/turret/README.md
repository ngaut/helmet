# Crown turret firmware

The turret is a plug-in with its own computer: the XIAO ESP32S3 Sense in the stage's right arm
(camera, microphone, microSD slot; no IMU, and the turret needs none). The helmet gives it power
and the laser's second enable through three pogo pins of the magnetic mount, so the turret is
there exactly while it is plugged in. No ESP-IDF project yet (it waits for the parts); what
exists is the portable core, which runs in the web simulator.

## Why its own node

- **Pictures** go over Wi-Fi: the XIAO joins the home Wi-Fi and is a Jarvis node of its own
  (`turret`), with the same client as the left badge and the same device key (same helmet).
- **Servos**: the yaw (STS3032, in the base) and pitch (SCS0009, in the stage) servos share one
  Feetech serial bus; the XIAO drives it and reads both positions back. A direct cable runs from
  the stage down to the base, coiled round the hub; the yaw stays within ±170° (the STS3032 in
  position mode, with angle limits), so the cable never winds up. No slip ring, and nothing in
  the helmet drives the turret.
- **Head angles** for the tracking feed-forward come from the left badge's IMU (`head.c`), which it
  broadcasts on ESP-NOW every 20 ms (`ear-voice/main/jarvis/jv_head_pose.h`, 16 bytes, with the
  turn rates); the turret runs the newest pose forward by its rates for up to 60 ms (radio delay,
  a lost packet). The badge's IMU is already calibrated and sits on the head itself.
- **Visor interlock**: only the left badge commands the visor, so it broadcasts the visor
  status on ESP-NOW (`ear-voice/main/jarvis/jv_visor_status.h`, 14 bytes, on its Wi-Fi channel,
  which is the turret's too). While it says the visor may be moving (from the command until the
  servo pulse has arrived, a blocked visor included), the turret's servos hold still: with both
  running the battery side would pass 3 A. Badge gone: the hold runs out (at most the travel
  time + 0.3 s).
- **Power**: the helmet controller switches the 5 V pin (`helmet-controller/README.md`, "The
  turret's power"): it powers the turret once pin 3 has read low for 200 ms, so the turret's board
  must pull pin 3 to ground through 10 kΩ, and it cuts the power within 30 ms of the turret coming
  off.
- **Laser**: two enables, one on the turret, one on the helmet side (pin 3 driven high); both have
  to be on. The helmet drops pin 3 to sensing for 10 ms each second, so the turret's laser gate
  holds through that with an RC of at least 30 ms. Not built yet.

## The core (`core/`)

`turret_node.h` / `turret_node.c`:
- **Jarvis node** `turret`: the left badge's client (`ear-voice/main/jarvis/jv_client.c`:
  discovery, handshake, acks, state, reconnects).
- **Motion**: `common/turret_ctl`.
- **Head**: `jv_head_pose.c` (listener): the left badge's head pose.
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
control task with the servos' read-back positions; it passes in ESP-NOW broadcasts
(`turret_node_espnow()`), the detector's results and a JPEG callback for the camera.
The core needs only `jv_port.h` (clock, sleep, mutex, key storage) and cJSON.

## Where it runs today

The web simulator compiles it to WebAssembly (`sim/web/badges/turret_wasm.c`, `build.sh`). The
glue simulates the servos' lag and read-back steps and the camera (the 3D view from the lens; the
OV5640 the Sense now ships with); the page carries the left badge's head pose and visor status
broadcasts to it. The helmet controller's switch (simulated with its real core) powers it: taking
the turret off cuts its power, and putting it back boots it afresh once the pins have settled.

Open questions for the hardware: the OV5640's real field of view (assumed 55° x 42°); the cable
coil round the hub (a 4-core silicone cable, tried by hand over ±170° before it is closed up).
