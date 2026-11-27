// The simulator page: wires the badges (firmware in WebAssembly), audio and the 3D helmet together.
// The left badge is the firmware end to end: its screen and pad, voice.c and jv_client.c (Jarvis
// discovery, handshake, turns, acks, reconnects), the visor link and the side lighting. The page
// plays the network, radio, microphone and speaker, and the helmet mainboard: a second Jarvis
// node (client.js) with the crown turret and its camera, as the real mainboard will be.
// SPDX-License-Identifier: Apache-2.0

import { Audio } from './audio.js';
import { loadBadges, LINK, PHASE } from './badges.js';
import { JarvisClient } from './client.js';
import { decodeModel, encodeModel, partsFromPreviewHtml } from './model.js';
import { loadTurret } from './turret.js';
import { CAM_H, CAM_W, HelmetView } from './view3d.js';

const $ = (id) => document.getElementById(id);
const audio = new Audio();
const view = new HelmetView($('stage'));
window.__view = view;          // camera control for tests and the film recorder
const sim = {
  link: LINK.FINDING, detail: '', phase: 'idle', heard: '', talking: false, mood: '',
  mainboard: 'connecting', pose: { yaw: 0, pitch: 0, roll: 0 }, stream: false,
  turretAttached: true, turret: null,
  base: { yaw: 0, pitch: 0, roll: 0 }, anim: null,
};
// Head motion: the sliders' pose plus a nod (2 Hz, ±15° pitch) or a shake (2.5 Hz, ±20° yaw).
function headPose(now) {
  const p = { ...sim.base };
  const a = sim.anim;
  if (a) {
    const t = (now - a.t0) / 1000;
    if (t > a.secs) sim.anim = null;
    else if (a.kind === 'nod') p.pitch += 15 * Math.sin(2 * Math.PI * 2 * t);
    else p.yaw += 20 * Math.sin(2 * Math.PI * 2.5 * t);
  }
  return p;
}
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

