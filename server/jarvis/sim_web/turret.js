// The crown turret's controller (firmware/common/turret_ctl, WebAssembly). The page plays the
// helmet mainboard around it: Jarvis's commands in, the IMU's head angles, the visor interlock
// and the camera's detections; the 3D sensor head follows the pose it reports.
// SPDX-License-Identifier: Apache-2.0

const dec = new TextDecoder();

export async function loadTurret(bytes, onDone, now) {
  let x;
  const str = (p) => {
    const b = new Uint8Array(x.memory.buffer, p);
    let n = 0;
    while (b[n]) n++;
    return dec.decode(b.subarray(0, n));
  };
  const mod = await WebAssembly.compile(bytes);
  const imports = {};
  for (const imp of WebAssembly.Module.imports(mod)) {
    imports[imp.module] ??= {};
    imports[imp.module][imp.name] = imp.name === 'turret_done'
      ? (tag, ok, err) => onDone(tag >>> 0, !!ok, str(err))
      : () => 0;
  }
  x = (await WebAssembly.instantiate(mod, imports)).exports;
  x._initialize?.();
  x.turret_init(now >>> 0);
  const MODES = ['idle', 'moving', 'tracking', 'target lost'];
  return {
    attach(on) { x.turret_attach(on ? 1 : 0); },
    aim(tag, yaw, pitch) {
      return x.turret_aim(tag >>> 0, yaw, pitch) ? null : str(x.sim_scratch(0));
    },
    home(tag) { return x.turret_home(tag >>> 0) ? null : str(x.sim_scratch(0)); },
    track(on) { x.turret_track(on ? 1 : 0); },
    detection(b, pose, head, taken) {
      x.turret_detection(b.yaw, b.pitch, pose.yaw, pose.pitch, head.yaw, head.pitch, taken >>> 0);
    },
    step(t, head, visorMoving) { return !!x.turret_step(t >>> 0, head.yaw, head.pitch, visorMoving ? 1 : 0); },
    pose() {
      const f = new Float32Array(x.memory.buffer, x.turret_pose(), 2);
      return { yaw: f[0], pitch: f[1] };
    },
    state() {
      const s = str(x.turret_state());
      return s ? JSON.parse(s) : null;
    },
    mode() { const m = x.turret_mode(); return m < 0 ? 'detached' : MODES[m]; },
    light() { return !!x.turret_light(); },
    held() { return !!x.turret_held(); },
    cameraUsed() { x.turret_camera_used(); },
  };
}
