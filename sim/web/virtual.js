// The web simulator on a virtual clock, with a scripted Jarvis: for deterministic tests
// (tests/test_sim_virtual.py). Loaded before the page's own scripts:
//   - virtual time: setTimeout, requestAnimationFrame, performance.now and Date run on a clock the
//     caller advances (__virtual.frame / run), so a run does not depend on the machine's speed and
//     gives the same result every time;
//   - a scripted Jarvis in place of the WebSocket: it speaks the real protocol (handshake, status,
//     transcript, reply, cmd/ack, pcm16 audio; JarvisLink, at the top of this file) with given
//     answers and timings, to the badge and turret firmware, which do everything else themselves.
// The page's own code is unchanged; clock.js sees __virtual and uses these timers.
// SPDX-License-Identifier: Apache-2.0
// The Jarvis end of the helmet protocol (PROTOCOL.md), in the page: the handshake, the nodes and
// their caps and state, commands and their acks, the voice down to the badge (pcm16) at playback
// pace, signed scripts, and the WebSocket the firmware's client gets. The scripted Jarvis below
// (window.__virtual) runs on it.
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

(() => {
  // ---------------------------------------------------------------- virtual time
  const real = { MessageChannel: window.MessageChannel };
  let now = 0;
  let seq = 0;
  const timers = new Map();
  window.setTimeout = (fn, ms = 0, ...a) => {
    const id = ++seq;
    timers.set(id, { t: now + Math.max(0, +ms || 0), o: id, fn, a });
    return id;
  };
  window.setInterval = (fn, ms = 0, ...a) => {
    const id = ++seq;
    timers.set(id, { t: now + Math.max(1, +ms || 1), o: id, fn, a, every: Math.max(1, +ms || 1) });
    return id;
  };
  window.clearTimeout = window.clearInterval = (id) => timers.delete(id);
  performance.now = () => now;
  const EPOCH = Date.UTC(2026, 10, 27, 18, 0, 0);
  Date.now = () => EPOCH + Math.floor(now);
  let rafs = [];
  window.requestAnimationFrame = (fn) => { rafs.push(fn); return rafs.length; };
  window.cancelAnimationFrame = () => {};
  const yieldReal = () => new Promise((r) => {
    const c = new real.MessageChannel();
    c.port1.onmessage = () => r();
    c.port2.postMessage(0);
  });
  async function runUntil(t) {
    for (let guard = 0; guard < 100000; guard++) {
      await yieldReal();
      let best = null;
      for (const [id, x] of timers) {
        if (x.t <= t && (!best || x.t < best[1].t || (x.t === best[1].t && x.o < best[1].o))) best = [id, x];
      }
      if (!best) break;
      const [id, x] = best;
      now = Math.max(now, x.t);
      if (x.every) { x.t += x.every; x.o = ++seq; } else timers.delete(id);
      try { x.fn(...x.a); } catch (e) { console.error('timer', e); }
    }
    now = Math.max(now, t);
  }
  const later = (ms, fn) => window.setTimeout(fn, ms);
  window.__virtual = true;                 // (replaced by the controls object below)

  const { sha256, hex } = window.JarvisLink;
  const enc = new TextEncoder();

  // ---------------------------------------------------------------- the scripted Jarvis
  const DEVICE = 'f11a0c5e2026';
  const KEY = hex(sha256(enc.encode('helmet film key')));
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    if (String(url).includes('/api/sim-key')) {
      // not a real Response: its body would be read in a real-time task, at no fixed virtual time
      const body = { device: DEVICE, key: KEY };
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
    }
    return realFetch(url, opts);
  };

  const film = {
    now: () => now,
    voices: {},          // id -> Int16Array (16 kHz), set by film.py
    turns: [],           // what Jarvis does after each turn (film.py)
    lines: [],           // {id, text, sent, start, dur} Vega's lines as they go out and play
    audioLog: [],
    cmdLog: [],
    turn: 0,
    log: [],
    events: [],          // {at, name, data} the badge's script events (widget_done...)
    skips: [],           // {at, ms} virtual time passed over without frames (film.skip)
    asking: null,        // a question on the badge waiting for its answer (badge_ask)
  };
  window.__virtual = window.__film = film;
  let link = null;
  const send = (c, m) => link.send(c, m);
  const badge = () => link.badge();
  const cmd = (name, args) => link.cmd(name, args);

  // One of Vega's sentences: the reply text, then its audio at playback pace, at most 0.6 s ahead.
  function say(id, text, lat) {
    const c = badge();
    const pcm = film.voices[id];
    if (!c || !pcm) return Promise.resolve();
    send(c, { type: 'reply', text });
    film.lines.push({ id, text, lat, sent: now, start: null, dur: pcm.length / 16 });
    film.pendingLine = film.lines[film.lines.length - 1];     // its first sample the badge plays
    return link.play(c, pcm);
  }
  const wait = (ms) => new Promise((r) => later(ms, r));

  // badge_ask: the questions one page at a time on the badge's home screen; a page is answered by
  // a tap on the badge (its script_event ask_answer) or by speech (a turn while it waits).
  let askId = 1000;
  async function ask(c, t, pages) {
    send(c, { type: 'status', phase: 'idle' });              // waiting: the badge shows the question
    for (let i = 0; i < pages.length; i++) {
      const p = pages[i], id = ++askId;
      const w = { kind: 'ask', id, question: p.question, options: p.options, multi: !!p.multi, hint: 'Hold to talk', ok: 'OK' };
      if (p.rec) w.rec = p.rec;
      if (pages.length > 1) w.page = `${i + 1}/${pages.length}`;
      send(c, { type: 'script_msg', data: { widget: w } });
      film.log.push(`ask ${id} at ${now.toFixed(0)}`);
      const got = await new Promise((resolve) => { film.asking = { id, resolve, heard: p.heard }; });
      film.asking = null;
      film.log.push(`answer ${JSON.stringify(got)} at ${now.toFixed(0)}`);
      if (got.said) {                                           // spoken: recognised, then on
        await wait(t.asr ?? 320);
        send(c, { type: 'transcript', text: got.said });
        send(c, { type: 'status', phase: 'thinking' });
      } else await wait(p.next ?? 40);
    }
    send(c, { type: 'script_msg', data: { widget: { kind: 'clear', id: ++askId } } });
  }

  // A turn as Jarvis ran it: steps start at their measured time after the transcript; a step's
  // `then` runs after its command is acked (a look: aim, then the picture); sentences are spoken
  // in order, each after the one before (Jarvis's speech queue). A step's `widget` goes to the
  // badge's home screen (badge_show); its `ask` waits for the answers, and its `after` steps then
  // start at their measured times after the last answer.
  async function runTurn(t) {
    const c = badge();
    film.log.push(`turn ${t.id} at ${now.toFixed(0)}`);
    await wait(t.asr ?? 320);
    if (t.heard) {                                     // (none: a turn of Jarvis's own, film.runNext)
      send(c, { type: 'transcript', text: t.heard });
      send(c, { type: 'status', phase: 'thinking' });
    }
    let speaking = false, chain = Promise.resolve();
    const run = async (step) => {
      if (step.widget) send(c, { type: 'script_msg', data: { widget: step.widget } });
      if (step.script != null) link.script(c, step.script);   // a program for the badge, signed as Jarvis signs it
      if (step.cmd) await cmd(step.cmd, step.args || {});
      if (step.say) {
        chain = chain.then(async () => {
          if (!speaking) { speaking = true; send(c, { type: 'status', phase: 'speaking' }); }
          await say(step.say, step.text, step.lat);
        });
        await chain;
      }
      for (const s of step.then || []) await run(s);
      if (step.ask) {
        await ask(c, t, step.ask);
        await steps(step.after || [], now);
      }
    };
    const steps = (list, from) => Promise.all(list.map(async (step) => {
      const dt = from + (step.at || 0) - now;
      if (dt > 0) await wait(dt);
      await run(step);
    }));
    await steps(t.steps, now);
    await chain;
    send(c, { type: 'audio_end' });
    send(c, { type: 'status', phase: 'idle' });
  }

  // The film's own timings (ms), so a film comes out with the same frames as before.
  link = window.JarvisLink({
    later, now: () => now, key: () => KEY, delays: { open: 4, send: 3, recv: 3, close: 2, chunk: 3 },
    nonce: (m) => hex(sha256(enc.encode(`${m.cnonce}${now}`))).slice(0, 32),
    on: {
      online(c) { film.log.push(`online ${c.node} at ${now.toFixed(0)}`); },
      cmd(c, name, args) { film.cmdLog.push({ at: now, name, args, node: c?.node }); },
      ack(c, m) { film.cmdLog.push({ at: now, ack: m.id, name: m.name, ok: m.ok }); },
      event(c, m) {
        film.events.push({ at: now, name: m.name, data: m.data });
        if (m.name === 'ask_answer' && film.asking && m.data?.id === film.asking.id) film.asking.resolve({ picked: m.data.picked });
      },
      turn(c, m) {
        if (m.action === 'start') {
          send(c, { type: 'status', phase: 'listening' });
        } else if (m.action === 'end' && film.asking) {      // an answer to the question on the badge
          film.asking.resolve({ said: film.asking.heard });
        } else if (m.action === 'end') {
          const t = film.turns[film.turn++];
          if (t) runTurn(t);
        }
      },
    },
  });

  // ---------------------------------------------------------------- the film's controls
  film.afterFrame = [];               // called after each frame (the film's captions)
  film.draw = true;                  // false: run the page's frames but skip the 3D render (setup)
  film.frame = async (dt, cam, draw) => {
    if (draw !== undefined) film.draw = draw;
    await runUntil(now + dt);
    const v = window.__view;
    if (cam && v) Object.assign(v, cam);
    const fs = rafs;
    rafs = [];
    const render = v?.render;
    if (v && !film.draw) v.render = () => {};
    for (const f of fs) { try { f(now); } catch (e) { console.error('frame', e); } }
    if (v && !film.draw) v.render = render;
    await yieldReal();
    for (const f of film.afterFrame) f(now);
    return now;
  };
  film.run = async (ms, step = 20) => {            // advance without drawing (setup)
    const end = now + ms;
    film.draw = false;
    while (now < end) await film.frame(Math.min(step, end - now));
  film.draw = true;
  };
  film.skip = async (ms) => {                     // time passes off screen ("3 minutes later")
    film.skips.push({ at: now, ms });
    film.t0 += ms;
    await film.run(ms, 40);
  };
  film.program = (code) => {                     // a program for the badge between turns (signed)
    const c = badge();
    if (c) link.script(c, code);
  };
  film.runNext = () => { const t = film.turns[film.turn++]; if (t) runTurn(t); };
  film.tap = (x, y, down) => window.__badges?.left?.pointer(60 + x, 60 + y, down);   // the badge's canvas
  film.key = (code, down) => window.dispatchEvent(new KeyboardEvent(down ? 'keydown' : 'keyup', { code, key: code === 'Space' ? ' ' : code }));
  film.setVoice = (id, b64) => {
    const b = Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0));
    film.voices[id] = new Int16Array(b.buffer);
  };
  film.input = (id, value) => {                  // a page control, as a hand would set it
    const e = document.getElementById(id);
    if (e.type === 'checkbox') { if (e.checked !== value) e.click(); } else { e.value = value; e.dispatchEvent(new Event('input')); }
  };
})();
