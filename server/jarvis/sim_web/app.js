// The simulator page: wires the badges (firmware in WebAssembly), the Jarvis client, audio and
// the 3D helmet together. Everything the badges decide (hold to talk, visor acks, caps, the side
// lighting) comes from the firmware code; the page only plays network, radio, microphone and speaker.
// SPDX-License-Identifier: Apache-2.0

import { Audio } from './audio.js';
import { loadBadges, LINK, PHASE } from './badges.js';
import { JarvisClient } from './client.js';
import { decodeModel, encodeModel, partsFromPreviewHtml } from './model.js';
import { HelmetView } from './view3d.js';

const $ = (id) => document.getElementById(id);
const audio = new Audio();
const view = new HelmetView($('stage'));
const sim = {
  link: LINK.CONNECTING, detail: 'Jarvis', phase: 'idle', heard: '', talking: false,
  caps: '["face","battery"]', pose: { yaw: 0, pitch: 0, roll: 0 }, stream: false,
};
window.__sim = sim;            // for tests and the film recorder

// ---------- log and chat ----------
const logEl = $('log');
function log(line) {
  const at = new Date().toTimeString().slice(0, 8);
  logEl.textContent += `${at} ${line}\n`;
  if (logEl.textContent.length > 20000) logEl.textContent = logEl.textContent.slice(-15000);
  logEl.scrollTop = logEl.scrollHeight;
}
function say(kind, text) {
  const d = document.createElement('div');
  d.className = `msg ${kind}`;
  d.textContent = text;
  $('chat').appendChild(d);
  $('chat').scrollTop = $('chat').scrollHeight;
  return d;
}

// ---------- commands and acks ----------
let nextTag = 1;
const pending = new Map();       // tag -> {id, conn}
function ack(tag, ok, result, error) {
  const p = pending.get(tag);
  pending.delete(tag);
  if (!p || p.conn !== client.conn) return;       // for an earlier connection: that command is gone
  const m = { id: p.id, ok };
  if (ok) m.result = result ? JSON.parse(result) : {};
  else m.error = error || 'failed';
  client.send('ack', m);
}

// ---------- the badges ----------
const [lb, rb] = await Promise.all(['left.wasm', 'right.wasm'].map((f) => fetch(f).then((r) => r.arrayBuffer())));
const badges = await loadBadges(lb, rb, {
  log: (side, text) => log(`${side} ${text}`),
  talk: (down) => talk(down),
  forget: () => log('L (forget pairing: the simulator keeps its key; revoke it on the admin page)'),
  battery: (p) => client.setState('battery', p),
  ack,
  caps: (c) => { sim.caps = c; client.setCaps(c); },
  state: (k, v) => client.setState(k, JSON.parse(v)),
}, performance.now());
badges.receiverPower(true);

// ---------- Jarvis ----------
const client = new JarvisClient({
  url: `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/helmet`,
  node: 'web-sim', fw: 'sim-0.1', caps: ['face', 'battery'],
  getKey: async () => {
    const r = await fetch('/api/sim-key', { cache: 'no-store' });
    if (!r.ok) throw new Error(`sim key: ${r.status}`);
    return r.json();
  },
  on: {
    link: (state, detail) => {
      sim.link = { connecting: LINK.CONNECTING, online: LINK.ONLINE, offline: LINK.OFFLINE }[state];
      sim.detail = detail;
      $('linkDot').className = `dot ${state === 'online' ? 'ok' : state === 'connecting' ? 'warn' : 'bad'}`;
      $('linkText').textContent = state === 'online' ? `Jarvis online · ${detail}` : `${state}: ${detail}`;
    },
    welcome: (m) => {
      badges.reconnected();
      log(`J welcome: session ${m.session}, tools ${m.tools.join(', ')}`);
    },
    closed: () => { pending.clear(); sim.phase = 'idle'; audio.flush(); },
    audio: (pcm) => audio.play(pcm),
    message: onMessage,
  },
});

let replyEl = null, turnStart = 0;
function onMessage(m) {
  switch (m.type) {
    case 'status':
      sim.phase = m.phase;
      if (m.phase === 'idle') replyEl = null;
      break;
    case 'transcript':
      sim.heard = m.text || '';
      say('you', m.text || '…');
      break;
    case 'reply':
      if (!replyEl) replyEl = say('ai', m.text);
      else replyEl.textContent += ` ${m.text}`;
      break;
    case 'audio_flush':
      audio.flush();
      break;
    case 'metrics':
      showMetrics(m);
      break;
    case 'error':
      say('sys', `error: ${m.message}`);
      break;
    case 'face':
      badges.mood(m.mood || '');
      break;
    case 'cmd': {
      const tag = nextTag++;
      pending.set(tag, { id: m.id, conn: client.conn });
      const args = JSON.stringify(m.args || {});
      log(`J cmd ${m.id}: ${m.name} ${args}`);
      if (m.name === 'badge_face') {
        badges.mood(String(m.args?.mood || ''));
        ack(tag, true, JSON.stringify({ mood: m.args?.mood }), '');
      } else if (!badges.command(tag, m.name, args)) {
        ack(tag, false, '', `${m.name} is not available on this badge`);
      }
      break;
    }
    default:
      break;
  }
}

