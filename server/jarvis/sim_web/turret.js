// The crown turret, compiled to WebAssembly from its own firmware (firmware/turret/core with
// common/turret_ctl, the IMU fusion and the badge's Jarvis client, jv_client.c): the XIAO ESP32S3
// Sense in the stage, a Jarvis node of its own ("turret") on its own Wi-Fi. The page plays what is
// around it: the head's true pose (its IMU is simulated in the module), the camera (a JPEG of the
// 3D view from the lens), the detector, the ESP-NOW broadcasts it hears, and its power (the
// magnetic mount's pogo pins: taken off the helmet it is off; put back, it boots afresh).
// SPDX-License-Identifier: Apache-2.0

import { cstr, instantiate, jsRandom, netImports, Sockets, Task } from './badges.js';

const MODES = ['idle', 'moving', 'tracking', 'target lost'];

// hooks: as for the badges (log, wsUrl, port, getKey, tap, tapOut, closed), plus camera() ->
// {jpg (base64), w, h} or null, and cameraReady(). now(): the page clock, for a boot.
// The board's NVS for its IMU calibration (turret_imu.h): kept across power cycles, and across
// page loads in this browser (not on the virtual clock, whose runs must repeat).
const NVS_KEY = 'helmet-sim.turret-imu-cal';
function nvsRead() {
  if (globalThis.__virtual) return null;
  try {
    const v = localStorage.getItem(NVS_KEY);
    return v ? Uint8Array.from(atob(v), (c) => c.charCodeAt(0)) : null;
  } catch { return null; }
}
function nvsWrite(b) {
  if (globalThis.__virtual) return;
  try { localStorage.setItem(NVS_KEY, btoa(String.fromCharCode(...b))); } catch { /* storage off */ }
}

export async function loadTurret(bytes, hooks, now) {
  const socks = new Sockets(hooks.wsUrl, hooks.tap, hooks.closed,     // its Wi-Fi, kept across boots
    globalThis.__virtual ? jsRandom(0x7e57) : Math.random);
  let x = null, task = null, ideal = false, boots = 0;
  let nvs = nvsRead();

  async function boot(t) {
    const tk = new Task('tn_async_area', (e) => hooks.failed?.('T', e));
    const inst = await instantiate(bytes, {
      ...netImports(() => inst, tk, socks, hooks, 'T'),
      camera_jpeg: (buf, cap, wp, hp) => {
        const pic = hooks.camera?.();
        if (!pic) return 0;
        const b = Uint8Array.from(atob(pic.jpg), (c) => c.charCodeAt(0));
        if (b.length > cap) return 0;
        new Uint8Array(inst.memory.buffer, buf, b.length).set(b);
        new Int32Array(inst.memory.buffer, wp, 1)[0] = pic.w;
        new Int32Array(inst.memory.buffer, hp, 1)[0] = pic.h;
        return b.length;
      },
      camera_ready: () => (hooks.cameraReady?.() ? 1 : 0),
      cal_load: (ptr, size) => {
        if (!nvs || nvs.length !== size) return 0;
        new Uint8Array(inst.memory.buffer, ptr, size).set(nvs);
        return size;
      },
      cal_save: (ptr, size) => {
        nvs = new Uint8Array(inst.memory.buffer, ptr, size).slice();
        nvsWrite(nvs);
        hooks.log?.('T', 'IMU calibration saved');
      },
    });
    tk.bind(inst);
    const seed = new Uint32Array(1);
    globalThis.crypto.getRandomValues(seed);
    inst.sim_seed(globalThis.__virtual ? 0x7e57 + boots : seed[0] || 1);
    boots++;
    if (!inst.tn_init(t >>> 0)) throw new Error('turret: out of memory');
    inst.tn_ideal(ideal ? 1 : 0);
    x = inst;
    task = tk;
  }
  await boot(now);
  const str = (p) => (p ? cstr(x.memory, p) : '');
  const on = () => x !== null;
  let lastPose = { yaw: 0, pitch: 0 };

  return {
    sockets: socks,
    get task() { return task; },
    start() { if (on()) task.run('tn_net_start'); },   // discovery, handshake, commands
    // Plugged in or not: the pogo pins are its power. Off: no Wi-Fi, the servos stay where they
    // are, Jarvis loses the node and its caps. On again: a fresh boot (the head re-homes).
    async power(p, t) {
      if (!p && on()) {
        lastPose = this.pose();
        task.kill();
        socks.closeAll();
        x = null;
      } else if (p && !on()) {
        await boot(t);
        task.run('tn_net_start');
      }
    },
    get powered() { return on(); },
    forget() { if (on()) x.tn_forget(); },             // drop the key; it loads the simulator's anew
    ideal(v) { ideal = !!v; if (on()) x.tn_ideal(ideal ? 1 : 0); },   // ideal IMU, servos at their goal
    aim(yaw, pitch) { return on() ? str(x.tn_aim(yaw, pitch)) || null : 'the turret is off'; },
    home() { return this.aim(0, 0); },
    track(v) { if (on()) x.tn_track(v ? 1 : 0); },
    detection(b, taken) { if (on()) x.tn_detection(b.yaw, b.pitch, taken >>> 0); },
    // An ESP-NOW broadcast on the turret's Wi-Fi channel (the left badge's visor status).
    espnow(frame, t) {
      if (!on() || frame.length > 512) return;
      new Uint8Array(x.memory.buffer, x.sim_scratch(2), frame.length).set(frame);
      x.tn_espnow(frame.length, t >>> 0);
    },
    // The control task to `t`; head: the head's true pose (the module simulates its IMU).
    step(t, head) { return on() && !!x.tn_step(t >>> 0, head.yaw, head.pitch, head.roll || 0); },
    pose() {
      if (!on()) return lastPose;
      const f = new Float32Array(x.memory.buffer, x.tn_pose(), 2);
      return { yaw: f[0], pitch: f[1] };
    },
    head() {                                            // the head as the turret's IMU sees it
      if (!on()) return null;
      const f = new Float32Array(x.memory.buffer, x.tn_head(), 3);
      return { yaw: f[0], pitch: f[1], roll: f[2] };
    },
    visorHold() { return on() && !!x.tn_visor_hold(); },
    // The IMU calibration: state, whether it is turning to align, and its errors against the
    // simulated board's truth (bias deg/s, axis deg; -1 = not yet).
    imu() {
      if (!on()) return null;
      const f = new Float32Array(x.memory.buffer, x.tn_imu(), 4);
      return { state: ['raw', 'bias', 'aligned'][f[0] | 0], turning: !!f[1], biasErr: f[2], axisErr: f[3] };
    },
    // Forget the saved calibration (as if the board were new).
    eraseCalibration() { nvs = null; try { localStorage.removeItem(NVS_KEY); } catch { /* */ } },
    state() {
      if (!on()) return null;
      const s = str(x.tn_state());
      return s ? JSON.parse(s) : null;
    },
    mode() { return on() ? MODES[x.tn_mode()] : 'off'; },
    light() { return on() && !!x.tn_light(); },
    held() { return on() && !!x.tn_held(); },
  };
}
