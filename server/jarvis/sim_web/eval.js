// Vision check: how well Jarvis names what the helmet's camera sees, in random rooms
// (scene.js random(seed)). For each thing in a room the turret is aimed at it by hand, then Jarvis
// is asked through the badge, as the wearer would; the answer is scored against the room's
// manifest (the kind of thing, its colour, a sign's words).
//   __eval.run([1, 2, 3])  -> {summary, results}; also kept in __eval.last
// Runs against whatever Jarvis the page is connected to: on the Mac, the real models.
// SPDX-License-Identifier: Apache-2.0

import { clock } from './clock.js';

const KIND = {
  mug: /\b(mug|cup)s?\b/, book: /\b(book|notebook|binder)s?\b/, bottle: /\bbottles?\b/, ball: /\b(ball|sphere)s?\b/,
  box: /\b(box|cube|block|crate)(es|s)?\b/, cone: /\bcones?\b/, plant: /\b(plant|bush|shrub|leaves|flowers?|pot)\b/,
  lamp: /\b(lamp|lampshade|lamp shade)s?\b/, sign: /\b(sign|card|text)\b/,
};
const COLOR = {
  red: /\b(red|crimson|scarlet)\b/, blue: /\b(blue|navy)\b/, green: /\bgreen\b/, yellow: /\b(yellow|gold(en)?)\b/,
  orange: /\borange\b/, purple: /\b(purple|violet|magenta|lilac)\b/, white: /\b(white|cream|off-white)\b/,
  black: /\b(black|dark)\b/,
};
const norm = (s) => String(s).toUpperCase().replace(/[^A-Z0-9]+/g, ' ').trim();

export function question(item) {
  return item.kind === 'sign'
    ? 'Read me the sign the turret camera is looking at.'
    : 'What is the turret camera looking at right now? Name the object and its colour, briefly.';
}

export function score(item, reply) {
  const r = String(reply).toLowerCase();
  if (item.kind === 'sign') {
    const ok = norm(reply).includes(norm(item.text));
    return { kind: ok, color: null, text: ok };
  }
  return { kind: KIND[item.kind].test(r), color: item.kind === 'cone' || item.kind === 'plant' ? null : COLOR[item.color].test(r), text: null };
}

export function installEval({ view, turret, badges, sim, log, snap }) {
  const replies = [];
  let idle = false;
  addEventListener('jarvis', (e) => {
    const m = e.detail;
    if (m.type === 'reply') replies.push(m.text);
    if (m.type === 'status') idle = m.phase === 'idle';
  });
  const wait = async (cond, ms) => {
    for (let t = 0; t < ms && !cond(); t += 100) await clock.sleep(100);
    return cond();
  };

  async function ask(text) {
    replies.length = 0;
    idle = false;
    const t0 = performance.now();
    badges.text(text);
    await wait(() => idle && replies.length > 0, 90000);
    return { reply: replies.join(' '), ms: Math.round(performance.now() - t0) };
  }

  async function run(seeds = [1, 2, 3]) {
    if (sim.realCamera) throw new Error('the vision check scores the 3D room: switch the camera back to the 3D view');
    const results = [];
    for (const seed of seeds) {
      const manifest = view.room.random(seed);
      log(`eval: room ${seed}, ${manifest.length} things`);
      for (const item of manifest) {
        const err = turret.aim(item.yaw, item.pitch);
        if (err) { results.push({ seed, ...item, error: err }); continue; }
        await wait(() => { const p = turret.pose(); return Math.abs(p.yaw - item.yaw) < 1 && Math.abs(p.pitch - item.pitch) < 1; }, 6000);
        await clock.sleep(400);
        await wait(() => sim.phase === 'idle', 30000);
        const { reply, ms } = await ask(question(item));
        const s = score(item, reply);
        results.push({ seed, ...item, question: question(item), reply, ms, ok: s });
        log(`eval: ${item.color} ${item.kind}${item.text ? ` "${item.text}"` : ''} -> ${reply.slice(0, 80)} [${s.kind ? 'kind ✓' : 'kind ✗'}${s.color === null ? '' : s.color ? ' colour ✓' : ' colour ✗'}]`);
      }
    }
    view.room.random(0);
    turret.home();
    const rate = (k) => {
      const xs = results.filter((r) => r.ok && r.ok[k] !== null && r.ok[k] !== undefined);
      return xs.length ? +(xs.filter((r) => r.ok[k]).length / xs.length).toFixed(3) : null;
    };
    const signs = results.filter((r) => r.kind === 'sign');
    const summary = {
      things: results.length, kind: rate('kind'), colour: rate('color'),
      sign_text: signs.length ? +(signs.filter((r) => r.ok && r.ok.text).length / signs.length).toFixed(3) : null,
      mean_ms: Math.round(results.reduce((a, r) => a + (r.ms || 0), 0) / Math.max(1, results.length)),
    };
    window.__eval.last = { summary, results };
    log(`eval: ${JSON.stringify(summary)}`);
    return window.__eval.last;
  }

  // The same rooms and aims, without asking Jarvis: [{seed, item, question, jpg (base64)}], for
  // testing vision models offline (server/jarvis/llm_ab.py).
  async function snapshots(seeds = [1, 2, 3]) {
    const out = [];
    for (const seed of seeds) {
      const manifest = view.room.random(seed);
      for (const item of manifest) {
        if (turret.aim(item.yaw, item.pitch)) continue;
        await wait(() => { const p = turret.pose(); return Math.abs(p.yaw - item.yaw) < 1 && Math.abs(p.pitch - item.pitch) < 1; }, 6000);
        await clock.sleep(400);
        out.push({ seed, item, question: question(item), jpg: snap() });
      }
    }
    view.room.random(0);
    turret.home();
    return out;
  }
  window.__eval = { run, snapshots, score, question, last: null };
}
