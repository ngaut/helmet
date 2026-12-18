// Microphone up and Jarvis's voice down, in the protocol's pcm16 format: 16 kHz mono, 20 ms frames.
// One AudioContext at 16 kHz does the resampling both ways.
// SPDX-License-Identifier: Apache-2.0

const WORKLET = `
class Mic extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Int16Array(320); this.n = 0; this.on = false;
    this.port.onmessage = (e) => { this.on = e.data; this.n = 0; }; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch || !this.on) return true;
    let peak = 0;
    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i]));
      peak = Math.max(peak, Math.abs(s));
      this.buf[this.n++] = s < 0 ? s * 32768 : s * 32767;
      if (this.n === 320) { this.port.postMessage({ pcm: this.buf.slice(), peak }); this.n = 0; peak = 0; }
    }
    return true;
  }
}
registerProcessor('mic', Mic);`;

export class Audio {
  constructor() {
    this.ctx = null;
    this.mic = null;
    this.sources = [];
    this.next = 0;
    this.levels = [];       // [time, level 0-100] of what is scheduled
    this.onFrame = null;
    this.micLevel = 0;
  }

  async ensure() {
    if (this.ctx) {
      if (this.ctx.state === 'suspended') await this.ctx.resume();
      return;
    }
    this.ctx = new AudioContext({ sampleRate: 16000 });
    const url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }));
    await this.ctx.audioWorklet.addModule(url);
  }

  async openMic() {
    await this.ensure();
    if (this.mic) return;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    const src = this.ctx.createMediaStreamSource(stream);
    const node = new AudioWorkletNode(this.ctx, 'mic');
    node.port.onmessage = (e) => {
      this.micLevel = Math.round(e.data.peak * 100);
      this.onFrame?.(e.data.pcm);
    };
    src.connect(node);
    this.mic = { stream, node };
  }

  listen(on) {
    this.mic?.node.port.postMessage(!!on);
    if (!on) this.micLevel = 0;
  }

  play(int16) {
    if (!int16.length) return;
    if (!this.ctx) {                    // no sound yet (no click on the page): keep the badge's pace
      const now = performance.now() / 1000;
      this.idleNext = Math.max(this.idleNext || 0, now) + int16.length / 16000;
      return;
    }
    const f = new Float32Array(int16.length);
    let sum = 0;
    for (let i = 0; i < int16.length; i++) {
      f[i] = int16[i] / 32768;
      sum += f[i] * f[i];
    }
    const buf = this.ctx.createBuffer(1, f.length, 16000);
    buf.copyToChannel(f, 0);
    const node = this.ctx.createBufferSource();
    node.buffer = buf;
    node.connect(this.ctx.destination);
    const t = Math.max(this.next, this.ctx.currentTime + 0.05);
    node.start(t);
    this.next = t + buf.duration;
    this.sources.push(node);
    node.onended = () => { this.sources = this.sources.filter((s) => s !== node); };
    this.levels.push([t, Math.min(100, Math.round(Math.sqrt(sum / f.length) * 400))]);
    if (this.levels.length > 400) this.levels.splice(0, 200);
  }

  flush() {
    for (const s of this.sources) {
      try { s.stop(); } catch { /* already stopped */ }
    }
    this.sources = [];
    this.levels = [];
    this.next = 0;
    this.idleNext = 0;
  }

  playing() { return !!this.ctx && this.ctx.currentTime < this.next; }

  // Samples queued ahead of the speaker (the badge keeps this short while an app's sounds play).
  queued() {
    const ahead = this.ctx ? this.next - this.ctx.currentTime : (this.idleNext || 0) - performance.now() / 1000;
    return Math.max(0, Math.round(ahead * 16000));
  }

  speakerLevel() {
    if (!this.ctx) return 0;
    const now = this.ctx.currentTime;
    if (now > this.next) return 0;
    let lvl = 0;
    for (const [t, l] of this.levels) if (t <= now) lvl = l;
    return lvl;
  }
}
