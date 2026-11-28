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
- **IMU calibration** (`turret_imu.h`, host tests in `core/tests/run.sh`). The IMU has no
  magnetometer and needs none (the mount's N52 magnets and the servo motors are centimetres away;
  tracking only uses relative angles). The turret calibrates it itself:
  - gyro bias (a cheap part is off 1-3 deg/s): every still second (servos holding, gyro and
    accelerometer steady) gives it; the first of a boot sets it, later ones follow it slowly
    (temperature); a still second far off the bias is taken for a slow turn and ignored. A worn
    head is rarely still for a second, so it is usually learned when the helmet is put down; until
    then the saved bias is used.
  - board tilt: once per board, after a still second while idle, the turret turns once round its
    yaw axis (3 x 120 deg, ~2 s); the gyro's direction is the yaw axis in the board's frame. Only
    with the helmet within 30 deg of upright (lying on its side or upside down, the turret may be
    against the table), at most 3 tries a boot. Neither the bias nor the turn needs the helmet
    level: a still helmet turns at zero, however it lies.
    Samples count only while the gyro's rate matches the yaw encoder's (the head kept still);
    any command stops the turn and it is tried again later. The board's twist about that axis is
    taken as built.
  - both are saved through `cal_load` / `cal_save` (NVS); a saved alignment is not redone.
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

In the simulator the board sits 2.5 deg tilted with a gyro bias of up to 2.2 deg/s that wanders;
the firmware gets the bias within 0.1 deg/s and the tilt within 0.3 deg. The calibration is kept
in the browser (localStorage) like NVS.

Open questions for the hardware: the IMU part, its I2C pins next to the Sense board and how its
board is oriented in the bay (the core assumes its axes are the stage's, give or take the tilt);
the OV5640's real field of view (assumed 55° x 42°).
