# turret_ctl

Motion controller for the crown turret (`cad/TURRET.md`): yaw STS3032 (−170°…+170°: a direct
cable, no slip ring, so it never turns through the back), pitch SCS0009 (−35°…+60°). Portable C,
no hardware calls: the caller writes the setpoints to the servos (goal position) and supplies the
time, the head's angles (from the left badge's IMU), the visor interlock and the camera's
detections. See `include/turret_ctl.h` for the behaviour.

Used by the turret node firmware (`firmware/turret/core`), which runs today in the web simulator
(`sim/web/badges/turret_wasm.c`). The laser is never switched on by this code.

    bash tests/run.sh       # host tests
