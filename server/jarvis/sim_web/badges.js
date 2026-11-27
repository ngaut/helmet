// The two ear badges, compiled from the firmware sources to WebAssembly (sim/web/badges), and the
// radio between them: the left badge's lighting frames reach the right badge only while it
// listens on their channel, as with ESP-NOW. Works in the browser and in Node (tests).
// SPDX-License-Identifier: Apache-2.0

const W = 360;
const enc = new TextEncoder();
const dec = new TextDecoder();

function cstr(mem, ptr) {
  const b = new Uint8Array(mem.buffer, ptr);
  let n = 0;
  while (b[n]) n++;
  return dec.decode(b.subarray(0, n));
}

async function instantiate(bytes, sim) {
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

// hooks: log(side, text), talk(down), forget(), battery(p), ack(tag, ok, resultJson, error),
// caps(capsJson), state(key, valueJson), radio(event) for the page's radio view.
export async function loadBadges(leftBytes, rightBytes, hooks, now) {
  let left, right;
  const seed = () => {
    const a = new Uint32Array(1);
    globalThis.crypto.getRandomValues(a);
    return a[0] || 1;
  };
  const rx = await instantiate(rightBytes, {
    log: (p) => hooks.log?.('R', right.str(p)),
  });
  right = new Badge(rx, 'right');
  const lx = await instantiate(leftBytes, {
    log: (p) => hooks.log?.('L', left.str(p)),
    talk: (d) => hooks.talk?.(!!d),
    forget: () => hooks.forget?.(),
    battery: (p) => hooks.battery?.(p),
    ack: (tag, ok, r, e) => hooks.ack?.(tag >>> 0, !!ok, left.str(r), left.str(e)),
    caps: (p) => hooks.caps?.(left.str(p)),
    state: (k, v) => hooks.state?.(left.str(k), left.str(v)),
    light_tx: (ptr, len, ch) => {
      const frame = new Uint8Array(lx.memory.buffer, ptr, len).slice();
      const heard = right.x.right_channel() === ch;
      hooks.radio?.({ kind: 'light', channel: ch, heard, frame });
      if (heard) {
        right.putBytes(0, frame);
        right.putBytes(1, [0x24, 0x58, 0x7c, 0x11, 0x22, 0x33]);
        rx.right_light_rx(len);
      }
    },
  });
  left = new Badge(lx, 'left');
  lx.sim_seed(seed());
  rx.sim_seed(seed());
  left.fb = lx.left_init(now >>> 0);
  right.fb = rx.right_init(now >>> 0);

  return {
    left, right, W,
    step(t) {
      t >>>= 0;
      const a = lx.left_step(t), b = rx.right_step(t);
      return { left: !!a, right: !!b };
    },
    // What the Jarvis client knows, for the left badge's screen.
    voice(link, phase, speaker, detail, heard) {
      left.put(0, detail);
      left.put(1, heard);
      lx.left_voice(link, phase, speaker | 0);
    },
    mood(m) { left.put(0, m); lx.left_mood(); },
    command(tag, name, argsJson) {
      left.put(0, name);
      left.put(1, argsJson);
      return !!lx.left_command(tag >>> 0);
    },
    reconnected() { lx.left_reconnected(); },
    battery(p) { lx.left_battery(p | 0); },
    receiverPower(on) { lx.receiver_power(on ? 1 : 0); },
    receiverTravel() { return lx.receiver_travel(); },
    receiverChannel() { return lx.receiver_channel(); },
    visorState() { return ['offline', 'closed', 'open', 'closing', 'opening'][lx.left_visor_state()]; },
    glow() { return { left: lx.left_glow(), right: rx.right_glow(), rightChannel: rx.right_channel() }; },
    pose(yaw, pitch, roll, streaming) { rx.right_pose(yaw, pitch, roll, streaming ? 1 : 0); },
    // The right badge's own reading (its fusion of the simulated IMU) and its gestures.
    fused() {
      const f = new Float32Array(rx.memory.buffer, rx.right_fused(), 5);
      return { yaw: f[0], pitch: f[1], roll: f[2], gesture: f[3] | 0, gestures: f[4] | 0 };
    },
  };
}

export const LINK = { FINDING: 0, PAIRING: 1, CONNECTING: 2, ONLINE: 3, OFFLINE: 4 };
export const PHASE = { idle: 0, listening: 1, thinking: 2, speaking: 3 };
