// The left badge's Jarvis client, in the page: the same protocol and handshake as the firmware's
// jv_client.c (protocol/PROTOCOL.md). HMAC-SHA256 through WebCrypto; the key never goes on the
// wire. Reconnects by itself; state and caps are sent again after every welcome.
// SPDX-License-Identifier: Apache-2.0

const enc = new TextEncoder();
const hex = (buf) => [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');

function nonce() {
  const a = new Uint8Array(16);
  crypto.getRandomValues(a);
  return hex(a);
}

async function hmac(key, msg) {
  const k = await crypto.subtle.importKey('raw', enc.encode(key), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return hex(await crypto.subtle.sign('HMAC', k, enc.encode(msg)));
}

function sameHex(a, b) {            // constant time
  if (typeof a !== 'string' || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export class JarvisClient {
  // opts: url, node, fw, getKey() -> {device, key}, caps (array), on: {link(state, detail),
  // message(m), audio(pcmInt16), welcome(m)}
  constructor(opts) {
    this.o = opts;
    this.caps = opts.caps.slice();
    this.state = {};
    this.ws = null;
    this.online = false;
    this.conn = 0;            // numbers connections: an ack for a command of an earlier one is dropped
    this.retry = 500;
    this.stopped = false;
  }

  start() {
    this.stopped = false;
    this._connect();
  }

  stop() {
    this.stopped = true;
    this.ws?.close();
  }

  _link(state, detail = '') {
    this.o.on.link?.(state, detail);
  }

  async _connect() {
    if (this.stopped) return;
    this._link('connecting', 'Jarvis');
    let cred;
    try {
      cred = await this.o.getKey();
    } catch (e) {
      this._link('offline', String(e.message || e));
      return this._later();
    }
    const ws = new WebSocket(this.o.url);
    ws.binaryType = 'arraybuffer';
    this.ws = ws;
    const cnonce = nonce();
    let stage = 'hello';
    ws.onopen = () => {
      ws.send(JSON.stringify({ v: 1, type: 'hello', node: this.o.node, fw: this.o.fw, caps: this.caps,
        device: cred.device, cnonce, codec: 'pcm16' }));
    };
    ws.onmessage = async (ev) => {
      if (typeof ev.data !== 'string') {
        const b = new Uint8Array(ev.data);
        if (stage === 'online' && b[0] === 0x02 && b.length > 1) {
          this.o.on.audio?.(new Int16Array(ev.data.slice(1)));
        }
        return;
      }
      let m;
      try { m = JSON.parse(ev.data); } catch { return; }
      if (!m || typeof m !== 'object') return;
      if (stage === 'hello') {
        if (m.type === 'challenge') {
          const want = await hmac(cred.key, `jarvis-server:${cnonce}:${m.snonce}`);
          if (!sameHex(m.proof, want)) {           // not our Jarvis: say nothing more
            stage = 'refused';
            this._link('offline', 'server failed its proof');
            ws.close();
            return;
          }
          stage = 'auth';
          ws.send(JSON.stringify({ v: 1, type: 'auth', mac: await hmac(cred.key, `jarvis-client:${m.snonce}:${cnonce}`) }));
        } else if (m.type === 'error') {
          this._link('offline', m.message || 'refused');
          if (m.message === 'unknown device') this.o.on.unknown?.();
        }
        return;
      }
      if (stage === 'auth') {
        if (m.type === 'welcome') {
          stage = 'online';
          this.online = true;
          this.conn++;
          this.retry = 500;
          this._link('online', location.host);
          this.send('state', { caps: this.caps, ...this.state });
          this.o.on.welcome?.(m);
        } else if (m.type === 'error') {
          this._link('offline', m.message || 'refused');
        }
        return;
      }
      if (stage === 'online') this.o.on.message?.(m);
    };
    ws.onclose = () => {
      const was = this.online;
      this.online = false;
      if (this.ws === ws) this.ws = null;
      if (was) this.o.on.closed?.();
      if (stage !== 'refused') this._link('offline', was ? 'connection lost' : 'cannot reach Jarvis');
      this._later();
    };
  }

  _later() {
    if (this.stopped) return;
    setTimeout(() => this._connect(), this.retry);
    this.retry = Math.min(this.retry * 2, 8000);
  }

  send(type, fields = {}) {
    if (!this.online || !this.ws) return false;
    this.ws.send(JSON.stringify({ v: 1, type, ...fields }));
    return true;
  }

  sendAudio(int16) {
    if (!this.online || !this.ws) return;
    const out = new Uint8Array(1 + int16.byteLength);
    out[0] = 0x01;
    out.set(new Uint8Array(int16.buffer, int16.byteOffset, int16.byteLength), 1);
    this.ws.send(out);
  }

  setCaps(capsJson) {
    try { this.caps = JSON.parse(capsJson); } catch { return; }
    this.send('state', { caps: this.caps });
  }

  setState(key, value) {
    this.state[key] = value;
    this.send('state', { [key]: value });
  }
}
