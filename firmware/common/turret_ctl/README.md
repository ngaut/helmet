# turret_ctl

Motion controller for the crown turret (helmet CAD `TURRET.md`): yaw STS3032 (continuous, slip
ring), pitch SCS0009 (−35°…+60°). Portable C, no hardware calls: the caller writes the setpoints
to the servos (goal position) and supplies the time, the IMU's head angles, the visor interlock
and the camera's detections. See `include/turret_ctl.h` for the behaviour.

Used today by the web simulator (`sim/web/badges/turret_wasm.c`); the turret node firmware (`firmware/turret/core`)
is to use the same code. The laser is never switched on by this code.

    bash tests/run.sh       # host tests
