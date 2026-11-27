// The simulator page: wires the badges (firmware in WebAssembly), the Jarvis client, audio and
// the 3D helmet together. Everything the badges decide (hold to talk, visor acks, caps, the side
// lighting) comes from the firmware code; the page only plays network, radio, microphone and speaker.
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
  link: LINK.CONNECTING, detail: 'Jarvis', phase: 'idle', heard: '', talking: false,
  caps: '["face","battery"]', pose: { yaw: 0, pitch: 0, roll: 0 }, stream: false,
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
function fatal(msg) {
  $('linkDot').className = 'dot bad';
  $('linkText').textContent = msg;
  throw new Error(msg);
}
const [lb, rb, tb] = await Promise.all(['left.wasm', 'right.wasm', 'turret.wasm'].map((f) => fetch(f).then((r) => {
  if (!r.ok) fatal(`cannot load ${f} (${r.status})`);
  return r.arrayBuffer();
})));
const badges = await loadBadges(lb, rb, {
  log: (side, text) => log(`${side} ${text}`),
  talk: (down) => talk(down),
  forget: () => log('L (forget pairing: the simulator keeps its key; revoke it on the admin page)'),
  battery: (p) => client.setState('battery', p),
  ack,
  caps: (c) => { sim.caps = c; pushCaps(); },
  state: (k, v) => client.setState(k, JSON.parse(v)),
}, performance.now());
badges.receiverPower(true);

// ---------- the crown turret (the page plays the mainboard it hangs off) ----------
const turret = await loadTurret(tb, (tag, ok, error) => {
  sim.turret = turret.state();              // the pose first, so Jarvis knows it when the ack comes
  client.setState('turret', sim.turret);
  ack(tag, ok, ok ? JSON.stringify(sim.turret) : '', error);
}, performance.now());
turret.attach(true);

// What Jarvis may use: the left badge's caps (from its firmware) plus the turret and its camera.
function allCaps() {
  let caps;
  try { caps = JSON.parse(sim.caps); } catch { caps = ['face', 'battery']; }
  if (sim.turretAttached) caps.push('turret');
  if (sim.turretAttached && view.hasTurret) caps.push('camera');     // pictures need the 3D model
  return caps;
}
function pushCaps() { client.setCaps(JSON.stringify(allCaps())); }

// ---------- Jarvis ----------
const client = new JarvisClient({
  url: `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/helmet`,
  node: 'web-sim', fw: 'sim-0.1', caps: ['face', 'battery', 'turret'],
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
      } else if (m.name === 'turret_aim' || m.name === 'turret_home') {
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
let padHeld = false;          // the badge's pad, as the firmware reports it
async function talk(down) {
  padHeld = down;
  if (down) {
    if (!client.online) { say('sys', 'Jarvis is not connected'); return; }
    try {
      await audio.openMic();            // the first time, Chrome asks for the microphone
    } catch (e) {
      say('sys', `microphone: ${e.message}`);
      return;
    }
    if (!padHeld || sim.talking) return;    // released while Chrome was asking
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

const GESTURES = ['', 'nod', 'shake', 'recenter'];
let gestureCount = 0;
function frame(once = false) {
  const now = performance.now();
  sim.pose = headPose(now);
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
    $('fPhase').textContent = sim.talking ? 'listening (mic)' : sim.phase;
    $('fVisor').textContent = vs;
    $('fCaps').textContent = (() => { try { return JSON.parse(sim.caps).join(', '); } catch { return sim.caps; } })();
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
