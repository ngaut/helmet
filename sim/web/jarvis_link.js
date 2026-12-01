// The Jarvis end of the helmet protocol (PROTOCOL.md), in the page: the WebSocket the badge and
// turret firmware open goes to an in-page server instead of the Mac. Shared by the two Jarvis
// stand-ins the page can run with:
//   - sim/web/virtual.js: the film's and the deterministic tests' scripted Jarvis, on a virtual clock;
//   - sim/cloud/cloud.js: the web version's Jarvis (Vercel), in real time with a real model.
// Load it first; each of them calls JarvisLink({...}) with its own clock and what it does with a turn.
// What is here: the handshake (hello / challenge / auth / welcome), the nodes and their caps and
// state, commands and their acks, the voice down to the badge (pcm16, kind 0x02) at playback pace,
// signed scripts, and the WebSocket class the firmware's client gets.
// SPDX-License-Identifier: Apache-2.0
(() => {
  // ---------------------------------------------------------------- SHA-256 and HMAC (synchronous)
  const K = new Uint32Array([0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
    0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7,
    0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb,
    0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f,
    0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2]);
  function sha256(bytes) {
    const l = bytes.length, nb = ((l + 9 + 63) >> 6) << 6;
    const m = new Uint8Array(nb);
    m.set(bytes);
    m[l] = 0x80;
    const dv = new DataView(m.buffer);
    dv.setUint32(nb - 4, (l * 8) >>> 0);
    dv.setUint32(nb - 8, Math.floor(l / 0x20000000));
    const h = new Uint32Array([0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19]);
    const w = new Uint32Array(64);
    const r = (x, n) => (x >>> n) | (x << (32 - n));
    for (let o = 0; o < nb; o += 64) {
      for (let i = 0; i < 16; i++) w[i] = dv.getUint32(o + i * 4);
      for (let i = 16; i < 64; i++) {
        const s0 = r(w[i - 15], 7) ^ r(w[i - 15], 18) ^ (w[i - 15] >>> 3);
        const s1 = r(w[i - 2], 17) ^ r(w[i - 2], 19) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
      }
      let [a, b, c, d, e, f, g, hh] = h;
      for (let i = 0; i < 64; i++) {
        const t1 = (hh + (r(e, 6) ^ r(e, 11) ^ r(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i]) >>> 0;
        const t2 = ((r(a, 2) ^ r(a, 13) ^ r(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) >>> 0;
        hh = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
      }
      h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
    }
    const out = new Uint8Array(32);
    const ov = new DataView(out.buffer);
    for (let i = 0; i < 8; i++) ov.setUint32(i * 4, h[i]);
    return out;
  }
  const enc = new TextEncoder();
  const hex = (b) => [...b].map((x) => x.toString(16).padStart(2, '0')).join('');
  function hmacHex(key, msg) {
    let k = enc.encode(key);
    if (k.length > 64) k = sha256(k);
    const m = enc.encode(msg);
    const ip = new Uint8Array(64 + m.length), op = new Uint8Array(96);
    for (let i = 0; i < 64; i++) { ip[i] = (k[i] || 0) ^ 0x36; op[i] = (k[i] || 0) ^ 0x5c; }
    ip.set(m, 64);
    op.set(sha256(ip), 64);
    return hex(sha256(op));
  }

  // Which node a command goes to: the newest one online with its cap.
  const CAP_OF = { visor_set: 'visor', badge_face: 'face', turret_aim: 'turret', turret_home: 'turret', camera_snap: 'camera' };

  /* JarvisLink(o) installs the in-page server as window.WebSocket and returns its controls.
   *   o.later(ms, fn), o.now(): the clock (virtual or real)
   *   o.key(): the device key (hex) the firmware was given by /api/sim-key
   *   o.nonce(hello): the server nonce for a connection (default: 16 random bytes)
   *   o.delays: {open, send, recv, close, chunk} ms (the film keeps its own, for the same frames)
   *   o.cmdTimeout: ms before a command without an ack fails (6000; or cmd(name, args, ms))
   *   o.on: {online(c), mic(c, bytes), turn(c, m), text(c, m), event(c, m), cmd(c, name, args), ack(c, m)}
   */
  window.JarvisLink = function (o) {
    const { later, now } = o;
    const D = { open: 5, send: 1, recv: 1, close: 1, chunk: 0, ...(o.delays || {}) };
    const on = o.on || {};
    const nonce = o.nonce || (() => hex(crypto.getRandomValues(new Uint8Array(16))));
    const conns = [];
    let session = 0, cmdId = 0;
    const pending = new Map();

    const deliver = (c, m, ms) => (ms ? later(ms, () => c.ws._deliver(m)) : c.ws._deliver(m));
    const send = (c, m) => deliver(c, JSON.stringify({ v: 1, ...m }), D.send);
    const online = () => conns.filter((c) => c.online);
    const nodeFor = (cap) => online().findLast((c) => c.caps.has(cap)) || null;
    const badge = () => online().findLast((c) => c.node === 'left-badge') || null;
    function caps() {
      const s = new Set();
      for (const c of online()) for (const x of c.caps) s.add(x);
      return s;
    }
    function state() {
      const s = {};
      for (const c of online()) Object.assign(s, c.state);
      return s;
    }
    function cmd(name, args, timeout = o.cmdTimeout ?? 6000) {
      const c = nodeFor(CAP_OF[name]);
      on.cmd?.(c, name, args);
      if (!c) return Promise.resolve({ ok: false, error: 'this part is not online' });
      const id = ++cmdId;
      send(c, { type: 'cmd', id, name, args });
      return new Promise((resolve) => {
        pending.set(id, (m) => { on.ack?.(c, { ...m, name }); resolve(m); });
        later(timeout, () => { if (pending.delete(id)) resolve({ ok: false, error: 'the helmet did not answer' }); });
      });
    }
    // pcm (Int16Array, 16 kHz) to the badge at playback pace, at most 0.6 s ahead; resolves when it has played.
    function play(c, pcm) {
      return new Promise((resolve) => {
        let off = 0;
        const t0 = now();
        const pump = () => {
          const due = Math.min(pcm.length, Math.round(((now() - t0) / 1000 + 0.6) * 16000));
          while (off < due) {
            const n = Math.min(3200, due - off);
            const b = new Uint8Array(1 + n * 2);
            b[0] = 0x02;
            b.set(new Uint8Array(pcm.buffer, pcm.byteOffset + off * 2, n * 2), 1);
            deliver(c, b, D.chunk);
            off += n;
          }
          if (off < pcm.length) later(100, pump);
          else later(Math.max(0, pcm.length / 16 - (now() - t0)), resolve);
        };
        pump();
      });
    }
    // A program for the node, signed as Jarvis signs it (over this connection's nonces).
    function script(c, code) {
      const h = hex(sha256(enc.encode(code)));
      send(c, { type: 'script', name: c.node, code, sig: hmacHex(o.key(), `jarvis-script:${c.snonce}:${c.cnonce}:${c.node}:${h}`) });
    }

    const server = {
      connect(ws) {
        const c = { ws, stage: 'hello', caps: new Set(), state: {}, online: false };
        conns.push(c);
        return c;
      },
      receive(c, d) {
        if (typeof d !== 'string') { on.mic?.(c, new Uint8Array(d)); return; }
        let m;
        try { m = JSON.parse(d); } catch { return; }
        if (c.stage === 'hello' && m.type === 'hello') {
          c.node = m.node;
          c.caps = new Set(m.caps || []);
          c.cnonce = m.cnonce;
          c.snonce = nonce(m);
          c.stage = 'auth';
          send(c, { type: 'challenge', snonce: c.snonce, proof: hmacHex(o.key(), `jarvis-server:${m.cnonce}:${c.snonce}`) });
        } else if (c.stage === 'auth' && m.type === 'auth') {
          for (const x of conns) if (x !== c && x.online && x.node === c.node) x.ws.close();   // a newer page
          c.stage = 'online';
          c.online = true;
          send(c, { type: 'welcome', session: ++session, tools: [] });
          on.online?.(c);
        } else if (m.type === 'state') {
          if (Array.isArray(m.caps)) c.caps = new Set(m.caps);
          const { v, type, caps: _, ...rest } = m;
          Object.assign(c.state, rest);
        } else if (m.type === 'ack') {
          pending.get(m.id)?.(m);
          pending.delete(m.id);
        } else if (m.type === 'script_event') {
          on.event?.(c, m);
        } else if (m.type === 'turn') {
          on.turn?.(c, m);
        } else if (m.type === 'text') {
          on.text?.(c, m);
        }
      },
      closed(c) {
        c.online = false;
        const i = conns.indexOf(c);
        if (i >= 0) conns.splice(i, 1);
      },
    };

    class LinkWS {
      constructor(url) {
        this.url = url;
        this.readyState = 0;
        this.binaryType = 'blob';
        this.onopen = this.onmessage = this.onclose = this.onerror = null;
        this.c = server.connect(this);
        later(D.open, () => { this.readyState = 1; this.onopen?.({}); });
      }
      send(d) {
        if (this.readyState !== 1) return;
        const copy = typeof d === 'string' ? d
          : (d instanceof ArrayBuffer ? d.slice(0) : d.buffer.slice(d.byteOffset, d.byteOffset + d.byteLength));
        later(D.recv, () => server.receive(this.c, copy));
      }
      close() {
        if (this.readyState >= 2) return;
        this.readyState = 3;
        later(D.close, () => { server.closed(this.c); this.onclose?.({ code: 1000 }); });
      }
      _deliver(m) {
        if (this.readyState !== 1) return;
        this.onmessage?.({ data: typeof m === 'string' ? m : m.buffer.slice(m.byteOffset, m.byteOffset + m.byteLength) });
      }
    }
    LinkWS.CONNECTING = 0; LinkWS.OPEN = 1; LinkWS.CLOSING = 2; LinkWS.CLOSED = 3;
    window.WebSocket = LinkWS;

    return { conns, online, nodeFor, badge, caps, state, send, cmd, play, script };
  };
  window.JarvisLink.sha256 = sha256;
  window.JarvisLink.hex = hex;
  window.JarvisLink.hmacHex = hmacHex;
})();
