// The helmet mainboard, compiled to WebAssembly from its firmware (firmware/mainboard/core with
// common/turret_ctl and the badge's Jarvis client, jv_client.c): its own Jarvis node with the
// crown turret and the camera. The page plays the board around it: the camera (a JPEG of the 3D
// view from the turret's lens), the head's angles, the visor interlock and the detector.
// SPDX-License-Identifier: Apache-2.0

import { cstr, instantiate, netImports, Sockets, Task } from './badges.js';

const MODES = ['idle', 'moving', 'tracking', 'target lost'];

// hooks: as for the badges (log, wsUrl, port, getKey, tap, tapOut), plus camera() -> base64 JPEG
// with w, h ({jpg, w, h}) or null, and cameraReady().
export async function loadMainboard(bytes, hooks, now) {
  const task = new Task('mb_async_area');
  const socks = new Sockets(hooks.wsUrl, hooks.tap, hooks.closed);
  const x = await instantiate(bytes, {
    ...netImports(() => x, task, socks, hooks, 'M'),
    camera_jpeg: (buf, cap, wp, hp) => {
      const pic = hooks.camera?.();
      if (!pic) return 0;
      const b = Uint8Array.from(atob(pic.jpg), (c) => c.charCodeAt(0));
      if (b.length > cap) return 0;
      new Uint8Array(x.memory.buffer, buf, b.length).set(b);
      new Int32Array(x.memory.buffer, wp, 1)[0] = pic.w;
      new Int32Array(x.memory.buffer, hp, 1)[0] = pic.h;
      return b.length;
    },
    camera_ready: () => (hooks.cameraReady?.() ? 1 : 0),
  });
  task.bind(x);
  const seed = new Uint32Array(1);
  globalThis.crypto.getRandomValues(seed);
  x.sim_seed(globalThis.__virtual ? 0x5eed : seed[0] || 1);
  if (!x.mb_init(now >>> 0)) throw new Error('mainboard: out of memory');
  const str = (p) => (p ? cstr(x.memory, p) : '');
  return {
    task, sockets: socks,
    start() { task.run('mb_net_start'); },             // discovery, handshake, commands
    attach(on) { x.mb_attach(on ? 1 : 0); },
    forget() { x.mb_forget(); },
    ideal(on) { x.mb_ideal(on ? 1 : 0); },              // servos follow their setpoint at once                        // drop the key; it loads the simulator's anew
    aim(yaw, pitch) { return str(x.mb_aim(yaw, pitch)) || null; },
    home() { return this.aim(0, 0); },
    track(on) { x.mb_track(on ? 1 : 0); },
    detection(b, pose, head, taken) {
      x.mb_detection(b.yaw, b.pitch, pose.yaw, pose.pitch, head.yaw, head.pitch, taken >>> 0);
    },
    step(t, head, visorMoving) { return !!x.mb_step(t >>> 0, head.yaw, head.pitch, visorMoving ? 1 : 0); },
    pose() {
      const f = new Float32Array(x.memory.buffer, x.mb_pose(), 2);
      return { yaw: f[0], pitch: f[1] };
    },
    state() {
      const s = str(x.mb_state());
      return s ? JSON.parse(s) : null;
    },
    mode() { const m = x.mb_mode(); return m < 0 ? 'detached' : MODES[m]; },
    light() { return !!x.mb_light(); },
    held() { return !!x.mb_held(); },
  };
}
