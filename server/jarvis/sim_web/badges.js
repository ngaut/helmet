// The two ear badges, compiled from the firmware sources to WebAssembly (sim/web/badges), and the
// radio between them: the left badge's lighting frames reach the right badge only while it
// listens on their channel, as with ESP-NOW.
// The left badge runs the firmware's own Jarvis client (voice.c, jv_client.c). Its network task
// blocks (sleeps, waits for a WebSocket message); compiled with Asyncify, each such wait unwinds
// back to here, and the task is rewound into the same place once the promise settles, so the
// page never blocks. This file gives it the WebSocket, the discovery answer, the clock and the key.
// SPDX-License-Identifier: Apache-2.0

import { clock } from './clock.js';

const W = 360;
const enc = new TextEncoder();
const dec = new TextDecoder();

export function cstr(mem, ptr) {
  const b = new Uint8Array(mem.buffer, ptr);
  let n = 0;
  while (b[n]) n++;
  return dec.decode(b.subarray(0, n));
}

export async function instantiate(bytes, sim) {
  const mod = await WebAssembly.compile(bytes);
  const imports = {};
  for (const imp of WebAssembly.Module.imports(mod)) {
    imports[imp.module] ??= {};
    imports[imp.module][imp.name] = imp.module === 'sim' && sim[imp.name] ? sim[imp.name] : () => 0;
  }
  const inst = await WebAssembly.instantiate(mod, imports);
  inst.exports._initialize?.();
  return inst.exports;
}

// Asyncify (Binaryen): an import that has to wait starts an unwind and keeps a promise; when the
// export it was called from returns, the task is parked; when the promise settles, the task is
// rewound into the same import, which this time returns the promise's value.
export class Task {
  constructor(areaExport, onFail) {
    this.areaExport = areaExport;
    this.onFail = onFail;     // (error): the firmware task trapped (an abort, a bad pointer)
    this.x = null;
    this.pending = null;
    this.value = 0;
    this.area = 0;
    this.failed = null;
    this.dead = false;        // the board lost power: never resumed again
  }
  kill() { this.dead = true; }
  bind(x) {
    this.x = x;
    this.area = x[this.areaExport]();
  }
  wrap(fn) {
    return (...args) => {
      const x = this.x;
      if (x.asyncify_get_state() === 2) {          // rewinding: we are back, with the answer
        x.asyncify_stop_rewind();
        return this.value;
      }
      const m = new Uint32Array(x.memory.buffer, this.area, 2);
      m[0] = this.area + 8;
      m[1] = this.area + 8 + 65536;
      this.pending = Promise.resolve(fn(...args));
      x.asyncify_start_unwind(this.area);
      return 0;
    };
  }
  run(entry) {
    const x = this.x;
    try {
      x[entry]();
    } catch (e) {
      // After the first resume this runs inside a promise, where a throw would only be an
      // unhandled rejection: say so instead, once, and leave the task stopped.
      this.failed = e;
      console.error(`${entry} stopped:`, e);
      this.onFail?.(e);
      return;
    }
    if (x.asyncify_get_state() !== 1) return;     // returned for good (jv_client_run never does)
    x.asyncify_stop_unwind();
    this.pending.then((v) => { this.value = v | 0; }, () => { this.value = 0; }).then(() => {
      if (this.dead) return;
      x.asyncify_start_rewind(this.area);
      this.run(entry);
    });
  }
}

// xorshift32 in [0, 1): the page's own random numbers for injected faults, seeded like the C side.
export function jsRandom(seed) {
  let s = (seed >>> 0) || 1;
  return () => {
    s ^= s << 13; s >>>= 0;
    s ^= s >>> 17;
    s ^= s << 5; s >>>= 0;
    return s / 4294967296;
  };
}

