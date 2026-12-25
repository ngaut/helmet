// The simulator page: wires the badges (firmware in WebAssembly), audio and the 3D helmet together.
// The left badge is the firmware end to end: its screen and pad, voice.c and jv_client.c (Jarvis
// discovery, handshake, turns, acks, reconnects), the visor link and the side lighting. The page
// plays the network, radio, microphone and speaker. The crown turret is firmware too
// (firmware/turret/core with common/turret_ctl and the same jv_client.c): the XIAO in its stage, a
// second Jarvis node on its own Wi-Fi; it hears the badge's head pose (it has no IMU) and visor
// status broadcasts. The page plays its camera and the detector.
// SPDX-License-Identifier: Apache-2.0

import { Audio } from './audio.js';
import { clock } from './clock.js';
import { installEval } from './eval.js';
import { loadBadges, LINK, PHASE } from './badges.js';
import { decodeModel, encodeModel, partsFromPreviewHtml } from './model.js';
import { RealCamera } from './realcam.js';
import { loadTurret } from './turret.js';
import { CAM_H, CAM_HFOV, CAM_W, HelmetView } from './view3d.js';

const $ = (id) => document.getElementById(id);
const audio = new Audio();
const view = new HelmetView($('stage'));
window.__view = view;          // camera control for tests and the film recorder
const sim = {
  link: LINK.FINDING, detail: '', phase: 'idle', heard: '', talking: false, mood: '',
  turretNode: 'connecting', pose: { yaw: 0, pitch: 0, roll: 0 }, stream: false,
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
sim.speakerQueued = () => audio.queued();     // samples the badge has queued for its speaker
sim.audioTap = null;            // tests: [] records each block the badge sends to its speaker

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
// A firmware task that trapped (an abort, a bad pointer) stops for good: say so on the page.
sim.stopped = [];
function firmwareStopped(side, e) {
  const name = { L: 'left badge', T: 'turret' }[side] || side;
  sim.stopped.push({ side, error: String(e?.message || e) });
  log(`${side} FIRMWARE STOPPED: ${e?.message || e}`);
  const w = $('fwStopped');
  w.textContent = `The ${name}'s firmware stopped (${e?.message || e}). Reload the page to start it again.`;
  w.hidden = false;
}
let turret = null;            // the crown turret (below); the badge's broadcasts reach it once it is up
// A real camera can stand in for the turret's (an iPhone through Continuity Camera, a webcam).
const realCam = new RealCamera($('tvideo'));
const badges = await loadBadges(lb, rb, {
  log: (side, text) => log(`${side} ${text}`),
  wsUrl: (path) => wsBase + path,
  port: () => +location.port || (location.protocol === 'https:' ? 443 : 80),
  getKey: async () => { const k = await simKey(); return `${k.device}:${k.key}`; },
  failed: (side, e) => firmwareStopped(side, e),
  audio: (pcm) => {
    if (sim.audioTap) sim.audioTap.push({ at: performance.now(), queued: audio.queued(), phase: sim.phase,
                                          talking: sim.talking, pcm: Array.from(pcm) });
    audio.play(pcm);
  },
  flush: () => audio.flush(),
  queued: () => audio.queued(),
  speaker: () => (audio.playing() ? audio.speakerLevel() : -1),
  // The badge's backlight (a script's brightness()): the screen dims like the real one.
  backlight: (pct) => { sim.backlight = pct; $('left').style.filter = pct >= 60 ? '' : `brightness(${Math.max(0.15, pct / 60)})`; },
  tap: (text) => { try { onBadgeMessage(JSON.parse(text)); } catch { /* not JSON */ } },
  tapOut: (text) => {
    let m;
    try { m = JSON.parse(text); } catch { return; }
    if (Array.isArray(m?.caps)) sim.badgeCaps = m.caps;
    if (m?.type === 'hello') log(`L hello: node ${m.node}, fw ${m.fw}, device ${m.device}`);
    if (m?.type === 'ack') log(`L ack ${m.id}: ${m.ok ? 'ok' : m.error}`);
    if (m?.type === 'script_status') log(`L script ${m.ok ? 'running' : 'refused: ' + m.error} (${(m.hash || 'none').slice(0, 12)})`);
    if (m?.type === 'script_event') log(`L script → ${m.name} ${JSON.stringify(m.data).slice(0, 120)}`);
  },
  // The badge's head pose and visor status broadcasts, heard by the turret on the same Wi-Fi channel (6).
  espnow: (frame) => turret?.espnow(frame, performance.now()),
}, performance.now());
window.__badges = badges;      // for tests: lighting and the Lua script's state
badges.receiverPower(true);
badges.turretOnMount(true);

// ---------- the turret: its own Jarvis node (the XIAO in the stage) and its camera ----------
turret = await loadTurret(tb, {
  log: (side, text) => log(`${side} ${text}`),
  wsUrl: (path) => wsBase + path,
  port: () => +location.port || (location.protocol === 'https:' ? 443 : 80),
  getKey: async () => { const k = await simKey(); return `${k.device}:${k.key}`; },
  failed: (side, e) => firmwareStopped(side, e),
  tap: (text) => { try { onTurretMessage(JSON.parse(text)); } catch { /* not JSON */ } },
  tapOut: (text) => {
    let m;
    try { m = JSON.parse(text); } catch { return; }
    if (Array.isArray(m?.caps)) sim.turretCaps = m.caps;
    if (m?.type === 'hello') log(`T hello: node ${m.node}, fw ${m.fw}, device ${m.device}`);
    if (m?.type === 'ack') log(`T ack ${m.id}: ${m.ok ? 'ok' : m.error}`);
  },
  closed: () => { if (sim.turretNode === 'online') log('T turret offline'); sim.turretNode = 'offline'; },
  // The turret camera: the 3D view from its lens, as of now (pictures need the CAD model's turret).
  cameraReady: () => !sim.cameraBroken && (realCam.live || (view.loaded && view.hasTurret)),
  camera: () => {
    if (sim.cameraBroken) return null;
    if (realCam.live) {
      log(`T camera: picture for Jarvis from ${realCam.label}`);
      return { jpg: realCam.snapshot(CAM_W, CAM_H), w: CAM_W, h: CAM_H };
    }
    frame(true);
    log('T camera: picture for Jarvis');
    return { jpg: view.snapshot(), w: CAM_W, h: CAM_H };
  },
}, performance.now());
function allCaps() { return sim.turretCaps || []; }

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
    case 'welcome':
      break;
    default:
      break;
  }
}
function onBadgeMessage(m) {
  if (m && typeof m === 'object') dispatchEvent(new CustomEvent('jarvis', { detail: m }));   // (eval.js listens)
  if (m?.type === 'error' && String(m.message).startsWith('replaced')) { replaced(); return; }
  if (m?.type === 'cmd') m.node = 'badge';
  if (m?.type === 'script') log(`L ← script ${m.name} (${m.code.length} chars${m.code ? '' : ': remove'})`);
  if (m?.type === 'script_msg') log(`L ← script_msg ${JSON.stringify(m.data).slice(0, 120)}`);
  onChat(m);
}