function showMetrics(m) {
  const names = { asr_ms: 'speech→text', llm_first_ms: 'first token', first_sentence_ms: 'first sentence',
    first_audio_ms: 'first audio', total_ms: 'turn' };
  $('metrics').replaceChildren(...Object.entries(names).filter(([k]) => m[k] != null).map(([k, label]) => {
    const c = document.createElement('span');
    c.className = 'chip';
    c.innerHTML = `${label} <b>${(m[k] / 1000).toFixed(2)} s</b>`;
    return c;
  }));
}

// ---------- talking ----------
audio.onFrame = (pcm) => { if (sim.talking) client.sendAudio(pcm); };
async function talk(down) {
  if (down) {
    if (!client.online) { say('sys', 'Jarvis is not connected'); return; }
    try {
      await audio.openMic();
    } catch (e) {
      say('sys', `microphone: ${e.message}`);
      return;
    }
    audio.flush();
    sim.talking = true;
    sim.heard = '';
    client.send('turn', { action: 'start' });
    audio.listen(true);
    turnStart = performance.now();
  } else if (sim.talking) {
    sim.talking = false;
    audio.listen(false);
    client.send('turn', { action: 'end' });
    if (performance.now() - turnStart < 250) say('sys', 'too short: hold while you speak');
  }
}

$('text').addEventListener('keydown', async (e) => {
  if (e.key !== 'Enter' || !e.target.value.trim()) return;
  await audio.ensure();
  audio.flush();
  const text = e.target.value.trim();
  e.target.value = '';
  sim.heard = text;                     // Jarvis echoes it back as the transcript
  client.send('text', { text });
});

// The talk button and Space press the badge's own pad, so the firmware decides.
function padDown(down) {
  badges.left.pointer(180, 150, down);
  $('talkBtn').classList.toggle('held', down);
}
$('talkBtn').addEventListener('pointerdown', (e) => { e.target.setPointerCapture(e.pointerId); audio.ensure(); padDown(true); });
$('talkBtn').addEventListener('pointerup', () => padDown(false));
$('talkBtn').addEventListener('pointercancel', () => padDown(false));
let spaceHeld = false;
addEventListener('keydown', (e) => {
  if (e.code !== 'Space' || e.repeat || e.target.tagName === 'INPUT') return;
  e.preventDefault();
  spaceHeld = true;
  audio.ensure();
  padDown(true);
});
addEventListener('keyup', (e) => {
  if (e.code !== 'Space' || !spaceHeld) return;
  spaceHeld = false;
  padDown(false);
});

// Touch on the badge screens: canvas pixels -> the panel's 360 x 360.
for (const [id, badge] of [['left', badges.left], ['right', badges.right]]) {
  const c = $(id);
  const at = (e) => {
    const r = c.getBoundingClientRect();
    return [(e.clientX - r.left) * 360 / r.width, (e.clientY - r.top) * 360 / r.height];
  };
  c.addEventListener('pointerdown', (e) => { c.setPointerCapture(e.pointerId); audio.ensure(); badge.pointer(...at(e), true); });
  c.addEventListener('pointermove', (e) => { if (e.buttons) badge.pointer(...at(e), true); });
  c.addEventListener('pointerup', (e) => badge.pointer(...at(e), false));
  c.addEventListener('pointercancel', (e) => badge.pointer(...at(e), false));
}

// ---------- hardware controls ----------
$('rxPower').addEventListener('change', (e) => {
  badges.receiverPower(e.target.checked);
  log(`receiver ${e.target.checked ? 'powered on' : 'powered off'}`);
});
$('battery').addEventListener('input', (e) => {
  badges.battery(+e.target.value);
  $('batteryOut').textContent = `${e.target.value}%`;
});
$('stream').addEventListener('change', (e) => { sim.stream = e.target.checked; });
for (const k of ['yaw', 'pitch']) {
  $(k).addEventListener('input', (e) => {
    sim.pose[k] = +e.target.value;
    $(`${k}Out`).textContent = `${e.target.value}°`;
  });
}