// The left badge's WebSockets: a handle per jv_ws_connect, frames queued for jv_ws_poll.
export class Sockets {
  constructor(url, tap, onClose, rand = Math.random) {
    this.rand = rand;         // jitter: seeded under the virtual clock, so its runs repeat
    this.url = url;
    this.tap = tap;
    this.onClose = onClose;
    this.map = new Map();
    this.next = 1;
    this.opened = 0;
    this.offline = false;     // fault: this node's Wi-Fi is off
    this.latency = 0;         // fault: ms each way, +/- half of it as jitter (order kept)
  }
  // Deliver after the injected latency, in order.
  later(s, fn) {
    if (!this.latency) { fn(); return; }
    const at = Math.max(performance.now() + this.latency * (0.5 + this.rand()), s.last || 0);
    s.last = at;
    clock.after(at - performance.now(), fn);
  }
  send(s, data) { this.later(s.out, () => { if (!s.closed) s.ws.send(data); }); }
  setOffline(on) {
    this.offline = on;
    if (on) this.closeAll();
  }
  open(path) {
    if (this.frozen || this.offline) return -1;   // gave the helmet up to another tab / no Wi-Fi
    const h = this.next++;
    const s = { ws: new WebSocket(this.url(path)), q: [], open: false, closed: false, wake: [], out: {} };
    s.ws.binaryType = 'arraybuffer';
    const wake = () => { for (const f of s.wake.splice(0)) f(); };
    s.ws.onopen = () => { s.open = true; this.opened++; wake(); };
    s.ws.onmessage = (ev) => this.later(s, () => {
      if (typeof ev.data === 'string') {
        s.q.push({ op: 1, b: enc.encode(ev.data) });
        this.tap?.(ev.data);              // the page's chat log reads along; the firmware decides
      }
      else s.q.push({ op: 2, b: new Uint8Array(ev.data) });
      wake();
    });
    // Behind the messages still in flight (with latency injected): the last word before a close,
    // such as error "replaced", must reach the firmware before the close does.
    s.ws.onclose = () => this.later(s, () => { s.closed = true; wake(); this.onClose?.(); });
    this.map.set(h, s);
    return h;
  }
  wait(h, ms, ready) {
    const s = this.map.get(h);
    if (!s) return 0;
    if (ready(s)) return 1;
    return new Promise((resolve) => {
      const t = clock.after(ms, () => { s.wake = s.wake.filter((f) => f !== done); resolve(ready(s) ? 1 : 0); });
      const done = () => { clock.cancel(t); resolve(ready(s) ? 1 : 0); };
      s.wake.push(done);
    });
  }
  closeAll() { for (const h of [...this.map.keys()]) this.close(h); }
  close(h) {
    const s = this.map.get(h);
    this.map.delete(h);
    if (s) { s.closed = true; s.ws.close(); }
  }
}