// The simulator is one helmet to Jarvis ("sim"), and a node can be connected once: opened in
// another tab or browser, that one takes over and this page lets go (it does not fight back).
function replaced() {
  if (sim.replaced) return;
  sim.replaced = true;
  badges.sockets.frozen = true;
  badges.sockets.closeAll();
  turret.sockets.frozen = true;
  turret.sockets.closeAll();
  audio.flush();
  $('takenOver').classList.add('show');
  log('this simulator was opened somewhere else: it took over the connection to Jarvis');
}
$('takeBack').addEventListener('click', () => location.reload());

function onTurretMessage(m) {
  if (m?.type === 'error' && String(m.message).startsWith('replaced')) { replaced(); return; }
  // Revoked on the admin page: the turret has no screen to hold a dot on, so the simulator
  // re-pairs it at once (it loads the simulator's new key, as the badge does when its dot is held).
  if (m?.type === 'error' && /unknown device|bad key/.test(String(m.message))) {
    log('T Jarvis does not know this turret: pairing it again with the simulator\'s key');
    turret.forget();
    return;
  }
  if (m?.type === 'welcome') {
    sim.turretNode = 'online';
    log(`T welcome: session ${m.session}, tools ${m.tools.join(', ')}`);
    return;
  }
  if (m?.type === 'cmd') m.node = 'turret';
  onChat(m);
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
  if (sim.link !== LINK.ONLINE) say('sys', 'the badge is not connected to Jarvis');
  else badges.text(text);              // the badge firmware sends it, as if the wearer had said it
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
  // Space on a focused control is that control's own (a button clicks, a select opens).
  if (e.code !== 'Space' || e.repeat || e.target.closest?.('input, textarea, select, button, [contenteditable]')) return;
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
// A keyup that goes to another window (Cmd-Tab with Space held) never arrives: let go here.
const releaseSpace = () => { if (spaceHeld) { spaceHeld = false; padDown(false); } };
addEventListener('blur', releaseSpace);
document.addEventListener('visibilitychange', () => { if (document.hidden) releaseSpace(); });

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
  log(`helmet controller ${e.target.checked ? 'powered on' : 'powered off'}`);
});
$('battery').addEventListener('input', (e) => {
  badges.battery(+e.target.value);
  $('batteryOut').textContent = `${e.target.value}%`;
});
$('stream').addEventListener('change', (e) => { sim.stream = e.target.checked; });
$('ideal').addEventListener('change', (e) => {
  sim.ideal = e.target.checked;
  badges.imuIdeal(sim.ideal);
  turret.ideal(sim.ideal);
  log(`sensors ${sim.ideal ? 'ideal' : 'realistic: IMU noise and drift, servo lag, detector misses and false finds'}`);
});
$('nod').addEventListener('click', () => { sim.anim = { kind: 'nod', t0: performance.now(), secs: 1 }; });
$('shake').addEventListener('click', () => { sim.anim = { kind: 'shake', t0: performance.now(), secs: 1.2 }; });
for (const k of ['yaw', 'pitch']) {
  $(k).addEventListener('input', (e) => {
    sim.base[k] = +e.target.value;
    $(`${k}Out`).textContent = `${e.target.value}°`;
  });
}

