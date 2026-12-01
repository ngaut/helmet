// The web simulator on a virtual clock, with a scripted Jarvis: for the film (sim/studio/web) and
// for deterministic tests (tests/test_sim_virtual.py). Loaded before the page's own scripts:
//   - virtual time: setTimeout, requestAnimationFrame, performance.now and Date run on a clock the
//     caller advances (__virtual.frame / run), so a run does not depend on the machine's speed and
//     gives the same result every time;
//   - a scripted Jarvis in place of the WebSocket: it speaks the real protocol (handshake, status,
//     transcript, reply, cmd/ack, pcm16 audio; sim/web/jarvis_link.js, loaded first) with given
//     answers and timings, to the badge and turret firmware, which do everything else themselves.
// The page's own code is unchanged; clock.js sees __virtual and uses these timers.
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