// ---------- the mainboard's commands and acks ----------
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
function fatal(msg) {
  $('linkDot').className = 'dot bad';
  $('linkText').textContent = msg;
  throw new Error(msg);
}
const [lb, rb, tb] = await Promise.all(['left.wasm', 'right.wasm', 'turret.wasm'].map((f) => fetch(f).then((r) => {
  if (!r.ok) fatal(`cannot load ${f} (${r.status})`);
  return r.arrayBuffer();
})));
const wsBase = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}`;
// The simulator's device key: the badge keeps it as it would in NVS (jv_key_load). Revoked on the
// admin page, the server makes a new one the next time it is asked (after the wearer re-pairs).
async function simKey() {
  const r = await fetch('/api/sim-key', { cache: 'no-store' });
  if (!r.ok) throw new Error(`sim key: ${r.status}`);
  return r.json();
}
const badges = await loadBadges(lb, rb, {
  log: (side, text) => log(`${side} ${text}`),
  wsUrl: (path) => wsBase + path,
  port: () => +location.port || (location.protocol === 'https:' ? 443 : 80),
  getKey: async () => { const k = await simKey(); return `${k.device}:${k.key}`; },
  audio: (pcm) => audio.play(pcm),
  flush: () => audio.flush(),
  speaker: () => (audio.playing() ? audio.speakerLevel() : -1),
  tap: (text) => { try { onBadgeMessage(JSON.parse(text)); } catch { /* not JSON */ } },
  tapOut: (text) => {
    let m;
    try { m = JSON.parse(text); } catch { return; }
    if (Array.isArray(m?.caps)) sim.badgeCaps = m.caps;
    if (m?.type === 'hello') log(`L hello: node ${m.node}, fw ${m.fw}, device ${m.device}`);
    if (m?.type === 'ack') log(`L ack ${m.id}: ${m.ok ? 'ok' : m.error}`);
  },
}, performance.now());
badges.receiverPower(true);

// ---------- the crown turret (the page plays the mainboard it hangs off) ----------
const turret = await loadTurret(tb, (tag, ok, error) => {
  sim.turret = turret.state();              // the pose first, so Jarvis knows it when the ack comes
  client.setState('turret', sim.turret);
  ack(tag, ok, ok ? JSON.stringify(sim.turret) : '', error);
}, performance.now());
turret.attach(true);

// What the mainboard offers Jarvis: the turret and its camera, while attached (the badge reports
// its own caps: face, battery, and visor once the receiver answers).
function allCaps() {
  const caps = [];
  if (sim.turretAttached) caps.push('turret');
  if (sim.turretAttached && view.hasTurret) caps.push('camera');     // pictures need the 3D model
  return caps;
}
function pushCaps() { client.setCaps(JSON.stringify(allCaps())); }

// ---------- the mainboard's Jarvis connection ----------
const client = new JarvisClient({
  url: `${wsBase}/helmet`,
  node: 'mainboard', fw: 'sim-mainboard-0.1', caps: allCaps(),
  getKey: simKey,
  on: {
    link: (state, detail) => {
      if (state !== sim.mainboard) log(`M mainboard ${state}${detail ? `: ${detail}` : ''}`);
      sim.mainboard = state;
    },
    welcome: (m) => log(`M welcome: session ${m.session}, tools ${m.tools.join(', ')}`),
    closed: () => { pending.clear(); },
    audio: (pcm) => audio.play(pcm),
    message: onMessage,
  },
});

// The chat log: what Jarvis says to either node (the badge's messages are read along, the
// firmware handles them).
let replyEl = null;
function onChat(m) {
  switch (m.type) {
    case 'status':
      if (m.phase === 'idle') replyEl = null;
      break;
    case 'transcript':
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
    case 'cmd':
      log(`J cmd ${m.id} → ${m.node}: ${m.name} ${JSON.stringify(m.args || {})}`);
      break;
    default:
      break;
  }
}
function onBadgeMessage(m) {
  if (m?.type === 'error' && String(m.message).startsWith('replaced')) { replaced(); return; }
  if (m?.type === 'cmd') m.node = 'badge';
  onChat(m);
}

// The simulator is one helmet to Jarvis ("sim"), and a node can be connected once: opened in
// another tab or browser, that one takes over and this page lets go (it does not fight back).
function replaced() {
  if (sim.replaced) return;
  sim.replaced = true;
  badges.sockets.frozen = true;
  badges.sockets.closeAll();
  client.stop();
  audio.flush();
  $('takenOver').classList.add('show');
  log('this simulator was opened somewhere else: it took over the connection to Jarvis');
}
$('takeBack').addEventListener('click', () => location.reload());

// The mainboard's commands: the turret (common/turret_ctl in WebAssembly) and its camera.
function onMessage(m) {
  if (m.type === 'error' && String(m.message).startsWith('replaced')) { replaced(); return; }
  if (m.type !== 'cmd') { onChat(m); return; }
  onChat({ ...m, node: 'mainboard' });
  const tag = nextTag++;
  pending.set(tag, { id: m.id, conn: client.conn });
  if (m.name === 'turret_aim' || m.name === 'turret_home') {
    const yaw = Number(m.args?.yaw), pitch = Number(m.args?.pitch);
    const err = m.name === 'turret_home' ? turret.home(tag)
      : Number.isFinite(yaw) && Number.isFinite(pitch) ? turret.aim(tag, yaw, pitch) : 'turret_aim needs yaw and pitch';
    if (err) ack(tag, false, '', err);
    else $('tTrack').checked = false;                  // a command ends tracking
  } else if (m.name === 'camera_snap') {
    if (!sim.turretAttached || !view.hasTurret) {
      ack(tag, false, '', sim.turretAttached ? 'no camera: the helmet model has no turret' : 'no camera: the turret is not attached');
    } else {
      turret.cameraUsed();
      frame(true);                                     // the pose as of now, then the picture
      ack(tag, true, JSON.stringify({ jpg: view.snapshot(), w: CAM_W, h: CAM_H }), '');
      log('T camera: picture for Jarvis');
    }
  } else {
    ack(tag, false, '', `${m.name} is not available on the mainboard`);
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
// The badge's codec streams the microphone all the time (jv_client keeps 3 s and sends from
// 300 ms before the press), so the page opens it at the first touch and leaves it on.
audio.onFrame = (pcm) => badges.mic(pcm);
async function micOn() {
  try {
    await audio.openMic();            // the first time, Chrome asks for the microphone
    audio.listen(true);
  } catch (e) {
    if (!sim.micError) say('sys', `microphone: ${e.message}`);
    sim.micError = e.message;
  }
}

$('text').addEventListener('keydown', async (e) => {
  if (e.key !== 'Enter' || !e.target.value.trim()) return;
  await audio.ensure();
  audio.flush();
  const text = e.target.value.trim();
  e.target.value = '';
  if (!client.send('text', { text })) say('sys', 'the mainboard is not connected to Jarvis');
});

// The talk button and Space press the badge's own pad, so the firmware decides.
function padDown(down) {
  badges.left.pointer(180, 150, down);
  $('talkBtn').classList.toggle('held', down);
}
$('talkBtn').addEventListener('pointerdown', (e) => { e.target.setPointerCapture(e.pointerId); micOn(); padDown(true); });
$('talkBtn').addEventListener('pointerup', () => padDown(false));
$('talkBtn').addEventListener('pointercancel', () => padDown(false));
let spaceHeld = false;
addEventListener('keydown', (e) => {
  if (e.code !== 'Space' || e.repeat || e.target.tagName === 'INPUT') return;
  e.preventDefault();
  spaceHeld = true;
  micOn();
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
  c.addEventListener('pointerdown', (e) => { c.setPointerCapture(e.pointerId); micOn(); badge.pointer(...at(e), true); });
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
$('nod').addEventListener('click', () => { sim.anim = { kind: 'nod', t0: performance.now(), secs: 1 }; });
$('shake').addEventListener('click', () => { sim.anim = { kind: 'shake', t0: performance.now(), secs: 1.2 }; });
for (const k of ['yaw', 'pitch']) {
  $(k).addEventListener('input', (e) => {
    sim.base[k] = +e.target.value;
    $(`${k}Out`).textContent = `${e.target.value}°`;
  });
}

$('tAttached').addEventListener('change', (e) => {
  sim.turretAttached = e.target.checked;
  turret.attach(sim.turretAttached);
  view.setTurretAttached(sim.turretAttached);
  if (!sim.turretAttached) $('tTrack').checked = false;
  pushCaps();
  client.setState('turret', sim.turretAttached ? turret.state() : null);
  log(`T turret ${sim.turretAttached ? 'attached' : 'came off (magnetic mount)'}`);
});
$('tTrack').addEventListener('change', (e) => {
  turret.track(e.target.checked);
  log(`T tracking ${e.target.checked ? 'on' : 'off'}`);
});
$('tHome').addEventListener('click', () => { $('tTrack').checked = false; turret.home(0); });
// Aim by hand (yaw: + to the wearer's right; pitch: + up), through the same controller as Jarvis.
for (const id of ['tYaw', 'tPitch']) {
  $(id).addEventListener('input', () => {
    $('tTrack').checked = false;
    const err = turret.aim(0, +$('tYaw').value, +$('tPitch').value);
    if (err) log(`T ${err}`);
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
  pushCaps();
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

// ---------- the loop ----------
const imgs = { left: new ImageData(360, 360), right: new ImageData(360, 360) };
const ctxs = { left: $('left').getContext('2d'), right: $('right').getContext('2d') };
let lastPanel = 0, lastTravel = 0, lastDetect = 0, lastBox = null;
const detections = [];        // detections waiting out the detector's latency
const DETECT_MS = 166, DETECT_LATENCY = 120;       // ESP32-S3 detector: about 6 a second

// The camera's detector, simulated: every DETECT_MS, if the moving target is in the picture, its
// bearing (with the pose the picture was taken at) reaches the controller DETECT_LATENCY later.
function detect(now) {
  const mode = turret.mode();
  if (mode !== 'tracking' && mode !== 'target lost') { lastBox = null; sim.trackErr = null; return; }
  const truth = view.bearing(view.room.where(view.room.targets[1]));   // where it really is now
  sim.trackErr = truth.inView ? Math.hypot(truth.yaw, truth.pitch) : null;
  if (now - lastDetect >= DETECT_MS) {
    lastDetect = now;
    const target = view.room.targets[1];
    const b = view.bearing(view.room.where(target));
    if (b.inView && b.dist > 300) {
      detections.push({ due: now + DETECT_LATENCY, taken: now, b, pose: turret.pose(), head: { ...sim.pose } });
      const r = view.bearing(view.room.where(target).add(new THREE.Vector3(target.r, 0, 0)));
      lastBox = { x: b.x, y: b.y, r: Math.max(6, Math.hypot(r.x - b.x, r.y - b.y)), at: now };
    } else if (lastBox && now - lastBox.at > 400) {
      lastBox = null;
    }
  }
  while (detections.length && detections[0].due <= now) {
    const d = detections.shift();
    turret.detection(d.b, d.pose, d.head, d.taken);
  }
}

function drawInset(light) {
  const c = $('tbox'), g = c.getContext('2d');
  g.clearRect(0, 0, c.width, c.height);
  const sx = c.width / CAM_W, sy = c.height / CAM_H;
  g.strokeStyle = 'rgba(255,255,255,.5)';
  g.lineWidth = 1;
  g.beginPath();
  g.moveTo(c.width / 2 - 8, c.height / 2); g.lineTo(c.width / 2 + 8, c.height / 2);
  g.moveTo(c.width / 2, c.height / 2 - 8); g.lineTo(c.width / 2, c.height / 2 + 8);
  g.stroke();
  if (lastBox) {
    g.strokeStyle = '#3ee08f';
    g.lineWidth = 1.5;
    const r = lastBox.r * 1.25;
    g.strokeRect(lastBox.x * sx - r * sx, lastBox.y * sy - r * sy, 2 * r * sx, 2 * r * sy);
    g.fillStyle = '#3ee08f';
    g.font = '10px ui-monospace, monospace';
    g.fillText('target', lastBox.x * sx - r * sx, lastBox.y * sy - r * sy - 3);
  }
  $('trec').classList.toggle('on', light);
}

const PHASE_NAME = Object.fromEntries(Object.entries(PHASE).map(([k, v]) => [v, k]));
const LINK_NAME = Object.fromEntries(Object.entries(LINK).map(([k, v]) => [v, k.toLowerCase()]));
function showLink(v) {
  const state = LINK_NAME[v.link];
  $('linkDot').className = `dot ${v.link === LINK.ONLINE ? 'ok' : v.link === LINK.OFFLINE ? 'bad' : 'warn'}`;
  $('linkText').textContent = v.link === LINK.ONLINE ? `Jarvis online · ${v.detail}`
    : v.link === LINK.PAIRING ? `pairing: approve code ${v.detail} on the admin page`
      : `${state}${v.detail ? `: ${v.detail}` : ''}`;
  log(`L link ${state}${v.detail ? ` ${v.detail}` : ''}`);
}
// What Jarvis has from each node: the badge's caps (its firmware) and the mainboard's.
function caps() {
  const out = {};
  for (const c of sim.badgeCaps || []) out[c] = 'badge';
  if (client.online) for (const c of allCaps()) out[c] = 'mainboard';
  return out;
}
const GESTURES = ['', 'nod', 'shake', 'recenter'];
let gestureCount = 0;
function frame(once = false) {
  const now = performance.now();
  sim.pose = headPose(now);
  const v = badges.voice();
  if (v.link !== sim.link || v.detail !== sim.detail) showLink(v);
  Object.assign(sim, { link: v.link, detail: v.detail, heard: v.heard, mood: v.mood,
    phase: PHASE_NAME[v.phase], talking: v.phase === PHASE.listening });
  badges.pose(sim.pose.yaw, sim.pose.pitch, sim.pose.roll, sim.stream);
  const changed = badges.step(now);
  for (const side of ['left', 'right']) {
    if (!changed[side]) continue;
    badges[side].paint(imgs[side].data);
    ctxs[side].putImageData(imgs[side], 0, 0);
    view.screen(side, imgs[side]);
  }
  const travel = badges.receiverTravel();
  const visorMoving = Math.abs(travel - lastTravel) > 1e-5;
  lastTravel = travel;
  view.room.update(now);
  if (turret.step(now, sim.pose, visorMoving)) {
    sim.turret = turret.state();
    client.setState('turret', sim.turret);
  }
  const tp = turret.pose(), light = turret.light();
  view.pose(travel, sim.pose, { yaw: tp.yaw, pitch: tp.pitch, light });
  if (once) return;
  detect(now);
  const tc = $('tcam'), stage = $('stage');
  const showInset = view.loaded && sim.turretAttached && view.hasTurret;
  tc.classList.toggle('show', showInset);
  view.render(showInset ? { x: tc.offsetLeft, y: tc.offsetTop, w: tc.offsetWidth, h: tc.offsetHeight } : null);
  if (showInset) drawInset(light);
  if (now - lastPanel > 120) {
    const tm = turret.mode();
    $('tPose').textContent = sim.turretAttached ? `${tp.yaw.toFixed(1)}° / ${tp.pitch.toFixed(1)}°` : '—';
    for (const [id, v] of [['tYaw', tp.yaw], ['tPitch', tp.pitch]]) {
      if (document.activeElement !== $(id)) $(id).value = Math.round(v);
      $(`${id}Out`).textContent = `${Math.round(+$(id).value)}°`;
    }
    $('tMode').textContent = tm + (turret.held() ? ' (waiting for the visor)' : '');
    $('tLight').textContent = light ? 'on (camera in use)' : 'off';
    $('tcap').textContent = `yaw ${tp.yaw.toFixed(0)}°  pitch ${tp.pitch.toFixed(0)}°  ${tm}`;
    sim.turretMode = tm;
    sim.turretPose = tp;
    lastPanel = now;
    const vs = badges.visorState();
    const g = badges.glow();
    $('travel').style.width = `${(travel * 100).toFixed(0)}%`;
    $('travelText').textContent = travel <= 0.001 ? 'closed' : travel >= 0.999 ? 'open' : `${Math.round(travel * (view.open || 100))}°`;
    $('fPhase').textContent = sim.phase;
    $('fVisor').textContent = vs;
    $('fCaps').textContent = Object.keys(caps()).join(', ') || '—';
    $('fGlowL').textContent = `${g.left}/255`;
    $('fGlowR').textContent = `${g.right}/255`;
    $('fChan').textContent = g.rightChannel;
    $('fStream').textContent = sim.stream ? 'streaming' : 'advertising';
    const fu = badges.fused();
    $('fFused').textContent = `${fu.yaw.toFixed(1)}° / ${fu.pitch.toFixed(1)}°`;
    if (fu.gestures !== gestureCount) {
      gestureCount = fu.gestures;
      $('fGesture').textContent = GESTURES[fu.gesture] || '—';
      log(`R gesture: ${GESTURES[fu.gesture]} (the badge's own detector)`);
      sim.lastGesture = GESTURES[fu.gesture];
    }
    const ch = badges.receiverChannel();
    $('rxChan').textContent = ch ? `ch ${ch}` : 'off';
    sim.visor = vs;
    sim.travel = travel;
  }
  requestAnimationFrame(() => frame());
}

sim.turret = turret.state();
client.setState('turret', sim.turret);
client.start();
loadModel();
requestAnimationFrame(() => frame());