// The magnetic mount: the pogo pins are the turret's power. The helmet controller sees the turret
// on the mount (the presence pin) and switches its 5 V on after the pins settle; off the mount the
// switch turns off (and the contacts on the crown are dead).
$('tAttached').addEventListener('change', (e) => {
  sim.turretAttached = e.target.checked;
  view.setTurretAttached(sim.turretAttached);
  badges.turretOnMount(sim.turretAttached);
  if (!sim.turretAttached) $('tTrack').checked = false;
  log(`T turret ${sim.turretAttached ? 'put on the mount' : 'came off (magnetic mount)'}`);
});
// Follows the controller's switch: on boots the turret, off cuts it; settling changes nothing.
// (What is asked for is kept apart from turret.powered: booting takes a moment, and a turret
// pulled off meanwhile must still be switched off after it.)
let turretPowering = Promise.resolve();
let turretWanted = true;                       // it booted with the page
function followTurretPower(now) {
  const s = badges.turretPower();
  if (s === sim.turretPower) return;
  sim.turretPower = s;
  $('tPower').textContent = s;
  if (s === 'seating') return;
  const on = s === 'on';
  if (on === turretWanted) return;
  turretWanted = on;
  log(`T turret 5 V ${on ? 'on: it boots' : `off (${s})`}`);
  turretPowering = turretPowering.then(() => turret.power(on, now));
}
$('tTrack').addEventListener('change', (e) => {
  turret.track(e.target.checked);
  log(`T tracking ${e.target.checked ? 'on' : 'off'}`);
});
$('tHome').addEventListener('click', () => { $('tTrack').checked = false; turret.home(); });
// Aim by hand (yaw: + to the wearer's right; pitch: + up), through the same controller as Jarvis.
for (const id of ['tYaw', 'tPitch']) {
  $(id).addEventListener('input', () => {
    $('tTrack').checked = false;
    const err = turret.aim(+$('tYaw').value, +$('tPitch').value);
    if (err) log(`T ${err}`);
  });
}