// The firmware's Jarvis client underneath (sim_ws.c, sim_net.c, sim_jv_port.c): its WebSocket,
// the discovery answer, the clock, the device key in place of NVS, and the log.
// x: () => the module's exports; side: the log prefix.
export function netImports(x, task, socks, hooks, side) {
  // A key this node got by pairing with a code (jv_key_save), kept like the device's NVS: in this
  // browser, per node (not under the virtual clock, whose runs start from nothing).
  const store = `helmet-sim.paired-key.${side}`;
  const nvs = {
    get() { if (globalThis.__virtual) return null; try { return localStorage.getItem(store); } catch { return null; } },
    set(v) {
      if (globalThis.__virtual) return;
      try { if (v) localStorage.setItem(store, v); else localStorage.removeItem(store); } catch { /* storage off */ }
    },
  };
  let saved = nvs.get();
  // The badge's Lua script (jv_script_store_*), kept the same way, per node.
  const scriptKey = `helmet-sim.script.${side}`;
  // Under the virtual clock a run starts from what the film or test put there (__virtual.preload:
  // {[side]: {script, files: {name: base64}}}), else from nothing.
  const pre = globalThis.__virtual?.preload?.[side] || {};
  const flash = {
    get() { if (globalThis.__virtual) return pre.script ?? null; try { return localStorage.getItem(scriptKey); } catch { return null; } },
    set(v) {
      if (globalThis.__virtual) return true;
      try { if (v) localStorage.setItem(scriptKey, v); else localStorage.removeItem(scriptKey); return true; } catch { return false; }
    },
  };
  // Files Jarvis keeps on the badge (jv_file_*: the Lua libraries), as base64, per node; under the
  // virtual clock only in memory.
  const fileKey = (name) => `helmet-sim.file.${side}.${name}`;
  const mem = new Map(Object.entries(pre.files || {}).map(([k, v]) => [k, Uint8Array.from(atob(v), (c) => c.charCodeAt(0))]));
  const files = {
    get(name) {
      if (globalThis.__virtual) return mem.get(name) ?? null;
      try { const v = localStorage.getItem(fileKey(name)); return v === null ? null : Uint8Array.from(atob(v), (c) => c.charCodeAt(0)); }
      catch { return null; }
    },
    set(name, bytes) {
      if (globalThis.__virtual) { if (bytes.length) mem.set(name, bytes); else mem.delete(name); return true; }
      try {
        if (!bytes.length) { localStorage.removeItem(fileKey(name)); return true; }
        let s = '';
        for (let i = 0; i < bytes.length; i += 8192) s += String.fromCharCode(...bytes.subarray(i, i + 8192));
        localStorage.setItem(fileKey(name), btoa(s));
        return true;
      } catch { return false; }
    },
    names() {
      if (globalThis.__virtual) return [...mem.keys()];
      const out = [], pre = fileKey('');
      try { for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (k.startsWith(pre)) out.push(k.slice(pre.length)); } }
      catch { /* storage off */ }
      return out;
    },
  };
  const str = (p) => cstr(x().memory, p);
  const put = (buf, size, bytes) => {          // bytes and a NUL into the module's buffer
    if (bytes.length >= size) return 0;
    const v = new Uint8Array(x().memory.buffer, buf, bytes.length + 1);
    v.set(bytes);
    v[bytes.length] = 0;
    return 1;
  };
  return {
    log: (p) => hooks.log?.(side, str(p)),
    now_ms: () => performance.now() >>> 0,
    sleep_ms: task.wrap((ms) => clock.sleep(ms >>> 0)),
    key_load: task.wrap(async (buf, size) => {
      const key = saved ?? await Promise.resolve(hooks.getKey?.()).catch(() => null);
      if (!key) return 0;
      const b = enc.encode(key);
      if (b.length >= size) return 0;
      const v = new Uint8Array(x().memory.buffer, buf, b.length + 1);
      v.set(b);
      v[b.length] = 0;
      return 1;
    }),
    key_save: (p) => { saved = str(p); nvs.set(saved); return 1; },
    key_erase: () => { saved = null; nvs.set(null); },
    script_len: () => { const c = flash.get(); return c ? enc.encode(c).length : -1; },
    script_get: (buf, size) => {
      const b = enc.encode(flash.get() ?? '');
      if (!b.length || b.length >= size) return 0;
      const v = new Uint8Array(x().memory.buffer, buf, b.length + 1);
      v.set(b);
      v[b.length] = 0;
      return 1;
    },
    script_save: (p) => (flash.set(str(p)) ? 1 : 0),
    file_len: (n) => { const f = files.get(str(n)); return f ? f.length : -1; },
    file_get: (n, buf, size) => { const f = files.get(str(n)); return f && f.length ? put(buf, size, f) : 0; },
    file_save: (n, p, len) => (files.set(str(n), new Uint8Array(x().memory.buffer, p, len).slice()) ? 1 : 0),
    file_list: (buf, size) => put(buf, size, enc.encode(files.names().map((n) => n + '\n').join(''))),
    jarvis_port: () => (socks.offline ? 0 : hooks.port()),     // no Wi-Fi: discovery hears nothing
    net_up: () => (socks.offline ? 0 : 1),
    ws_open: (host, port, path) => socks.open(str(path)),
    ws_wait_open: task.wrap((h, ms) => Promise.resolve(socks.wait(h, ms >>> 0, (s) => s.open || s.closed)).then(() => {
      const s = socks.map.get(h);
      return s && s.open && !s.closed ? 1 : 0;
    })),
    ws_send: (h, op, ptr, len) => {
      const s = socks.map.get(h);
      if (!s || !s.open || s.closed) return -1;
      const b = new Uint8Array(x().memory.buffer, ptr, len);
      if (op === 1) {
        const text = dec.decode(b);
        socks.send(s, text);
        hooks.tapOut?.(text);
      }
      else if (op === 2) socks.send(s, b.slice());
      return len;                // the browser answers pings itself
    },
    ws_recv: (h, buf, cap, opPtr) => {
      const s = socks.map.get(h);
      if (!s) return -2;
      if (!s.q.length) return s.closed ? -2 : -1;
      const m = s.q[0];
      if (m.b.length > cap) return -3;
      s.q.shift();
      new Uint8Array(x().memory.buffer, buf, m.b.length).set(m.b);
      new Int32Array(x().memory.buffer, opPtr, 1)[0] = m.op;
      return m.b.length;
    },
    ws_wait: task.wrap((h, ms) => socks.wait(h, ms >>> 0, (s) => s.q.length > 0 || s.closed)),
    ws_close: (h) => socks.close(h),
  };
}

