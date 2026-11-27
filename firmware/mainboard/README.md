# Helmet mainboard

The mainboard carries the crown turret and its camera, and is the helmet's second Jarvis node.
No board has been chosen yet (see `claude/system_architecture.md`). What exists is the portable
core of its firmware, which already runs in the web simulator.

## The core (`core/`)

`mainboard.h` / `mainboard.c` contain:
- **Jarvis node**: the left ear badge's client (`ear-voice/main/jarvis/jv_client.c`: discovery,
  handshake, acks, state, reconnects), used as node `mainboard`.
- **Turret**: the motion controller `common/turret_ctl`.

What it offers Jarvis:
- **caps**: `turret` while the turret is attached; `camera` while it is attached and the camera
  works.
- **turret_aim / turret_home**: acked when the sensor head has arrived. The `turret` state is sent
  first, so Jarvis knows the pose when the ack comes.
- **camera_snap**: one JPEG from the turret camera, acked with `{"jpg": base64, "w", "h"}`. The
  turret's status light turns on.
- **state `turret`**: `{"yaw", "pitch", "moving", "mode", "laser": false}`, or `null` when it is
  detached.

The board glue runs:
- `mainboard_run()` on a network task;
- `mainboard_tick()` every 10 ms on a control task, with the head's angles (from the right ear
  badge's IMU) and whether the visor is moving (the turret holds still meanwhile).

It also passes in:
- the camera, as a callback that returns a JPEG;
- the detector's results (`mainboard_detection()`);
- the magnetic mount (`mainboard_attach()`).

Commands are stamped with the control task's clock, so a command and the ticks that finish it
always use the same time base.

## Where it runs today

The web simulator compiles it to WebAssembly (`sim/web/badges/mainboard_wasm.c`, `build.sh`):
- the page plays the camera, a JPEG of the 3D view from the turret's lens;
- it also plays the head's angles, the visor interlock and the detector.

The ESP-IDF project for the board comes once the hardware is chosen. The core needs only
`jv_port.h` (clock, sleep, mutex, key storage), cJSON and a camera callback.