// ---------- the room ----------
function setRoom(seed) {
  const manifest = view.room.random(seed);
  $('roomOut').textContent = seed ? `random #${seed} · ${manifest.length} things` : 'standard';
  log(seed ? `room #${seed}: ${manifest.map((m) => `${m.color} ${m.kind}${m.text ? ` "${m.text}"` : ''} at ${m.yaw}°`).join(', ')}`
    : 'room: standard');
}
// ---------- the turret camera's source ----------
async function fillCameras(ask) {
  const sel = $('camSrc'), keep = realCam.deviceId;
  const cams = await realCam.list(ask);
  sel.replaceChildren(new Option('3D view (simulated)', ''), ...cams.map((c) => new Option(c.label, c.id)));
  sel.value = realCam.live ? keep : '';
  return cams;
}
async function useCamera(id) {
  if (!id) {
    realCam.forget();
    sim.realCamera = null;
    log('T camera: the 3D view (simulated)');
  } else {
    try {
      sim.realCamera = await realCam.open(id);
      log(`T camera: ${sim.realCamera} (a real camera stands in for the turret's; the simulated detector is off)`);
    } catch (e) {
      log(`T camera: cannot open it (${e.name || e})`);
      sim.realCamera = null;
    }
  }
  $('camSrc').value = realCam.live ? realCam.deviceId : '';
}
$('camFind').addEventListener('click', async () => {
  try {
    const cams = await fillCameras(true);
    log(`T cameras: ${cams.map((c) => c.label).join(', ') || 'none'}`);
    if (cams.length && !realCam.live) {
      const phone = cams.find((c) => /iphone|continuity/i.test(c.label)) || cams[0];
      await useCamera(phone.id);
    }
  } catch (e) {
    log(`T cameras: access refused (${e.name || e})`);
  }
});
$('camSrc').addEventListener('change', (e) => useCamera(e.target.value));
realCam.reopen().then((label) => {
  if (!label) return;
  sim.realCamera = label;
  log(`T camera: ${label} again`);
  fillCameras(false).catch(() => {});
});

$('roomNew').addEventListener('click', () => setRoom(1 + Math.floor(Math.random() * 9999)));
$('roomStd').addEventListener('click', () => setRoom(0));
installEval({ view, turret, badges, sim, log, snap: () => { frame(true); return view.snapshot(); } });
window.__probeTurret = turret;        // for tests: the turret's calibration store