class Badge {
  constructor(x, prefix) {
    this.x = x;
    this.p = prefix;
    this.fb = 0;
  }
  get mem() { return this.x.memory; }
  str(ptr) { return cstr(this.mem, ptr); }
  put(i, text) {                        // a C string into scratch i (512 bytes)
    const ptr = this.x.sim_scratch(i);
    const b = enc.encode(String(text ?? ''));
    const n = Math.min(b.length, 510);
    let cut = n;                        // do not split a UTF-8 sequence
    while (cut < b.length && cut > 0 && (b[cut] & 0xc0) === 0x80) cut--;
    const view = new Uint8Array(this.mem.buffer, ptr, 512);
    view.set(b.subarray(0, cut));
    view[cut] = 0;
  }
  putBytes(i, bytes) {
    new Uint8Array(this.mem.buffer, this.x.sim_scratch(i), 512).set(bytes);
  }
  pointer(x, y, down) { this.x[this.p + '_pointer'](Math.round(x), Math.round(y), down ? 1 : 0); }
  // The panel's RGB565 (byte-swapped for the SPI bus, as on the device) into RGBA.
  paint(rgba) {
    const px = new Uint8Array(this.mem.buffer, this.fb, W * W * 2);
    for (let i = 0, j = 0; i < W * W * 2; i += 2, j += 4) {
      const v = (px[i] << 8) | px[i + 1];
      const r = v >> 11, g = (v >> 5) & 63, b = v & 31;
      rgba[j] = (r << 3) | (r >> 2);
      rgba[j + 1] = (g << 2) | (g >> 4);
      rgba[j + 2] = (b << 3) | (b >> 2);
      rgba[j + 3] = 255;
    }
  }
}

