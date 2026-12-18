// The firmware's clock in the page. Browsers slow a hidden tab's timers to once a second (and
// to once a minute after five minutes) and stop its animation frames, which would stall the
// firmware's waits and ticks. A dedicated worker's timer is not slowed, so a worker beats every
// 10 ms and the page runs the firmware's due timers on each beat, hidden or not; when the animation
// frames fall behind (the page is hidden, or drawing is slow), the beat also runs the firmware's
// frames without drawing (app.js).
// Under the film's or the tests' virtual clock (sim/web/virtual.js) the page's own timers are
// already virtual and deterministic: then this uses them and no worker.
// SPDX-License-Identifier: Apache-2.0

const timers = new Map();
let seq = 0;
const beats = [];
const virtual = !!globalThis.__virtual;

function run() {
  const now = performance.now();
  const due = [...timers].filter(([, t]) => t.at <= now).sort((a, b) => a[1].at - b[1].at || a[0] - b[0]);
  for (const [id, t] of due) {
    timers.delete(id);
    try { t.fn(); } catch (e) { console.error(e); }
  }
  for (const f of beats) f(now);
}

if (!virtual && typeof Worker !== 'undefined') {
  const src = 'setInterval(() => postMessage(0), 10);';
  const w = new Worker(URL.createObjectURL(new Blob([src], { type: 'text/javascript' })));
  w.onmessage = run;
}

export const clock = {
  // Call fn after ms (on the worker's beat; virtual: the page's own setTimeout).
  after(ms, fn) {
    if (virtual) return setTimeout(fn, ms);
    const id = ++seq;
    timers.set(id, { at: performance.now() + ms, fn });
    return id;
  },
  cancel(id) {
    if (virtual) clearTimeout(id);
    else timers.delete(id);
  },
  sleep(ms) { return new Promise((r) => clock.after(ms, r)); },
  // fn(now) on every beat (not under a virtual clock: there the page's frames do it).
  onBeat(fn) { beats.push(fn); },
};