// ---------- faults ----------
const fault = (what) => log(`! fault: ${what}`);
$('fxBadgeWifi').addEventListener('change', (e) => {
  badges.sockets.setOffline(e.target.checked);
  fault(e.target.checked ? 'badge Wi-Fi down' : 'badge Wi-Fi back');
});
$('fxTurretWifi').addEventListener('change', (e) => {
  turret.sockets.setOffline(e.target.checked);
  fault(e.target.checked ? 'turret Wi-Fi down' : 'turret Wi-Fi back');
});
$('fxLatency').addEventListener('input', (e) => {
  badges.sockets.latency = turret.sockets.latency = +e.target.value;
  $('fxLatencyOut').textContent = `${e.target.value} ms`;
});
$('fxLatency').addEventListener('change', (e) => fault(`network delay ${e.target.value} ms each way`));
$('fxLoss').addEventListener('input', (e) => {
  badges.radioLoss(+e.target.value);
  $('fxLossOut').textContent = `${e.target.value}%`;
});
$('fxLoss').addEventListener('change', (e) => fault(`ESP-NOW loss ${e.target.value}%`));
$('fxBlock').addEventListener('change', (e) => {
  badges.blockVisor(e.target.checked);
  fault(e.target.checked ? 'visor blocked' : 'visor free');
});
$('fxCamera').addEventListener('change', (e) => {
  sim.cameraBroken = e.target.checked;
  fault(e.target.checked ? 'turret camera broken' : 'turret camera fixed');
});
// Jarvis itself drops the simulator's connections and forgets its conversation (the real helmet's
// are untouched); the nodes find it again as they would after a real restart.
$('fxDrop').addEventListener('click', async () => {
  try {
    const r = await fetch('/api/sim-restart', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const j = await r.json();
    if (!r.ok || !j.ok) throw new Error(j.error || r.status);
    fault(`Jarvis restarted: ${j.closed} connection(s) dropped, conversation forgotten`);
  } catch (e) {
    fault(`Jarvis restart failed: ${e.message || e}`);
  }
});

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

// ---------- the loop ----------
const imgs = { left: new ImageData(360, 360), right: new ImageData(360, 360) };
const ctxs = { left: $('left').getContext('2d'), right: $('right').getContext('2d') };
let lastPanel = 0, lastDetect = 0, lastBox = null;
const detections = [];        // detections waiting out the detector's latency
const DETECT_MS = 166, DETECT_LATENCY = 120;       // ESP32-S3 detector: about 6 a second

// The camera's detector, simulated: every DETECT_MS, if the moving target is in the picture, its
// bearing (with the pose the picture was taken at) reaches the controller DETECT_LATENCY later.
// A detector is not ideal (unless the Ideal sensors switch is on): the frame interval and the
// latency vary (+/-20 ms, +/-30 ms), the box centre jitters (0.4 deg), a picture can miss the
// target (8%; much more when it moves fast across the picture, from motion blur, or is far), and
// now and then it "finds" something else (2% of pictures). Seeded, so a virtual run repeats.
let seedState = globalThis.__virtual ? 0x5eed : (crypto.getRandomValues(new Uint32Array(1))[0] || 1);
function rand() {                         // mulberry32
  seedState = (seedState + 0x6d2b79f5) | 0;
  let t = Math.imul(seedState ^ (seedState >>> 15), 1 | seedState);
  t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
const gauss = () => Math.sqrt(-2 * Math.log(rand() + 1e-12)) * Math.cos(2 * Math.PI * rand());
let nextDetect = 0, lastSeen = null;
function detect(now) {
  const mode = turret.mode();
  if (realCam.live) { lastBox = null; sim.trackErr = null; return; }   // no detector on real pictures
  if (mode !== 'tracking' && mode !== 'target lost') { lastBox = null; sim.trackErr = null; return; }
  const truth = view.bearing(view.room.where(view.room.targets[1]));   // where it really is now
  sim.trackErr = truth.inView ? Math.hypot(truth.yaw, truth.pitch) : null;
  if (now >= nextDetect) {
    const ideal = sim.ideal;
    nextDetect = now + DETECT_MS + (ideal ? 0 : (rand() - 0.5) * 40);
    const target = view.room.targets[1];
    const t = view.bearing(view.room.where(target));
    const speed = lastSeen && t.inView ? Math.hypot(t.yaw - lastSeen.yaw, t.pitch - lastSeen.pitch) / ((now - lastSeen.at) / 1000) : 0;
    lastSeen = t.inView ? { yaw: t.yaw, pitch: t.pitch, at: now } : null;
    let b = t;
    let found = t.inView && t.dist > 300;
    if (!ideal) {
      const miss = 0.08 + (speed > 40 ? 0.4 : 0) + (t.dist > 3500 ? 0.1 : 0);
      if (found && rand() < miss) found = false;
      const px = CAM_W / CAM_HFOV;        // pixels per degree near the centre
      if (found) {
        const dy = 0.4 * gauss(), dp = 0.4 * gauss();
        b = { ...t, yaw: t.yaw + dy, pitch: t.pitch + dp, x: t.x + dy * px, y: t.y - dp * px };
      }
      if (rand() < 0.02) {                // a false detection somewhere in the picture
        found = true;
        const fy = (rand() - 0.5) * 50, fp = (rand() - 0.5) * 36;
        b = { ...t, yaw: fy, pitch: fp, inView: true, x: CAM_W / 2 + fy * px, y: CAM_H / 2 - fp * px };
        sim.falseDetections = (sim.falseDetections || 0) + 1;
      }
    }
    if (found) {
      const latency = DETECT_LATENCY + (ideal ? 0 : (rand() - 0.5) * 60);
      detections.push({ due: now + latency, taken: now, b });
      detections.sort((x, y) => x.due - y.due);
      const r = view.bearing(view.room.where(target).add(new THREE.Vector3(target.r, 0, 0)));
      lastBox = { x: b.x, y: b.y, r: Math.max(6, Math.hypot(r.x - b.x, r.y - b.y)), at: now };
    } else if (lastBox && now - lastBox.at > 400) {
      lastBox = null;
    }
  }
  while (detections.length && detections[0].due <= now) {
    const d = detections.shift();
    turret.detection(d.b, d.taken);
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
// What Jarvis has from each node: the badge's caps (its firmware) and the turret's.
function caps() {
  const out = {};
  for (const c of sim.badgeCaps || []) out[c] = 'badge';
  if (sim.turretNode === 'online') for (const c of allCaps()) out[c] = 'turret';
  return out;
}
const GESTURES = ['', 'nod', 'shake', 'recenter'];
let gestureCount = 0;
// One step of everything: the firmware, the radio, the turret, the room. once: only bring the
// helmet's pose up to date (for a picture). draw = false: do not draw (the clock's beat runs the
// steps when the animation frames fall behind: the page is hidden, or the 3D view is slow; see clock.js).
// draw3d = false: draw the badge screens and the panel, not the 3D view (its turn comes later).
let lastFrameAt = 0, last3d = 0;
const unpainted = { left: false, right: false };      // screens changed in a step that did not draw
function frame(once = false, draw = true, draw3d = true) {
  const now = performance.now();
  lastFrameAt = now;
  sim.pose = headPose(now);
  const v = badges.voice();
  if (v.link !== sim.link || v.detail !== sim.detail) showLink(v);
  Object.assign(sim, { link: v.link, detail: v.detail, heard: v.heard, mood: v.mood,
    phase: PHASE_NAME[v.phase], talking: v.phase === PHASE.listening });
  badges.pose(sim.pose.yaw, sim.pose.pitch, sim.pose.roll, sim.stream);
  const changed = badges.step(now);
  followTurretPower(now);
  for (const side of ['left', 'right']) {
    unpainted[side] ||= changed[side];
    if (!unpainted[side] || !draw) continue;
    unpainted[side] = false;
    badges[side].paint(imgs[side].data);
    ctxs[side].putImageData(imgs[side], 0, 0);
    view.screen(side, imgs[side]);
  }
  const travel = badges.receiverTravel();
  view.room.update(now);
  if (turret.step(now)) sim.turret = turret.state();   // the badge's head pose and visor broadcasts
  const tp = turret.pose(), light = turret.light();
  view.pose(travel, sim.pose, { yaw: tp.yaw, pitch: tp.pitch, light });
  if (once) return;
  detect(now);
  if (!draw) return;
  const tc = $('tcam'), stage = $('stage');
  const real = realCam.live && sim.turretAttached;
  const showInset = real || (view.loaded && sim.turretAttached && view.hasTurret);
  tc.classList.toggle('show', showInset);
  tc.classList.toggle('real', real);
  if (draw3d) {
    view.render(showInset && !real ? { x: tc.offsetLeft, y: tc.offsetTop, w: tc.offsetWidth, h: tc.offsetHeight } : null);
    last3d = performance.now();
    if (showInset) drawInset(light);
  }
  if (now - lastPanel > 120) {
    const tm = turret.mode();
    $('tPose').textContent = turret.powered ? `${tp.yaw.toFixed(1)}° / ${tp.pitch.toFixed(1)}°` : '—';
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
    const th = turret.head();
    $('tHead').textContent = th ? `${th.yaw.toFixed(1)}° / ${th.pitch.toFixed(1)}°${th.fresh ? '' : ' (not heard)'}` : '—';
    sim.turretHead = th;
    sim.visorHold = turret.visorHold();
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
}
function loop() {
  const now = performance.now();
  frame(false, true, view.wait(now - last3d) === 0);
  requestAnimationFrame(loop);
}
clock.onBeat((now) => {
  if (now - lastFrameAt >= 33) frame(false, false);
});

sim.turret = turret.state();
turret.start();
const sceneSeed = +new URLSearchParams(location.search).get('scene');
if (sceneSeed) setRoom(sceneSeed);
sim.ready = true;              // every module loaded and started (the virtual clock waits for this)
loadModel();
requestAnimationFrame(loop);
