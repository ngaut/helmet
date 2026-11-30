// The virtual mode's stand-in for the page's audio.js (served in its place by the film and the
// deterministic tests, with sim/web/virtual.js): the badge's speaker on the virtual clock. Nothing is played; what would play, and when, is logged
// for the soundtrack, and the level the badge's face follows comes from the same samples.
// SPDX-License-Identifier: Apache-2.0

export class Audio {
  constructor() {
    this.next = 0;
    this.levels = [];
    this.onFrame = null;
    this.micLevel = 0;
    this.mic = true;
  }

  async ensure() {}
  async openMic() {}
  listen() {}

  play(int16) {
    const f = window.__film;
    const now = performance.now();
    if (!int16.length) return;
    let sum = 0;
    for (let i = 0; i < int16.length; i++) sum += (int16[i] / 32768) ** 2;
    const t = Math.max(this.next, now + 50);
    if (f.pendingLine) {                             // the first samples of a new sentence
      f.pendingLine.start = t;
      f.pendingLine = null;
    }
    this.next = t + (int16.length / 16);
    this.levels.push([t, Math.min(100, Math.round(Math.sqrt(sum / int16.length) * 400))]);
    if (this.levels.length > 400) this.levels.splice(0, 200);
    f.audioLog.push({ at: now, t, n: int16.length });
  }

  flush() {
    const now = performance.now();
    if (this.next > now) window.__film.audioLog.push({ flush: now });
    this.levels = [];
    this.next = 0;
  }

  playing() { return performance.now() < this.next; }

  queued() { return Math.max(0, Math.round((this.next - performance.now()) * 16)); }

  speakerLevel() {
    const now = performance.now();
    if (now > this.next) return 0;
    let lvl = 0;
    for (const [t, l] of this.levels) if (t <= now) lvl = l;
    return lvl;
  }
}
