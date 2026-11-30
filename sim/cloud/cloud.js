// The web simulator's own Jarvis, for the version on Vercel (no Mac, no local models).
// Loaded before the page's scripts, it stands in for the Jarvis server the way sim/web/virtual.js
// does for the film, but in real time and with a real model:
//   - the WebSocket the badge and turret firmware open goes to an in-page server that speaks the
//     real protocol (hello / challenge / auth, state, turn, text, cmd / ack, reply, pcm16 voice);
//   - a turn: the wearer's words (the service's transcription of the badge's microphone, or the
//     browser's speech recognition, or typed text) go to /api/llm with the same system prompt and
//     tools as the Mac's Jarvis (jarvis.json, exported from server/jarvis); the tools it calls go
//     to the simulated helmet's firmware as commands, and its sentences are spoken (the service's
//     voice through the badge, or the browser's own) while the reply is still arriving;
//   - the access code: asked once, kept in this browser, sent with every request.
// The model, the service and its keys stay on the server (api/*.mjs).
// SPDX-License-Identifier: Apache-2.0
(() => {
  const J = { ready: null, cfg: null, history: [], log: [] };
  window.__cloud = J;
  const realFetch = window.fetch.bind(window);
  const enc = new TextEncoder();
  const hex = (b) => [...new Uint8Array(b)].map((x) => x.toString(16).padStart(2, '0')).join('');
  const later = (ms, fn) => setTimeout(fn, ms);
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  const note = (s) => { J.log.push(`${new Date().toISOString().slice(11, 19)} ${s}`); console.log('[cloud]', s); };

  // ---------------------------------------------------------------- the access code
  const CODE_KEY = 'helmetAccessCode';
  const code = () => { try { return localStorage.getItem(CODE_KEY) || ''; } catch { return J.code || ''; } };
  const api = (path, opts = {}) => realFetch(path, { ...opts, method: 'POST',
    headers: { ...(opts.headers || {}), 'x-access-code': code() } });

  async function checkCode() {
    const r = await api('/api/config', { headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const j = await r.json().catch(() => ({}));
    if (!r.ok || !j.ok) throw new Error(j.error || `status ${r.status}`);
    return j;
  }
  function gate(message) {
    return new Promise((resolve) => {
      const d = document.createElement('div');
      d.id = 'cloudGate';
      d.innerHTML = `<form><h2>Helmet simulator</h2><p>Enter the access code to talk to Jarvis.</p>
        <input type="password" autocomplete="current-password" placeholder="access code" required>
        <button>Start</button><p class="err"></p></form>`;
      d.style.cssText = 'position:fixed;inset:0;z-index:9999;display:flex;align-items:center;justify-content:center;'
        + 'background:rgba(8,10,14,.92);color:#e8ecf2;font:15px system-ui,sans-serif';
      const f = d.querySelector('form');
      f.style.cssText = 'display:flex;flex-direction:column;gap:10px;min-width:260px';
      d.querySelector('.err').textContent = message || '';
      d.querySelector('.err').style.color = '#ff8a7a';
      f.addEventListener('submit', async (e) => {
        e.preventDefault();
        const v = f.querySelector('input').value.trim();
        try { localStorage.setItem(CODE_KEY, v); } catch { J.code = v; }
        try {
          J.cfg = await checkCode();
          d.remove();
          resolve(J.cfg);
        } catch (err) {
          d.querySelector('.err').textContent = String(err.message || err);
        }
      });
      const put = () => document.body.appendChild(d);
      if (document.body) put(); else addEventListener('DOMContentLoaded', put);
    });
  }
  J.ready = (async () => {
    if (code()) {
      try { J.cfg = await checkCode(); return J.cfg; } catch (e) { return gate(String(e.message || e)); }
    }
    return gate('');
  })();

  // ---------------------------------------------------------------- what the page asks the server
  // The simulator's device key: made here, once per browser (it is only between this page and itself).
  const KEYS = 'helmetSimKey';
  function simKey() {
    let k;
    try { k = JSON.parse(localStorage.getItem(KEYS) || 'null'); } catch { k = null; }
    if (!k) {
      const r = crypto.getRandomValues(new Uint8Array(32));
      k = { device: hex(crypto.getRandomValues(new Uint8Array(6))), key: hex(r) };
      try { localStorage.setItem(KEYS, JSON.stringify(k)); } catch { /* private mode: this page only */ }
    }
    return k;
  }
  const jsonResponse = (obj, status = 200) => new Response(JSON.stringify(obj), {
    status, headers: { 'Content-Type': 'application/json' } });
  window.fetch = (url, opts) => {
    const u = String(url);
    if (u.includes('/api/sim-key')) return Promise.resolve(jsonResponse(simKey()));
    if (u.includes('/api/sim-restart')) {
      const n = conns.filter((c) => c.online).length;
      for (const c of [...conns]) c.ws.close();
      J.history = [];
      return Promise.resolve(jsonResponse({ ok: true, closed: n }));
    }
    if (u.includes('/api/sim-model')) {
      return Promise.resolve(jsonResponse({ ok: false, error: 'the web version keeps its own helmet model' }, 400));
    }
    return realFetch(url, opts);
  };

  // ---------------------------------------------------------------- the in-page server
  async function hmacHex(keyHex, msg) {
    const k = await crypto.subtle.importKey('raw', enc.encode(keyHex), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
    return hex(await crypto.subtle.sign('HMAC', k, enc.encode(msg)));
  }
  const conns = [];
  let session = 0, cmdId = 0;
  const pending = new Map();
  const CAP_OF = { visor_set: 'visor', badge_face: 'face', turret_aim: 'turret', turret_home: 'turret', camera_snap: 'camera' };

  function send(c, m) {
    const s = JSON.stringify({ v: 1, ...m });
    later(1, () => c.ws._deliver(s));
  }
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
  function cmd(name, args, timeout = 6000) {
    const c = nodeFor(CAP_OF[name]);
    if (!c) return Promise.resolve({ ok: false, error: 'this part is not online' });
    const id = ++cmdId;
    send(c, { type: 'cmd', id, name, args });
    return new Promise((resolve) => {
      pending.set(id, resolve);
      later(timeout, () => { if (pending.delete(id)) resolve({ ok: false, error: 'the helmet did not answer' }); });
    });
  }
  const phase = (p) => { const c = badge(); if (c) send(c, { type: 'status', phase: p }); };

  const server = {
    connect(ws) {
      const c = { ws, stage: 'hello', caps: new Set(), state: {}, online: false, mic: null };
      conns.push(c);
      return c;
    },
    async receive(c, d) {
      if (typeof d !== 'string') {                     // pcm16 up from the microphone (kind 0x01)
        const b = new Uint8Array(d);
        if (b[0] === 0x01 && c.mic) c.mic.push(b.slice(1));
        return;
      }
      let m;
      try { m = JSON.parse(d); } catch { return; }
      if (c.stage === 'hello' && m.type === 'hello') {
        const k = simKey();
        c.node = m.node;
        c.caps = new Set(m.caps || []);
        c.cnonce = m.cnonce;
        c.snonce = hex(crypto.getRandomValues(new Uint8Array(16)));
        c.stage = 'auth';
        send(c, { type: 'challenge', snonce: c.snonce, proof: await hmacHex(k.key, `jarvis-server:${m.cnonce}:${c.snonce}`) });
      } else if (c.stage === 'auth' && m.type === 'auth') {
        for (const o of conns) if (o !== c && o.online && o.node === c.node) o.ws.close();   // a newer page
        c.stage = 'online';
        c.online = true;
        send(c, { type: 'welcome', session: ++session, tools: [] });
        note(`online: ${c.node}`);
      } else if (m.type === 'state') {
        if (Array.isArray(m.caps)) c.caps = new Set(m.caps);
        const { v, type, caps: _, ...rest } = m;
        Object.assign(c.state, rest);
      } else if (m.type === 'ack') {
        pending.get(m.id)?.(m);
        pending.delete(m.id);
      } else if (m.type === 'turn') {
        if (m.action === 'start') {
          c.mic = [];
          listen.start();
          phase('listening');
        } else if (m.action === 'end') {
          const pcm = c.mic || [];
          note(`heard ${(pcm.reduce((a, p) => a + p.length, 0) / 32000).toFixed(1)} s`);
          c.mic = null;
          hear(c, pcm);
        } else if (m.action === 'cancel') {
          c.mic = null;
          listen.stop();
          phase('idle');
        }
      } else if (m.type === 'text' && typeof m.text === 'string' && m.text.trim()) {
        turn(m.text.trim());
      }
    },
    closed(c) {
      c.online = false;
      const i = conns.indexOf(c);
      if (i >= 0) conns.splice(i, 1);
    },
  };

  class CloudWS {
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.binaryType = 'blob';
      this.onopen = this.onmessage = this.onclose = this.onerror = null;
      this.c = server.connect(this);
      later(5, () => { this.readyState = 1; this.onopen?.({}); });
    }
    send(d) {
      if (this.readyState !== 1) return;
      const copy = typeof d === 'string' ? d
        : (d instanceof ArrayBuffer ? d.slice(0) : d.buffer.slice(d.byteOffset, d.byteOffset + d.byteLength));
      later(1, () => server.receive(this.c, copy));
    }
    close() {
      if (this.readyState >= 2) return;
      this.readyState = 3;
      later(1, () => { server.closed(this.c); this.onclose?.({ code: 1000 }); });
    }
    _deliver(m) {
      if (this.readyState !== 1) return;
      this.onmessage?.({ data: typeof m === 'string' ? m : m.buffer.slice(m.byteOffset, m.byteOffset + m.byteLength) });
    }
  }
  CloudWS.CONNECTING = 0; CloudWS.OPEN = 1; CloudWS.CLOSING = 2; CloudWS.CLOSED = 3;
  window.WebSocket = CloudWS;

  // ---------------------------------------------------------------- hearing the wearer
  // The browser's own recognition runs alongside, for a server without ASR_MODEL.
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  const listen = {
    rec: null, text: '', done: null,
    start() {
      this.text = '';
      if (J.cfg?.asr || !SR) return;
      try {
        const r = new SR();
        r.lang = navigator.language || 'en-US';
        r.interimResults = false;
        r.continuous = true;
        r.onresult = (e) => { for (let i = e.resultIndex; i < e.results.length; i++) if (e.results[i].isFinal) this.text += e.results[i][0].transcript; };
        let fin;
        this.done = new Promise((res) => { fin = res; });
        r.onend = () => fin();
        r.onerror = () => fin();
        r.start();
        this.rec = r;
      } catch (e) { note(`speech recognition: ${e.message || e}`); this.rec = null; }
    },
    async stop() {
      if (!this.rec) return this.text;
      try { this.rec.stop(); } catch { /* already stopped */ }
      await Promise.race([this.done, wait(2500)]);
      this.rec = null;
      return this.text.trim();
    },
  };

  function wav16k(parts) {
    const n = parts.reduce((a, p) => a + p.length, 0);
    const b = new Uint8Array(44 + n);
    const v = new DataView(b.buffer);
    const s = (o, t) => [...t].forEach((ch, i) => b[o + i] = ch.charCodeAt(0));
    s(0, 'RIFF'); v.setUint32(4, 36 + n, true); s(8, 'WAVE'); s(12, 'fmt ');
    v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
    v.setUint32(24, 16000, true); v.setUint32(28, 32000, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
    s(36, 'data'); v.setUint32(40, n, true);
    let o = 44;
    for (const p of parts) { b.set(p, o); o += p.length; }
    return b;
  }

  async function hear(c, pcm) {
    phase('thinking');
    let text = '';
    try {
      if (J.cfg?.asr) {
        const bytes = pcm.reduce((a, p) => a + p.length, 0);
        if (bytes > 6400) {                          // more than 0.2 s
          const r = await api('/api/asr', { headers: { 'Content-Type': 'audio/wav' }, body: wav16k(pcm) });
          const j = await r.json().catch(() => ({}));
          if (!r.ok || !j.ok) throw new Error(j.error || `status ${r.status}`);
          text = j.text || '';
        }
      } else {
        text = await listen.stop();
        if (!SR) { await speak('This browser cannot hear you here: type to me instead.'); phase('idle'); return; }
      }
    } catch (e) {
      note(`asr: ${e.message || e}`);
      await speak('Sorry, I could not hear that.');
      phase('idle');
      return;
    }
    if (!text.trim()) { phase('idle'); return; }
    turn(text.trim());
  }

  // ---------------------------------------------------------------- speaking
  // A sentence goes on the badge's screen (reply), and its sound to the badge as pcm16 at playback
  // pace (from the service's voice), or to the browser's own voice.
  let audioCtx = null;
  async function decode16k(buf) {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const a = await audioCtx.decodeAudioData(buf);
    const off = new OfflineAudioContext(1, Math.ceil(a.duration * 16000), 16000);
    const src = off.createBufferSource();
    src.buffer = a;
    src.connect(off.destination);
    src.start();
    const out = (await off.startRendering()).getChannelData(0);
    const pcm = new Int16Array(out.length);
    for (let i = 0; i < out.length; i++) pcm[i] = Math.max(-32768, Math.min(32767, Math.round(out[i] * 32767)));
    return pcm;
  }
  async function voiceOf(text) {
    if (!J.cfg?.tts) return null;
    try {
      const r = await api('/api/tts', { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }) });
      if (!r.ok) throw new Error(`status ${r.status}`);
      return await decode16k(await r.arrayBuffer());
    } catch (e) {
      note(`tts: ${e.message || e}: the browser speaks`);
      return null;
    }
  }
  function playOnBadge(c, pcm) {
    return new Promise((resolve) => {
      let off = 0;
      const t0 = performance.now();
      const pump = () => {
        const due = Math.min(pcm.length, Math.round(((performance.now() - t0) / 1000 + 0.6) * 16000));
        while (off < due) {
          const n = Math.min(3200, due - off);
          const b = new Uint8Array(1 + n * 2);
          b[0] = 0x02;
          b.set(new Uint8Array(pcm.buffer, pcm.byteOffset + off * 2, n * 2), 1);
          c.ws._deliver(b);
          off += n;
        }
        if (off < pcm.length) later(100, pump);
        else later(Math.max(0, pcm.length / 16 - (performance.now() - t0)), resolve);
      };
      pump();
    });
  }
  function browserSay(text) {
    return new Promise((resolve) => {
      if (!window.speechSynthesis) { later(Math.min(8000, 60 * text.length), resolve); return; }
      const u = new SpeechSynthesisUtterance(text);
      u.lang = /[㐀-鿿]/.test(text) ? 'zh-CN' : 'en-GB';
      u.onend = u.onerror = () => resolve();
      speechSynthesis.speak(u);
      later(1500 + 120 * text.length, resolve);        // (a browser that never says it has finished)
    });
  }
  let speaking = Promise.resolve(), saidAny = false, said = [];
  function speak(text) {
    const c = badge();
    said.push(text);
    const voice = voiceOf(text);                       // fetched now, played in turn
    speaking = speaking.then(async () => {
      if (!saidAny) { saidAny = true; phase('speaking'); }
      if (c) send(c, { type: 'reply', text });
      const pcm = await voice;
      if (pcm && c && c.online) await playOnBadge(c, pcm);
      else await browserSay(text);
    });
    return speaking;
  }

  // Sentences as they arrive, cleaned for speech (as turn.py's speakable and Splitter do).
  function speakable(s) {
    return s.replace(/[\u{10000}-\u{10FFFF}]/gu, '').replace(/[*#`>_~|]+/g, '')
      .replace(/\s*(?:—+|–|--+|…+|\.\.\.)\s*/g, ', ').replace(/\s+/g, ' ').trim();
  }
  class Splitter {
    constructor(out) { this.buf = ''; this.out = out; }
    push(t) {
      this.buf += t;
      for (;;) {
        const m = this.buf.match(/^[\s\S]*?(?:[.!?](?=\s)|[。！？；;\n])/);
        if (!m) break;
        this.buf = this.buf.slice(m[0].length);
        const s = speakable(m[0]);
        if (s.replace(/[.!?。！？；;,\s]/g, '')) this.out(s);
      }
    }
    end() { const s = speakable(this.buf); this.buf = ''; if (s.replace(/[.!?。！？；;,\s]/g, '')) this.out(s); }
  }

  // ---------------------------------------------------------------- the model
  let SPEC = null;
  const spec = () => SPEC || (SPEC = realFetch('jarvis.json').then((r) => r.json()));

  async function llm(messages, tools, onText) {
    const r = await api('/api/llm', { headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ messages, tools, temperature: 0.6, max_tokens: 1024 }) });
    if (!r.ok || !r.body) {
      const j = await r.json().catch(() => ({}));
      throw new Error(j.error || `status ${r.status}`);
    }
    const reader = r.body.getReader();
    const dec = new TextDecoder();
    let buf = '', content = '', inThink = false;
    const calls = {};
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, i).trim();
        buf = buf.slice(i + 1);
        if (!line.startsWith('data:')) continue;
        const data = line.slice(5).trim();
        if (data === '[DONE]') continue;
        let ch;
        try { ch = JSON.parse(data); } catch { continue; }
        if (ch.error) throw new Error(ch.error.message || JSON.stringify(ch.error));
        for (const c of ch.choices || []) {
          const d = c.delta || {};
          let t = d.content || '';
          if (t) {                                     // (a <think> block of a reasoning model is not said)
            if (t.includes('<think>')) { inThink = true; t = t.split('<think>')[0]; }
            if (inThink && t.includes('</think>')) { inThink = false; t = t.split('</think>').pop(); }
            else if (inThink) t = '';
            if (t) { content += t; onText(t); }
          }
          for (const tc of d.tool_calls || []) {
            const s = calls[tc.index ?? 0] || (calls[tc.index ?? 0] = { id: '', name: '', arguments: '' });
            s.id = tc.id || s.id;
            if (tc.function?.name) s.name += tc.function.name;
            if (tc.function?.arguments) s.arguments += tc.function.arguments;
          }
        }
      }
    }
    return { content, calls: Object.values(calls).filter((c) => c.name) };
  }

  const ZH = /[㐀-鿿豈-﫿]/;
  const MOOD_ZH = { neutral: '平静', happy: '开心', sad: '难过', angry: '生气', surprised: '惊讶', sleepy: '困',
                    thinking: '思考', love: '喜欢' };
  function ackOne(name, a, zh) {
    if (name === 'visor_set') return a.open ? (zh ? '正在打开面罩。' : 'Opening the visor.') : (zh ? '正在合上面罩。' : 'Closing the visor.');
    if (name === 'badge_face') return zh ? `表情换成${MOOD_ZH[a.mood] || a.mood}。` : `Face set to ${a.mood}.`;
    if (name === 'turret_aim') return zh ? '炮塔转向中。' : 'Aiming the turret.';
    if (name === 'turret_home') return zh ? '炮塔回正中。' : 'Centering the turret.';
    return null;
  }
  const n2 = (x) => String(x).padStart(2, '0');
  const CN = '零一二三四五六七八九';
  const cnNum = (n) => n < 10 ? CN[n] : (Math.floor(n / 10) === 1 ? '' : CN[Math.floor(n / 10)]) + '十' + (n % 10 ? CN[n % 10] : '');
  function zhTime(h, m) {
    const part = h < 6 ? '凌晨' : h < 9 ? '早上' : h < 12 ? '上午' : h < 13 ? '中午' : h < 18 ? '下午' : '晚上';
    const hh = h % 12 || (h === 0 ? 0 : 12);
    const hs = hh === 2 ? '两' : cnNum(hh);
    const ms = m === 0 ? '整' : m < 10 ? '零' + cnNum(m) + '分' : cnNum(m) + '分';
    return `${part}${hs}点${ms}`;
  }
  function liveStatus(cp) {
    const st = state(), bits = [];
    if (cp.has('battery') && typeof st.battery === 'number') bits.push(`battery ${Math.round(st.battery)}%`);
    if (cp.has('visor') && ['closed', 'open', 'closing', 'opening'].includes(st.visor)) bits.push(`visor ${st.visor}`);
    if (cp.has('turret') && st.turret && typeof st.turret === 'object') {
      const tu = st.turret;
      bits.push(`turret yaw ${tu.yaw ?? 0}, pitch ${tu.pitch ?? 0}` + (['tracking', 'target lost'].includes(tu.mode) ? ` (${tu.mode})` : ''));
    }
    const d = new Date(), h = d.getHours(), m = d.getMinutes();
    const spoken = `${h % 12 || 12}:${n2(m)} ${h < 12 ? 'am' : 'pm'}; ${zhTime(h, m)}`;
    bits.push(`local time ${n2(h)}:${n2(m)} (${spoken}), ` + d.toLocaleDateString('en-GB', { weekday: 'long', day: '2-digit', month: 'long', year: 'numeric' }).replace(',', ''));
    return 'Live status (mention it only when asked): ' + bits.join('; ') + '.';
  }
  function cameraWhere(S) {
    const tu = state().turret || {};
    const yaw = +tu.yaw || 0, pitch = +tu.pitch || 0;
    const side = Math.abs(yaw) < 5 ? 'straight ahead' : `${Math.abs(yaw).toFixed(0)} degrees to the wearer's ${yaw > 0 ? 'right' : 'left'}`;
    const tilt = Math.abs(pitch) < 5 ? '' : `, ${Math.abs(pitch).toFixed(0)} degrees ${pitch > 0 ? 'up' : 'down'}`;
    return `${S.camera_where} It points ${side}${tilt}; the picture is about 55 degrees wide, its left and right are the wearer's left and right.`;
  }

  async function look(S, question) {
    const snap = await cmd('camera_snap', {}, 5000);
    const pic = snap.ok ? (snap.result || {}) : {};
    if (!pic.jpg) return { ok: false, error: snap.error || 'the camera gave no picture' };
    const messages = [
      { role: 'system', content: S.vision_prompt.replace('{name}', S.name).replace('{where}', cameraWhere(S)) },
      ...J.history.filter((m) => m.role === 'user' || (m.role === 'assistant' && m.content)).slice(-6),
      { role: 'user', content: [
        { type: 'image_url', image_url: { url: `data:image/jpeg;base64,${pic.jpg}` } },
        { type: 'text', text: question } ] },
    ];
    const split = new Splitter(speak);
    const { content } = await llm(messages, undefined, (t) => split.push(t));
    split.end();
    return { ok: true, answered: content.trim() };
  }

  async function run(S, name, args) {
    const cp = caps();
    const t = S.tools[name];
    if (!t) return { ok: false, error: `no such tool here: ${name}` };
    if (t.cap && !cp.has(t.cap)) return { ok: false, error: 'this part is not installed on the helmet' };
    if (name === 'status_get') return { ok: true, ...state(), parts_online: [...cp].sort() };
    if (name === 'time_now') return { ok: true, now: new Date().toLocaleString('en-GB', { dateStyle: 'full', timeStyle: 'short' }) };
    if (name === 'look') return look(S, String(args.question || 'What do you see?'));
    if (name === 'turret_aim') {
      const yaw = Math.max(-180, Math.min(180, +args.yaw || 0)), pitch = Math.max(-35, Math.min(60, +args.pitch || 0));
      args = { yaw, pitch };
    }
    if (name === 'visor_set') args = { open: args.open === true || args.open === 'true' };
    if (name === 'badge_face' && !(S.tools.badge_face.parameters.properties.mood.enum || []).includes(args.mood)) {
      return { ok: false, error: `mood must be one of ${S.tools.badge_face.parameters.properties.mood.enum.join(', ')}` };
    }
    const r = await cmd(name, args);
    return r.ok ? { ok: true, ...(r.result && typeof r.result === 'object' ? r.result : {}) } : { ok: false, error: r.error || 'failed' };
  }

  let busy = Promise.resolve();
  function turn(text) {
    busy = busy.then(() => runTurn(text)).catch((e) => note(`turn: ${e.message || e}`));
    return busy;
  }
  J.turn = turn;

  async function runTurn(text) {
    const S = await spec();
    const c = badge();
    if (!c) return;
    send(c, { type: 'transcript', text });
    phase('thinking');
    saidAny = false;
    said = [];
    speaking = Promise.resolve();
    if (!J.cfg) { await speak('Enter the access code first.'); phase('idle'); return; }
    const cp = caps();
    const helmetCamera = cp.has('camera');
    const parts = Object.keys(S.part_names).sort().filter((k) => cp.has(k))
      .map((k) => (k === 'camera' && helmetCamera ? S.helmet_camera : S.part_names[k])).join(', ') || 'no controllable parts';
    const tools = Object.entries(S.tools).filter(([, t]) => !t.cap || cp.has(t.cap))
      .map(([name, t]) => ({ type: 'function', function: { name, description: t.description, parameters: t.parameters } }));
    const system = S.system_prompt.replace('{name}', S.name).replace('{parts}', parts);
    const zh = ZH.test(text);
    const added = [{ role: 'user', content: text }];
    try {
      for (let round = 0; round < 4; round++) {
        const messages = [{ role: 'system', content: system }, ...J.history.slice(-24),
                          { role: 'system', content: liveStatus(cp) }, ...added];
        const split = new Splitter(speak);
        const { content, calls } = await llm(messages, tools, (t) => split.push(t));
        split.end();
        if (!calls.length) {
          added.push({ role: 'assistant', content });
          break;
        }
        const ids = calls.map((x, i) => x.id || `call_${round}_${i}`);
        added.push({ role: 'assistant', content: content || null, tool_calls: calls.map((x, i) => ({
          id: ids[i], type: 'function', function: { name: x.name, arguments: x.arguments || '{}' } })) });
        const parsed = calls.map((x) => { try { return JSON.parse(x.arguments || '{}') || {}; } catch { return {}; } });
        const acks = calls.map((x, i) => (S.action_tools.includes(x.name) ? ackOne(x.name, parsed[i], zh) : null));
        const allActions = acks.every(Boolean);
        if (allActions && !content.trim()) [...new Set(acks)].forEach((a) => speak(a));
        const results = await Promise.all(calls.map((x, i) => run(S, x.name, parsed[i])));
        results.forEach((r, i) => added.push({ role: 'tool', tool_call_id: ids[i], content: JSON.stringify(r) }));
        note(`tools: ${calls.map((x, i) => `${x.name} ${results[i].ok ? 'ok' : results[i].error}`).join(', ')}`);
        if (calls.some((x) => x.name === 'look') && results.every((r) => r.ok)) break;     // its answer was said
        if (allActions && results.every((r) => r.ok)) break;    // the ack was the reply (as turn.py)
      }
    } catch (e) {
      note(`llm: ${e.message || e}`);
      await speak(zh ? '抱歉，我这边出了点问题。' : 'Sorry, something went wrong on my end.');
    }
    // Remembered: the words and what was said back (the tool rounds are not kept, as in turn.py).
    J.history.push(added[0], { role: 'assistant', content: said.join(' ') || '(done)' });
    if (J.history.length > 40) J.history = J.history.slice(-24);
    await speaking;
    send(c, { type: 'audio_end' });
    phase('idle');
  }
})();
