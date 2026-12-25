// Helmet Motion: runs in the page's own JavaScript world (MAIN) at document_start on sites the
// user enabled. It makes the helmet look like a phone's motion sensors:
//   - head pose (from the right-ear badge over Web Bluetooth, or the on-screen test pad)
//   - is mapped to how a phone would be tilted (presets: flat / upright / landscape)
//   - and emitted 60 times a second as `deviceorientation` and `devicemotion` events.
// Real (trusted) sensor events are swallowed so the browser's "no sensor" nulls never reach the game.
// The top frame owns the helmet connection and the panel; it relays the head pose (and settings and
// nod key presses) to every iframe, so games embedded in a cross-origin iframe work too.
// An iframe does nothing until the page that embeds it relays a pose: the same origin embedded in
// a site that is not enabled (or an advert's frame nobody drives) sees no events from here.
(() => {
  "use strict";
  if (window.__helmetMotion) return;
  const isTop = window.top === window;
  if (isTop && window.__helmetMotionFrameOnly) return;   // known as a game's iframe only: not enabled as a site

  // ---- BLE motion service of the right-ear badge (see protocol/PROTOCOL.md)
  const SERVICE = "6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a01";
  const POSE = "6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a02";      // notify, 22 bytes, see onPose()
  const GESTURE = "6a4e3e10-6b3a-4c1e-9a7e-0d1e5b7a4a03";   // notify, 1 byte: 1 nod, 2 shake, 3 recenter
  const GESTURES = { 1: "nod", 2: "shake", 3: "recenter" };

  const RATE_HZ = 60;
  const G = 9.80665;
  const D2R = Math.PI / 180;
  const STORE = "helmet-motion";
  const DEFAULTS = { preset: "flat", gain: 1.5, invertX: false, invertY: false, nodKey: "none",
                     shakeKey: "none", collapsed: false };

  let active = isTop;                           // an iframe: once the embedding page drives it
  const cfg = Object.assign({}, DEFAULTS, isTop ? readSettings() : {});
  const head = { pitch: 0, roll: 0, yaw: 0 };   // degrees: + nod down, + right ear down, + turn right
  const state = { source: "test pad", connected: false, device: null, q0: null, lastQ: null,
                  emitted: null, prev: null, packets: 0 };

  function readSettings() {
    try { return JSON.parse(localStorage.getItem(STORE) || "{}"); } catch (e) { return {}; }
  }
  function saveSettings() {
    if (!isTop) return;
    try { localStorage.setItem(STORE, JSON.stringify(cfg)); } catch (e) { /* storage may be blocked */ }
  }
  const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

  // ---- swallow real sensor events (on a Mac they only carry nulls)
  for (const type of ["deviceorientation", "devicemotion", "deviceorientationabsolute"]) {
    window.addEventListener(type, (e) => { if (active && e.isTrusted) e.stopImmediatePropagation(); }, true);
  }

  // ---- landscape preset: report a rotated screen, as a phone held sideways would
  const realAngle = Object.getOwnPropertyDescriptor(ScreenOrientation.prototype, "angle");
  try {
    Object.defineProperty(ScreenOrientation.prototype, "angle", {
      configurable: true,
      get() { return active && cfg.preset === "landscape" ? 90 : (realAngle ? realAngle.get.call(this) : 0); },
    });
    Object.defineProperty(window, "orientation", {
      configurable: true, get() { return !active ? undefined : cfg.preset === "landscape" ? 90 : 0; },
    });
  } catch (e) { /* not fatal */ }

  // ---- head pose -> phone tilt -> events
  function phoneAngles() {
    const sx = cfg.invertX ? -1 : 1, sy = cfg.invertY ? -1 : 1;
    const p = head.pitch * cfg.gain * sy;      // + = nod down
    const r = head.roll * cfg.gain * sx;       // + = right ear down
    let beta, gamma;
    if (cfg.preset === "upright") {            // phone held up in front of you
      beta = 90 - p; gamma = r;
    } else if (cfg.preset === "landscape") {   // phone held sideways (screen angle 90)
      beta = r; gamma = -p;
    } else {                                   // phone lying flat, screen up
      beta = -p; gamma = r;
    }
    const alpha = ((360 - head.yaw) % 360 + 360) % 360;
    return { alpha, beta: clamp(beta, -179.9, 179.9), gamma: clamp(gamma, -89.9, 89.9) };
  }

  function emit() {
    if (!active) return;
    const now = performance.now();
    const a = phoneAngles();
    window.dispatchEvent(new DeviceOrientationEvent("deviceorientation",
      { alpha: a.alpha, beta: a.beta, gamma: a.gamma, absolute: false }));

    // Gravity seen by a phone at (beta, gamma), Android/W3C sign convention (flat, screen up: z = +g)
    const b = a.beta * D2R, g = a.gamma * D2R;
    const withG = { x: -G * Math.cos(b) * Math.sin(g), y: G * Math.sin(b), z: G * Math.cos(b) * Math.cos(g) };
    let rate = { alpha: 0, beta: 0, gamma: 0 };
    if (state.prev) {
      const dt = Math.max(1e-3, (now - state.prev.t) / 1000);
      const wrap = (d) => ((d + 540) % 360) - 180;
      rate = { alpha: wrap(a.alpha - state.prev.alpha) / dt, beta: (a.beta - state.prev.beta) / dt,
               gamma: (a.gamma - state.prev.gamma) / dt };
    }
    window.dispatchEvent(new DeviceMotionEvent("devicemotion", {
      acceleration: { x: 0, y: 0, z: 0 }, accelerationIncludingGravity: withG,
      rotationRate: rate, interval: 1000 / RATE_HZ,
    }));
    state.prev = { ...a, t: now };
    state.emitted = a;
    relay({ head: { ...head }, cfg: { preset: cfg.preset, gain: cfg.gain, invertX: cfg.invertX,
                                       invertY: cfg.invertY } });
  }
  setInterval(emit, 1000 / RATE_HZ);

  // ---- frames: the top frame drives every iframe below it (any origin)
  const MSG = "__helmetMotion";
  function relay(payload) {
    for (let i = 0; i < window.frames.length; i++) {
      try { window.frames[i].postMessage({ [MSG]: 1, ...payload }, "*"); } catch (e) { /* frame gone */ }
    }
  }
  if (!isTop) {
    window.addEventListener("message", (e) => {
      const d = e.data;
      if (e.source !== window.parent || !d || d[MSG] !== 1) return;
      active = true;
      if (d.head) Object.assign(head, d.head);
      if (d.cfg) Object.assign(cfg, d.cfg);
      if (d.key) pressKey(d.key);
      state.source = "relayed";
    });
  }

  // ---- quaternion maths (w, x, y, z); head frame: x right, y forward, z up
  const qconj = (q) => [q[0], -q[1], -q[2], -q[3]];
  const qmul = (a, b) => [
    a[0] * b[0] - a[1] * b[1] - a[2] * b[2] - a[3] * b[3],
    a[0] * b[1] + a[1] * b[0] + a[2] * b[3] - a[3] * b[2],
    a[0] * b[2] - a[1] * b[3] + a[2] * b[0] + a[3] * b[1],
    a[0] * b[3] + a[1] * b[2] - a[2] * b[1] + a[3] * b[0],
  ];
  function headAngles(q) {
    // R = Rz(yaw) * Rx(pitch) * Ry(roll); returns degrees in the head-pose convention above
    const [w, x, y, z] = q;
    const r01 = 2 * (x * y - w * z), r11 = 1 - 2 * (x * x + z * z);
    const r20 = 2 * (x * z - w * y), r21 = 2 * (y * z + w * x), r22 = 1 - 2 * (x * x + y * y);
    const pitchUp = Math.asin(clamp(r21, -1, 1));
    const rollRight = Math.atan2(-r20, r22);
    const yawLeft = Math.atan2(-r01, r11);
    return { pitch: -pitchUp / D2R, roll: rollRight / D2R, yaw: -yawLeft / D2R };
  }

  function onPose(dv) {
    // little-endian: u16 seq, i16 qw qx qy qz (Q14), i16 gyro x y z (0.1 deg/s), i16 accel x y z (mg)
    if (dv.byteLength < 10) return;
    let q = [1, 2, 3, 4].map((i) => dv.getInt16(i * 2, true) / 16384);
    const n = Math.hypot(...q) || 1;
    q = q.map((v) => v / n);
    state.lastQ = q;
    if (!state.q0) state.q0 = q;
    Object.assign(head, headAngles(qmul(qconj(state.q0), q)));
    state.packets++;
  }

  function recenter() {
    if (state.lastQ) state.q0 = state.lastQ;
    else Object.assign(head, { pitch: 0, roll: 0, yaw: 0 });
  }

  function pressKey(key) {
    if (!key || key === "none") return;
    relay({ key });                          // the game may live in an iframe
    const code = key === " " ? "Space" : key;
    const opts = { key, code, bubbles: true, cancelable: true };
    const target = document.activeElement || document.body || document;
    target.dispatchEvent(new KeyboardEvent("keydown", opts));
    setTimeout(() => target.dispatchEvent(new KeyboardEvent("keyup", opts)), 80);
  }

  function onGesture(dv) {
    const name = GESTURES[dv.getUint8(0)];
    if (name === "recenter") recenter();
    else if (name === "nod") pressKey(cfg.nodKey);
    else if (name === "shake") pressKey(cfg.shakeKey);
    ui.flash(name || "gesture");
  }

  async function connect() {
    if (!navigator.bluetooth) {
      ui.status("This browser has no Web Bluetooth. Use Chrome or Edge.");
      return;
    }
    try {
      const device = await navigator.bluetooth.requestDevice({ filters: [{ services: [SERVICE] }] });
      state.device = device;
      device.addEventListener("gattserverdisconnected", () => {
        state.connected = false;
        state.source = "test pad";
        ui.status("Helmet disconnected");
      });
      ui.status("Connecting…");
      const server = await device.gatt.connect();
      const svc = await server.getPrimaryService(SERVICE);
      const pose = await svc.getCharacteristic(POSE);
      pose.addEventListener("characteristicvaluechanged", (e) => onPose(e.target.value));
      await pose.startNotifications();
      try {
        const gest = await svc.getCharacteristic(GESTURE);
        gest.addEventListener("characteristicvaluechanged", (e) => onGesture(e.target.value));
        await gest.startNotifications();
      } catch (e) { /* gestures are optional */ }
      state.q0 = null;                       // the first packet becomes "straight ahead"
      state.connected = true;
      state.source = "helmet";
      ui.status(`Connected: ${device.name || "helmet"}`);
    } catch (e) {
      ui.status(e.name === "NotFoundError" ? "No helmet selected" : `Bluetooth error: ${e.message}`);
    }
  }

  // ---- floating panel (shadow DOM, so the game's CSS cannot touch it and vice versa)
  const ui = (() => {
    let root, els = {};
    const api = { status() {}, flash() {} };
    function build() {
      if (window.top !== window || !document.body) return;
      const host = document.createElement("div");
      host.style.cssText = "position:fixed;right:12px;bottom:12px;z-index:2147483647";
      root = host.attachShadow({ mode: "open" });
      root.innerHTML = `
        <style>
          :host { all: initial; }
          .p { font: 12px/1.4 -apple-system, system-ui, sans-serif; color: #eee; background: rgba(20,20,24,.92);
               border: 1px solid #555; border-radius: 10px; padding: 8px 10px; width: 236px; box-sizing: border-box; }
          .p.c .body { display: none; }
          .h { display: flex; justify-content: space-between; align-items: center; cursor: pointer; font-weight: 600; }
          .row { display: flex; gap: 6px; align-items: center; margin-top: 6px; }
          button, select { font: inherit; color: #eee; background: #333; border: 1px solid #666; border-radius: 6px; padding: 2px 6px; }
          input[type=range] { flex: 1; }
          .pad { margin-top: 6px; width: 100%; height: 110px; border: 1px dashed #777; border-radius: 8px; position: relative;
                 touch-action: none; cursor: crosshair; }
          .dot { position: absolute; width: 10px; height: 10px; margin: -5px; border-radius: 50%; background: #f80;
                 left: 50%; top: 50%; pointer-events: none; }
          .s { color: #aaa; margin-top: 4px; min-height: 1.4em; }
          .v { color: #8cf; font-variant-numeric: tabular-nums; }
        </style>
        <div class="p">
          <div class="h"><span>Helmet Motion</span><span class="v" id="src"></span></div>
          <div class="body">
            <div class="row"><button id="connect">Connect helmet</button><button id="center">Recenter</button></div>
            <div class="row">Phone held
              <select id="preset"><option value="flat">flat</option><option value="upright">upright</option>
              <option value="landscape">landscape</option></select></div>
            <div class="row">Gain <input id="gain" type="range" min="0.5" max="3" step="0.1"><span id="gainv"></span></div>
            <div class="row"><label><input id="ix" type="checkbox"> invert L/R</label>
              <label><input id="iy" type="checkbox"> invert U/D</label></div>
            <div class="row">Nod presses <select id="nod"><option value="none">nothing</option>
              <option value=" ">Space</option><option value="Enter">Enter</option><option value="ArrowUp">↑</option></select></div>
            <div class="row">Shake presses <select id="shake"><option value="none">nothing</option>
              <option value=" ">Space</option><option value="Enter">Enter</option><option value="Escape">Esc</option></select></div>
            <div class="pad" id="pad" title="Test pad: drag to tilt (shift-drag turns). Release = level."><div class="dot" id="dot"></div></div>
            <div class="v" id="ang"></div>
            <div class="s" id="status">Test pad active. Connect the helmet to use head tracking.</div>
          </div>
        </div>`;
      document.body.appendChild(host);
      for (const id of ["connect", "center", "preset", "gain", "gainv", "ix", "iy", "nod", "shake", "pad", "dot", "ang",
                        "status", "src"]) els[id] = root.getElementById(id);
      const panel = root.querySelector(".p");
      panel.classList.toggle("c", cfg.collapsed);
      root.querySelector(".h").onclick = () => {
        cfg.collapsed = !cfg.collapsed; panel.classList.toggle("c", cfg.collapsed); saveSettings();
      };
      els.connect.onclick = connect;
      els.center.onclick = recenter;
      els.preset.value = cfg.preset;
      els.preset.onchange = () => { cfg.preset = els.preset.value; saveSettings(); };
      els.gain.value = cfg.gain;
      const showGain = () => { els.gainv.textContent = `×${Number(cfg.gain).toFixed(1)}`; };
      showGain();
      els.gain.oninput = () => { cfg.gain = Number(els.gain.value); showGain(); saveSettings(); };
      els.ix.checked = cfg.invertX; els.iy.checked = cfg.invertY;
      els.ix.onchange = () => { cfg.invertX = els.ix.checked; saveSettings(); };
      els.iy.onchange = () => { cfg.invertY = els.iy.checked; saveSettings(); };
      els.nod.value = cfg.nodKey;
      els.nod.onchange = () => { cfg.nodKey = els.nod.value; saveSettings(); };
      els.shake.value = cfg.shakeKey;
      els.shake.onchange = () => { cfg.shakeKey = els.shake.value; saveSettings(); };
      // test pad: drag = tilt the head (±45°), shift-drag = turn; release = back to level
      const pad = els.pad;
      const move = (e) => {
        const r = pad.getBoundingClientRect();
        const nx = clamp((e.clientX - r.left) / r.width * 2 - 1, -1, 1);
        const ny = clamp((e.clientY - r.top) / r.height * 2 - 1, -1, 1);
        els.dot.style.left = `${(nx + 1) * 50}%`; els.dot.style.top = `${(ny + 1) * 50}%`;
        if (state.source === "helmet") return;
        if (e.shiftKey) head.yaw = nx * 90; else { head.roll = nx * 45; head.pitch = ny * 45; }
      };
      pad.onpointerdown = (e) => { pad.setPointerCapture(e.pointerId); move(e); };
      pad.onpointermove = (e) => { if (pad.hasPointerCapture(e.pointerId)) move(e); };
      pad.onpointerup = () => {
        els.dot.style.left = "50%"; els.dot.style.top = "50%";
        if (state.source !== "helmet") Object.assign(head, { pitch: 0, roll: 0 });
      };
      setInterval(() => {
        const a = state.emitted;
        els.src.textContent = state.source;
        if (a) els.ang.textContent = `β ${a.beta.toFixed(0)}°  γ ${a.gamma.toFixed(0)}°  α ${a.alpha.toFixed(0)}°`;
      }, 100);
      api.status = (t) => { els.status.textContent = t; };
      api.flash = (t) => { els.status.textContent = `gesture: ${t}`; };
    }
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", build);
    else build();
    return api;
  })();

  // ---- small API for tests and debugging (window.__helmetMotion)
  window.__helmetMotion = {
    version: "0.2.1",
    active: () => active,
    settings: cfg,
    setHead(p) { Object.assign(head, p); },
    head: () => ({ ...head }),
    emitted: () => state.emitted && { ...state.emitted },
    feedPosePacket(bytes) { onPose(new DataView(new Uint8Array(bytes).buffer)); state.source = "helmet"; },
    recenter,
    connect,
    press: pressKey,
  };
})();