// hooks: log(side, text), radio(event) for the page's radio view, audio(pcmInt16) and flush() for
// Jarvis's voice as the badge plays it, speaker() -> 0..100 or -1 when nothing plays,
// wsUrl(path), port() (Jarvis's, for the discovery answer), getKey() -> "device:key" or null,
// tap(text) and tapOut(text) see each text message Jarvis and the badge send (the page's log),
// espnow(frame, channel) gets the badge's visor status broadcasts (for the turret).
export async function loadBadges(leftBytes, rightBytes, hooks, now) {
  let left, right;
  const seed = () => {
    if (globalThis.__virtual) return 0x5eed;      // the virtual clock's runs repeat exactly
    const a = new Uint32Array(1);
    globalThis.crypto.getRandomValues(a);
    return a[0] || 1;
  };
  const rx = await instantiate(rightBytes, {
    log: (p) => hooks.log?.('R', right.str(p)),
  });
  right = new Badge(rx, 'right');
  const task = new Task('left_async_area', (e) => hooks.failed?.('L', e));
  let radioLoss = 0;
  const rand = jsRandom(seed());
  const socks = new Sockets(hooks.wsUrl, hooks.tap, undefined, rand);
  const lx = await instantiate(leftBytes, {
    ...netImports(() => lx, task, socks, hooks, 'L'),
    audio_out: (ptr, n) => hooks.audio?.(new Int16Array(lx.memory.buffer, ptr, n).slice()),
    audio_flush: () => hooks.flush?.(),
    audio_queued: () => hooks.queued?.() ?? 0,
    speaker_level: () => hooks.speaker?.() ?? -1,
    backlight: (pct) => hooks.backlight?.(pct),
    light_tx: (ptr, len, ch) => {
      const frame = new Uint8Array(lx.memory.buffer, ptr, len).slice();
      const heard = right.x.right_channel() === ch && rand() * 100 >= radioLoss;
      hooks.radio?.({ kind: 'light', channel: ch, heard, frame });
      if (heard) {
        right.putBytes(0, frame);
        right.putBytes(1, [0x24, 0x58, 0x7c, 0x11, 0x22, 0x33]);
        rx.right_light_rx(len);
      }
    },
    // The visor status and head pose broadcasts (losses already applied by the badge's radio): to
    // the turret.
    status_tx: (ptr, len, ch) => {
      const frame = new Uint8Array(lx.memory.buffer, ptr, len).slice();
      hooks.radio?.({ kind: len === 16 ? 'head' : 'status', channel: ch, heard: true, frame });
      hooks.espnow?.(frame, ch);
    },
  });
  left = new Badge(lx, 'left');
  task.bind(lx);
  lx.sim_seed(seed());
  rx.sim_seed(seed());
  left.fb = lx.left_init(now >>> 0);         // the UI starts voice.c, which creates the network task
  right.fb = rx.right_init(now >>> 0);
  task.run('left_net_start');                 // ... and here it starts: discovery, handshake, turns
  const micBuf = lx.left_mic_buf();

  return {
    left, right, W,
    step(t) {
      t >>>= 0;
      const a = lx.left_step(t), b = rx.right_step(t);
      return { left: !!a, right: !!b };
    },
    // The badge's microphone (16 kHz mono int16): the codec streams all the time.
    mic(pcm) {
      for (let i = 0; i < pcm.length; i += 1024) {
        const part = pcm.subarray(i, i + 1024);
        new Int16Array(lx.memory.buffer, micBuf, part.length).set(part);
        lx.left_mic(part.length);
      }
    },
    // What the badge's voice.c knows (its face screen shows the same).
    voice() {
      const v = lx.left_snapshot();
      return { link: v & 15, phase: (v >> 4) & 15, speaker: (v >> 8) & 255,
        detail: left.str(lx.left_detail()), heard: left.str(lx.left_heard()), mood: left.str(lx.left_mood()) };
    },
    task, sockets: socks,
    // Typed text for Jarvis: the badge firmware sends it as if the wearer had said it.
    text(t) { left.put(0, t); lx.left_text(); },
    battery(p) { lx.left_battery(p | 0); },
    receiverPower(on) { lx.receiver_power(on ? 1 : 0); },
    // Faults: ESP-NOW packets lost (each way, % of them); the visor blocked where it is.
    radioLoss(percent) { radioLoss = percent; lx.radio_loss(percent | 0); },
    blockVisor(on) { lx.receiver_block(on ? 1 : 0); },
    receiverTravel() { return lx.receiver_travel(); },
    // The crown turret on its mount or not (the presence pin), and what the controller's switch
    // for its 5 V says: 'controller off', 'absent', 'seating', 'on', 'fault', 'locked off', 'off (battery)'.
    turretOnMount(on) { lx.receiver_turret(on ? 1 : 0); },
    turretPower() { return ['controller off', 'absent', 'seating', 'on', 'fault', 'locked off', 'off (battery)'][lx.receiver_turret_state() + 1]; },
    receiverChannel() { return lx.receiver_channel(); },
    visorState() { return ['offline', 'closed', 'open', 'closing', 'opening'][lx.left_visor_state()]; },
    glow() { return { left: lx.left_glow(), right: rx.right_glow(), rightChannel: rx.right_channel() }; },
    // The side lighting each ear shows ({style: 0 core / 1 ring / 2 arcs, glow 0..255}), and what
    // the left badge's Lua script holds (face "" / light null when it holds none).
    light() {
      const s = (v) => ({ style: v >> 8, glow: v & 255 });
      return { left: s(lx.left_light()), right: s(rx.right_light()) };
    },
    script() {
      const l = lx.left_script_light();
      return { face: left.str(lx.left_script_face()), light: l < 0 ? null : { style: l >> 8, glow: l & 255 } };
    },
    imuIdeal(on) { rx.right_imu_ideal(on ? 1 : 0); },
    pose(yaw, pitch, roll, streaming) {
      rx.right_pose(yaw, pitch, roll, streaming ? 1 : 0);
      lx.left_pose(yaw, pitch, roll);                // the left badge has an IMU too (head.c)
    },
    // The right badge's own reading (its fusion of the simulated IMU) and its gestures.
    fused() {
      const f = new Float32Array(rx.memory.buffer, rx.right_fused(), 5);
      return { yaw: f[0], pitch: f[1], roll: f[2], gesture: f[3] | 0, gestures: f[4] | 0 };
    },
  };
}

export const LINK = { FINDING: 0, PAIRING: 1, CONNECTING: 2, ONLINE: 3, OFFLINE: 4 };
export const PHASE = { idle: 0, listening: 1, thinking: 2, speaking: 3 };
