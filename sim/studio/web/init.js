// Film mode for the web simulator (sim/studio/web/film.py). Loaded before the page's own scripts:
//   - virtual time: setTimeout, requestAnimationFrame, performance.now and Date run on a clock the
//     film advances one frame at a time, so every frame is rendered whatever the machine's speed;
//   - a scripted Jarvis in place of the WebSocket: it speaks the real protocol (discovery answer,
//     challenge-response handshake, status, transcript, reply, cmd/ack, pcm16 audio) with the
//     answers and response times recorded from the real models, to the badge firmware and the
//     mainboard stand-in, which do everything else themselves;
//   - the film's layout, captions and cards.
// SPDX-License-Identifier: Apache-2.0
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

  // ---------------------------------------------------------------- HMAC-SHA256 (synchronous)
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
    const ip = new Uint8Array(64 + msg.length), op = new Uint8Array(96);
    for (let i = 0; i < 64; i++) { ip[i] = (k[i] || 0) ^ 0x36; op[i] = (k[i] || 0) ^ 0x5c; }
    ip.set(enc.encode(msg), 64);
    op.set(sha256(ip), 64);
    return hex(sha256(op));
  }

  // ---------------------------------------------------------------- the scripted Jarvis
  const DEVICE = 'f11a0c5e2026';
  const KEY = hex(sha256(enc.encode('helmet film key')));
  const realFetch = window.fetch.bind(window);
  window.fetch = (url, opts) => {
    if (String(url).includes('/api/sim-key')) {
      return Promise.resolve(new Response(JSON.stringify({ device: DEVICE, key: KEY }), { headers: { 'Content-Type': 'application/json' } }));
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
  };
  window.__film = film;
  const conns = [];
  let session = 0, cmdId = 0;
  const pending = new Map();
  const capOf = { visor_set: 'visor', badge_face: 'face', turret_aim: 'turret', turret_home: 'turret', camera_snap: 'camera' };

  function send(c, m) {
    const s = JSON.stringify({ v: 1, ...m });
    later(3, () => c.ws._deliver(s));
  }
  function nodeFor(cap) {
    for (let i = conns.length - 1; i >= 0; i--) if (conns[i].online && conns[i].caps.has(cap)) return conns[i];
    return null;
  }
  function badge() { return conns.findLast((c) => c.online && c.node === 'left-badge'); }

  function cmd(name, args) {
    const c = nodeFor(capOf[name]);
    film.cmdLog.push({ at: now, name, args, node: c?.node });
    if (!c) return Promise.resolve({ ok: false, error: 'no node' });
    const id = ++cmdId;
    send(c, { type: 'cmd', id, name, args });
    return new Promise((resolve) => {
      pending.set(id, (m) => { film.cmdLog.push({ at: now, ack: id, name, ok: m.ok }); resolve(m); });
      later(6000, () => { if (pending.delete(id)) resolve({ ok: false, error: 'timeout' }); });
    });
  }

  // One of Vega's sentences: the reply text, then its audio at playback pace, at most 0.6 s ahead.
  function say(id, text, lat) {
    const c = badge();
    const pcm = film.voices[id];
    if (!c || !pcm) return Promise.resolve();
    send(c, { type: 'reply', text });
    film.lines.push({ id, text, lat, sent: now, start: null, dur: pcm.length / 16 });
    film.pendingLine = film.lines[film.lines.length - 1];     // its first sample the badge plays
    return new Promise((resolve) => {
      let off = 0;
      const t0 = now;
      const pump = () => {
        const due = Math.min(pcm.length, Math.round(((now - t0) / 1000 + 0.6) * 16000));
        while (off < due) {
          const n = Math.min(3200, due - off);
          const b = new Uint8Array(1 + n * 2);
          b[0] = 0x02;
          b.set(new Uint8Array(pcm.buffer, pcm.byteOffset + off * 2, n * 2), 1);
          later(3, () => c.ws._deliver(b));
          off += n;
        }
        if (off < pcm.length) later(100, pump);
        else later(Math.max(0, (pcm.length / 16) - (now - t0)), resolve);     // when it has played
      };
      pump();
    });
  }
  const wait = (ms) => new Promise((r) => later(ms, r));

  // A turn as Jarvis ran it: steps start at their measured time after the transcript; a step's
  // `then` runs after its command is acked (a look: aim, then the picture); sentences are spoken
  // in order, each after the one before (Jarvis's speech queue).
  async function runTurn(t) {
    const c = badge();
    film.log.push(`turn ${t.id} at ${now.toFixed(0)}`);
    await wait(t.asr ?? 320);
    const from = now;
    send(c, { type: 'transcript', text: t.heard });
    send(c, { type: 'status', phase: 'thinking' });
    let speaking = false, chain = Promise.resolve();
    const run = async (step) => {
      if (step.cmd) await cmd(step.cmd, step.args || {});
      if (step.say) {
        chain = chain.then(async () => {
          if (!speaking) { speaking = true; send(c, { type: 'status', phase: 'speaking' }); }
          await say(step.say, step.text, step.lat);
        });
        await chain;
      }
      for (const s of step.then || []) await run(s);
    };
    await Promise.all(t.steps.map(async (step) => {
      const dt = from + (step.at || 0) - now;
      if (dt > 0) await wait(dt);
      await run(step);
    }));
    await chain;
    send(c, { type: 'audio_end' });
    send(c, { type: 'status', phase: 'idle' });
  }

  const server = {
    connect(ws) { const c = { ws, stage: 'hello', caps: new Set(), state: {}, online: false }; conns.push(c); return c; },
    receive(c, d) {
      if (typeof d !== 'string') return;                       // the microphone (not needed here)
      let m;
      try { m = JSON.parse(d); } catch { return; }
      if (c.stage === 'hello' && m.type === 'hello') {
        c.node = m.node;
        c.caps = new Set(m.caps || []);
        const snonce = hex(sha256(enc.encode(`${m.cnonce}${now}`))).slice(0, 32);
        c.cnonce = m.cnonce;
        c.stage = 'auth';
        send(c, { type: 'challenge', snonce, proof: hmacHex(KEY, `jarvis-server:${m.cnonce}:${snonce}`) });
      } else if (c.stage === 'auth' && m.type === 'auth') {
        c.stage = 'online';
        c.online = true;
        send(c, { type: 'welcome', session: ++session, tools: [] });
        film.log.push(`online ${c.node} at ${now.toFixed(0)}`);
      } else if (m.type === 'state') {
        if (Array.isArray(m.caps)) c.caps = new Set(m.caps);
        Object.assign(c.state, m);
      } else if (m.type === 'ack') {
        pending.get(m.id)?.(m);
        pending.delete(m.id);
      } else if (m.type === 'turn') {
        if (m.action === 'start') {
          send(c, { type: 'status', phase: 'listening' });
        } else if (m.action === 'end') {
          const t = film.turns[film.turn++];
          if (t) runTurn(t);
        }
      }
    },
    closed(c) { c.online = false; },
  };

  class FakeWS {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.binaryType = 'blob';
      this.onopen = this.onmessage = this.onclose = this.onerror = null;
      this.c = server.connect(this);
      this.c.ws = this;
      later(4, () => { this.readyState = 1; this.onopen?.({}); });
    }
    send(d) {
      if (this.readyState !== 1) return;
      const copy = typeof d === 'string' ? d : new Uint8Array(d.buffer ? d.buffer.slice(d.byteOffset, d.byteOffset + d.byteLength) : d);
      later(3, () => server.receive(this.c, copy));
    }
    close() {
      if (this.readyState >= 2) return;
      this.readyState = 3;
      later(2, () => { server.closed(this.c); this.onclose?.({ code: 1000 }); });
    }
    _deliver(m) {
      if (this.readyState !== 1) return;
      this.onmessage?.({ data: typeof m === 'string' ? m : m.buffer.slice(m.byteOffset, m.byteOffset + m.byteLength) });
    }
  }
  FakeWS.CONNECTING = 0; FakeWS.OPEN = 1; FakeWS.CLOSING = 2; FakeWS.CLOSED = 3;
  window.WebSocket = FakeWS;

  // ---------------------------------------------------------------- the film's controls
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
    overlay(now);
    return now;
  };
  film.run = async (ms, step = 20) => {            // advance without drawing (setup)
    const end = now + ms;
    film.draw = false;
    while (now < end) await film.frame(Math.min(step, end - now));
    film.draw = true;
  };
  film.key = (code, down) => window.dispatchEvent(new KeyboardEvent(down ? 'keydown' : 'keyup', { code, key: code === 'Space' ? ' ' : code }));
  film.setVoice = (id, b64) => {
    const b = Uint8Array.from(atob(b64), (ch) => ch.charCodeAt(0));
    film.voices[id] = new Int16Array(b.buffer);
  };
  film.input = (id, value) => {                  // a page control, as a hand would set it
    const e = document.getElementById(id);
    if (e.type === 'checkbox') { if (e.checked !== value) e.click(); } else { e.value = value; e.dispatchEvent(new Event('input')); }
  };

  // ---------------------------------------------------------------- layout and captions
  film.cards = [];        // {from, to, html, cls}
  film.chapters = [];     // {from, to, num, title}
  film.captions = [];     // wearer: {from, to, text}
  film.notes = [];        // {from, to, text} small callouts
  const css = `
  @font-face { font-family: Sora; src: url(/film/fonts/Sora.ttf); font-weight: 100 900; }
  @font-face { font-family: Orbitron; src: url(/film/fonts/Orbitron.ttf); font-weight: 400 900; }
  html.film, html.film body { overflow: hidden; }
  html.film body { display: block; width: 1920px; height: 1080px; background: #07090c; }
  html.film header, html.film footer, html.film .facts, html.film .hint, html.film .stage .tag,
  html.film .stage .visorbar, html.film .drop { display: none !important; }
  html.film main { display: block; position: absolute; inset: 0; }
  html.film .stage { position: absolute; inset: 0; border: 0; background: radial-gradient(ellipse at 45% 45%, #1b232c 0%, #07090c 72%); }
  html.film .badge { position: absolute; padding: 0; z-index: 5; gap: 14px; width: auto; }
  html.film .badge:first-of-type { left: 64px; bottom: 70px; }
  html.film .badge:last-of-type { left: 64px; bottom: 70px; display: none; }
  html.film .badge h2 { order: 2; font: 600 14px Sora; letter-spacing: .26em; color: #8a99a8; }
  html.film .bezel { width: 300px; padding: 15px; }
  html.film .tcam { width: 640px; height: 480px; right: 64px; top: 64px; border: 1px solid #3c4a58; border-radius: 10px;
    box-shadow: 0 24px 60px #000c; overflow: hidden; transition: none; }
  html.film .tcam .cap, html.film .tcam .rec { font: 500 15px Sora; letter-spacing: .04em; }
  html.film .tcam .cap { left: 14px; bottom: 12px; }
  html.film .tcam .rec { right: 14px; top: 12px; }
  #fx { position: fixed; inset: 0; z-index: 20; pointer-events: none; font-family: Sora, sans-serif; color: #eef3f7; }
  #fx .chapter { position: absolute; left: 64px; top: 60px; opacity: 0; }
  #fx .chapter .num { font: 600 16px Sora; letter-spacing: .32em; color: #34d2f5; }
  #fx .chapter .title { font: 600 40px/1.15 Sora; margin-top: 10px; letter-spacing: -.01em; max-width: 760px; }
  #fx .scrim { position: absolute; left: 0; right: 0; bottom: 0; height: 300px;
    background: linear-gradient(180deg, #05070a00 0%, #05070a99 55%, #05070ad0 100%); }
  #fx .subs { position: absolute; left: 420px; right: 420px; bottom: 74px; display: flex; flex-direction: column; gap: 18px; align-items: center; }
  #fx .line { opacity: 0; text-align: center; max-width: 1080px; }
  #fx .who { font: 600 14px Sora; letter-spacing: .28em; color: #8a99a8; display: flex; gap: 12px; align-items: center; justify-content: center; }
  #fx .who .lat { font: 600 13px Sora; letter-spacing: .04em; color: #06121a; background: #34d2f5; border-radius: 12px; padding: 2px 10px; }
  #fx .text { font: 400 32px/1.3 Sora; margin-top: 8px; text-shadow: 0 2px 14px #000; }
  #fx .line.vega .text { color: #bdefff; }
  #fx .note { position: absolute; font: 500 17px/1.35 Sora; color: #cfe3ee; background: #0c141bcc; border: 1px solid #24425166;
    border-radius: 10px; padding: 10px 16px; opacity: 0; max-width: 520px; }
  #fx .card { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center; opacity: 0; background: radial-gradient(ellipse at 50% 45%, #0e151ccc, #05070acc 75%); }
  #fx .card.clear { background: none; }
  #fx .card.title { align-items: flex-start; text-align: left; padding-left: 110px;
    background: linear-gradient(90deg, #05070ae0 0%, #05070a99 30%, #05070a00 52%); }
  #fx .card.title h2 { line-height: 1.4; }
  #fx .card h1 { font: 700 84px Orbitron; letter-spacing: .08em; margin: 0; }
  #fx .card h2 { font: 400 30px Sora; color: #a9c3d2; margin: 18px 0 0; }
  #fx .card ul { list-style: none; padding: 0; margin: 34px 0 0; font: 400 24px/1.6 Sora; color: #cfe0ea; }
  #fx .card ul li b { color: #34d2f5; font-weight: 600; }
  #fx .card .small { font: 400 17px/1.5 Sora; color: #7d8f9e; margin-top: 30px; max-width: 1200px; }
  #fx .tagline { position: absolute; right: 64px; bottom: 40px; font: 500 14px Sora; letter-spacing: .12em; color: #6f8292; text-align: right; }
  #fx .fade { position: absolute; inset: 0; background: #000; opacity: 0; }
  `;
  const fx = { root: null };
  function build() {
    document.documentElement.classList.add('film');
    const st = document.createElement('style');
    st.textContent = css;
    document.head.appendChild(st);
    const r = document.createElement('div');
    r.id = 'fx';
    r.innerHTML = '<div class="scrim"></div><div class="chapter"><div class="num"></div><div class="title"></div></div><div class="subs"></div>'
      + '<div class="tagline">SIMULATED HELMET · REAL FIRMWARE · REAL ANSWERS</div><div class="fade"></div>';
    document.body.appendChild(r);
    fx.root = r;
    fx.chapter = r.querySelector('.chapter');
    fx.subs = r.querySelector('.subs');
    fx.fade = r.querySelector('.fade');
    fx.cardEls = film.cards.map((c) => {
      const d = document.createElement('div');
      d.className = `card ${c.cls || ''}`;
      d.innerHTML = c.html;
      r.insertBefore(d, fx.fade);
      return d;
    });
    fx.noteEls = film.notes.map((n) => {
      const d = document.createElement('div');
      d.className = 'note';
      d.style.cssText += n.style || '';
      d.innerHTML = n.text;
      r.appendChild(d);
      return d;
    });
  }
  film.build = build;
  const ramp = (t, a, b, f = 300) => Math.max(0, Math.min(1, (t - a) / f, (b - t) / f));
  film.fadeOut = null;
  function overlay(t) {
    if (!fx.root) return;
    const ft = t - (film.t0 ?? 0);
    film.cards.forEach((c, i) => { fx.cardEls[i].style.opacity = ramp(ft, c.from, c.to, c.fade ?? 500).toFixed(3); });
    film.notes.forEach((n, i) => { fx.noteEls[i].style.opacity = ramp(ft, n.from, n.to, 300).toFixed(3); });
    const ch = film.chapters.find((c) => ft >= c.from - 400 && ft < c.to + 400);
    if (ch) {
      fx.chapter.querySelector('.num').textContent = ch.num;
      fx.chapter.querySelector('.title').textContent = ch.title;
      fx.chapter.style.opacity = ramp(ft, ch.from, ch.to, 400).toFixed(3);
    } else fx.chapter.style.opacity = 0;
    // captions: the wearer's (film.py's timing) and Vega's (when its audio really plays)
    const items = [];
    for (const c of film.captions) if (ft >= c.from - 200 && ft < c.to + 250) items.push({ who: 'YOU', text: c.text, a: ramp(ft, c.from, c.to, 200), cls: 'you' });
    for (const l of film.lines) {
      if (l.start == null) continue;
      const a = l.start - film.t0, b = a + l.dur + 450;
      if (ft >= a - 200 && ft < b + 250) items.push({ who: 'VEGA', text: l.text, a: ramp(ft, a, b, 200), cls: 'vega', lat: l.lat });
    }
    const html = items.slice(-2).map((x) => `<div class="line ${x.cls}" style="opacity:${x.a.toFixed(3)}"><div class="who">${x.who}${x.lat ? `<span class="lat">${x.lat}</span>` : ''}</div><div class="text">${x.text}</div></div>`).join('');
    if (fx.subs.innerHTML !== html) fx.subs.innerHTML = html;
    const bd = document.querySelector('.badge');
    if (bd && film.badgeFrom != null) bd.style.opacity = Math.max(0, Math.min(1, (ft - film.badgeFrom) / 600)).toFixed(3);
    const tc = document.getElementById('tcam');
    if (tc && film.inset) {
      const a = ramp(ft, film.inset[0], film.inset[1], 700);
      const e = a * a * (3 - 2 * a);
      tc.style.right = `${(64 - (1 - e) * 760).toFixed(1)}px`;
    }
    fx.fade.style.opacity = film.fadeOut ? Math.max(0, Math.min(1, (ft - film.fadeOut) / 700)).toFixed(3) : 0;
  }
})();