// ---------- the helmet model ----------
async function loadModel() {
  const r = await fetch('helmet_model.bin', { cache: 'no-store' });
  if (!r.ok) {
    $('drop').classList.add('show');
    return;
  }
  view.load(decodeModel(await r.arrayBuffer()));
  $('drop').classList.remove('show');
}

async function importFile(file) {
  $('dropNote').textContent = `Reading ${file.name}…`;
  try {
    let bin;
    if (/\.html?$/i.test(file.name)) bin = encodeModel(partsFromPreviewHtml(await file.text()));
    else bin = new Uint8Array(await file.arrayBuffer());
    decodeModel(bin.buffer.slice(bin.byteOffset, bin.byteOffset + bin.byteLength));
    const r = await fetch('/api/sim-model', { method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: bin });
    if (!r.ok) throw new Error((await r.json()).error);
    await loadModel();
    log(`helmet model imported (${(bin.length / 1e6).toFixed(1)} MB)`);
  } catch (e) {
    $('dropNote').textContent = `Could not use ${file.name}: ${e.message}`;
  }
}
const drop = $('drop');
drop.addEventListener('dragover', (e) => { e.preventDefault(); drop.classList.add('over'); });
drop.addEventListener('dragleave', () => drop.classList.remove('over'));
drop.addEventListener('drop', (e) => {
  e.preventDefault();
  drop.classList.remove('over');
  if (e.dataTransfer.files[0]) importFile(e.dataTransfer.files[0]);
});
drop.addEventListener('pointerdown', (e) => e.stopPropagation());
$('pick').addEventListener('change', (e) => e.target.files[0] && importFile(e.target.files[0]));

// The preview page can hand its parts over itself: opened as /sim/?import from the preview's
// own frame, this page says it is ready and takes one helmet_model.bin from that frame.
if (new URLSearchParams(location.search).has('import') && window.opener) {
  const trusted = (o) => /^https:\/\/([a-z0-9-]+\.)*(claudeusercontent\.com|claude\.ai)$/.test(o);
  addEventListener('message', async (e) => {
    if (!trusted(e.origin) || !(e.data?.helmetModel instanceof ArrayBuffer)) return;
    await importFile(new File([e.data.helmetModel], 'helmet_model.bin'));
    e.source.postMessage({ helmetModelStored: true }, e.origin);
  });
  window.opener.postMessage({ simReady: true }, '*');
}

// ---------- the loop ----------
const imgs = { left: new ImageData(360, 360), right: new ImageData(360, 360) };
const ctxs = { left: $('left').getContext('2d'), right: $('right').getContext('2d') };
let lastPanel = 0;
function frame() {
  const now = performance.now();
  const speaker = sim.phase === 'speaking' ? audio.speakerLevel() : sim.talking ? audio.micLevel : 0;
  badges.voice(sim.link, PHASE[sim.phase] ?? 0, speaker, sim.detail, sim.heard);
  badges.pose(sim.pose.yaw, sim.pose.pitch, sim.pose.roll, sim.stream);
  const changed = badges.step(now);
  for (const side of ['left', 'right']) {
    if (!changed[side]) continue;
    badges[side].paint(imgs[side].data);
    ctxs[side].putImageData(imgs[side], 0, 0);
    view.screen(side, imgs[side]);
  }
  const travel = badges.receiverTravel();
  view.render(travel, sim.pose);
  if (now - lastPanel > 120) {
    lastPanel = now;
    const vs = badges.visorState();
    const g = badges.glow();
    $('travel').style.width = `${(travel * 100).toFixed(0)}%`;
    $('travelText').textContent = travel <= 0.001 ? 'closed' : travel >= 0.999 ? 'open' : `${Math.round(travel * (view.open || 100))}°`;
    $('fPhase').textContent = sim.talking ? 'listening (mic)' : sim.phase;
    $('fVisor').textContent = vs;
    $('fCaps').textContent = (() => { try { return JSON.parse(sim.caps).join(', '); } catch { return sim.caps; } })();
    $('fGlowL').textContent = `${g.left}/255`;
    $('fGlowR').textContent = `${g.right}/255`;
    $('fChan').textContent = g.rightChannel;
    $('fStream').textContent = sim.stream ? 'streaming' : 'advertising';
    const ch = badges.receiverChannel();
    $('rxChan').textContent = ch ? `ch ${ch}` : 'off';
    sim.visor = vs;
    sim.travel = travel;
  }
  requestAnimationFrame(frame);
}

client.start();
loadModel();
requestAnimationFrame(frame);
