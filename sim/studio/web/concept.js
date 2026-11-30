// The concept film's look (sim/studio/web/concept.py), on the simulator's virtual mode
// (sim/web/virtual.js, loaded first): holographic panels, light, the narrator's lines, and the
// scenes of what comes next (a program made on request, the camera's memory, the guardian).
// SPDX-License-Identifier: Apache-2.0
(() => {
  const film = window.__virtual;
  Object.assign(film, {
    cards: [], chapters: [], captions: [], narr: [], inset: [], big: [], taps: [],
    code: null, codeText: '', rhythm: null, memory: null, guard: null, bike: null, glance: null, track: null, frames: [],
  });
  const css = `
  @font-face { font-family: Sora; src: url(/film/fonts/Sora.ttf); font-weight: 100 900; }
  @font-face { font-family: Orbitron; src: url(/film/fonts/Orbitron.ttf); font-weight: 400 900; }
  html.film, html.film body { overflow: hidden; }
  html.film body { display: block; width: 1920px; height: 1080px; background: #020407; }
  html.film header, html.film footer, html.film .facts, html.film .hint, html.film .stage .tag,
  html.film .stage .visorbar, html.film .drop { display: none !important; }
  html.film main { display: block; position: absolute; inset: 0; }
  html.film .stage { position: absolute; inset: 0; border: 0;
    background: radial-gradient(ellipse at 50% 42%, #0f2430 0%, #061017 38%, #020407 78%),
      linear-gradient(#0c1c2533 1px, transparent 1px), linear-gradient(90deg, #0c1c2533 1px, transparent 1px);
    background-size: auto, 96px 96px, 96px 96px; }
  html.film .stage canvas.view { filter: contrast(1.1) saturate(1.08) brightness(var(--lift, 1)); }
  html.film .badge { position: absolute; padding: 0; z-index: 5; gap: 14px; width: auto; transform-origin: 0 100%; }
  html.film .badge:first-of-type { left: 72px; bottom: 76px; }
  html.film .badge:last-of-type { display: none; }
  html.film .badge h2 { display: none; }
  html.film .bezel { width: 300px; padding: 15px; position: relative; border-radius: 50%;
    box-shadow: 0 0 0 1px #34d2f566, 0 0 40px #34d2f522, inset 0 0 30px #34d2f522; }
  html.film .tcam { width: 640px; height: 480px; right: 72px; top: 72px; border: 0; border-radius: 4px; overflow: visible;
    box-shadow: 0 0 0 1px #34d2f588, 0 0 50px #34d2f530; transition: none; }
  html.film .tcam .cap, html.film .tcam .rec { font: 500 14px ui-monospace, Menlo, monospace; letter-spacing: .06em; color: #9fe6ff; }
  html.film .tcam .cap { left: 14px; bottom: 12px; }
  html.film .tcam .rec { right: 14px; top: 12px; }
  .scan { position: absolute; inset: 0; pointer-events: none; border-radius: inherit;
    background: repeating-linear-gradient(180deg, #ffffff07 0 1px, transparent 1px 4px); }
  .hc { position: absolute; width: 22px; height: 22px; border: 2px solid #34d2f5; pointer-events: none; }
  .hc.a { left: -8px; top: -8px; border-right: 0; border-bottom: 0; } .hc.b { right: -8px; top: -8px; border-left: 0; border-bottom: 0; }
  .hc.c { left: -8px; bottom: -8px; border-right: 0; border-top: 0; } .hc.d { right: -8px; bottom: -8px; border-left: 0; border-top: 0; }
  .hlabel { position: absolute; left: 0; top: -30px; font: 600 12px Orbitron; letter-spacing: .3em; color: #34d2f5; white-space: nowrap; }
  #fx { position: fixed; inset: 0; z-index: 20; pointer-events: none; font-family: Sora, sans-serif; color: #eef6fa; }
  #fx canvas { position: absolute; inset: 0; }
  #fx .dark { position: absolute; inset: 0; background: #000; }
  #fx .chapter { position: absolute; left: 72px; top: 64px; opacity: 0; }
  #fx .chapter .num { font: 700 18px Orbitron; letter-spacing: .4em; color: #34d2f5; display: flex; gap: 18px; align-items: center; }
  #fx .chapter .tag { font: 700 12px Orbitron; letter-spacing: .32em; color: #ff9f0a; border: 1px dashed #ff9f0a; padding: 5px 10px 4px; }
  #fx .chapter .title { font: 600 44px/1.1 Sora; margin-top: 14px; letter-spacing: -.01em; max-width: 820px; text-shadow: 0 0 30px #34d2f533; }
  #fx .chapter .rule { height: 2px; margin-top: 16px; background: linear-gradient(90deg, #34d2f5, #34d2f500); }
  #fx .scrim { position: absolute; left: 0; right: 0; bottom: 0; height: 320px;
    background: linear-gradient(180deg, #02040700 0%, #020407aa 60%, #020407e0 100%); }
  #fx .subs { position: absolute; left: 460px; right: 460px; bottom: 70px; display: flex; flex-direction: column; gap: 16px; align-items: center; }
  #fx .line { text-align: center; max-width: 1000px; }
  #fx .who { font: 700 12px Orbitron; letter-spacing: .34em; color: #7fa6b8; display: flex; gap: 12px; align-items: center; justify-content: center; }
  #fx .who .lat { font: 600 13px ui-monospace, Menlo, monospace; letter-spacing: .04em; color: #34d2f5; border: 1px solid #34d2f566; padding: 1px 8px; }
  #fx .text { font: 400 30px/1.3 Sora; margin-top: 8px; text-shadow: 0 2px 14px #000; }
  #fx .line.vega .text { color: #ffcf8a; }
  #fx .line.narr .text { font: 300 italic 30px/1.35 Sora; color: #cfe6f0; }
  #fx .card { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center; opacity: 0; }
  #fx .card .logo { font: 800 108px Orbitron; letter-spacing: .14em; color: #f2fbff;
    text-shadow: 0 0 24px #34d2f5aa, 0 0 80px #34d2f555; }
  #fx .card .sub { font: 300 30px Sora; color: #bfe3f0; margin-top: 22px; letter-spacing: .02em; }
  #fx .card .small { font: 400 17px/1.6 Sora; color: #7f97a6; margin-top: 44px; max-width: 1100px; }
  #fx .card.title { background: radial-gradient(ellipse at 50% 50%, #02040700 0%, #020407aa 70%); }
  #fx .card.end { background: radial-gradient(ellipse at 50% 50%, #061017ee, #020407f5 75%); }
  #fx .card.later div { font: 600 40px Orbitron; letter-spacing: .3em; color: #eef6fa; text-shadow: 0 0 30px #34d2f5aa;
    padding: 18px 40px; border-top: 1px solid #34d2f588; border-bottom: 1px solid #34d2f588; background: #02040799; }
  #fx .tap { position: absolute; width: 64px; height: 64px; margin: -32px 0 0 -32px; border-radius: 50%;
    border: 3px solid #ffffffd0; box-shadow: 0 0 24px #34d2f5; opacity: 0; }
  #fx .panel { position: absolute; opacity: 0; box-shadow: 0 0 0 1px #34d2f588, 0 0 60px #34d2f530; background: #03080cd8; }
  #fx .panel .hlabel { top: -30px; }
  #fx .code { left: 1180px; top: 170px; width: 640px; height: 560px; padding: 22px 26px; overflow: hidden;
    font: 500 17px/1.5 ui-monospace, Menlo, monospace; color: #9fe6ff; white-space: pre; }
  #fx .code .cur { color: #ffffff; text-shadow: 0 0 10px #34d2f5; }
  #fx .mem { left: 860px; top: 150px; width: 960px; height: 720px; }
  #fx .mem img { position: absolute; left: 0; top: 0; width: 960px; height: 720px; object-fit: cover; filter: saturate(.9) contrast(1.05); }
  #fx .mem .ts { position: absolute; left: 18px; top: 16px; font: 600 24px ui-monospace, Menlo, monospace; color: #eef6fa;
    text-shadow: 0 0 12px #000; }
  #fx .mem .bar { position: absolute; left: 0; right: 0; bottom: -46px; height: 26px; }
  #fx .mem .found { position: absolute; border: 3px solid #ff9f0a; box-shadow: 0 0 24px #ff9f0a; opacity: 0; }
  #fx .mem .found span { position: absolute; left: -3px; top: -36px; font: 700 15px Orbitron; letter-spacing: .14em; color: #06121a;
    background: #ff9f0a; padding: 6px 10px 5px; white-space: nowrap; }
  #fx .radar { left: 1440px; top: 470px; width: 400px; height: 400px; border-radius: 50%; }
  #fx .read { position: absolute; left: 1440px; top: 890px; width: 400px; font: 600 14px Orbitron; letter-spacing: .14em; opacity: 0; }
  #fx .read div { display: flex; justify-content: space-between; padding: 5px 4px; border-bottom: 1px solid #34d2f522; color: #7fa3b5; }
  #fx .read div b { color: #eef6fa; font-weight: 700; }
  #fx .read div:nth-child(3) { border-bottom: 0; } #fx .read div:nth-child(3) b { color: #34d2f5; }
  #fx .read div:nth-child(4) { margin-top: 6px; }
  #fx .warn { position: absolute; left: 1440px; top: 400px; width: 400px; text-align: center; font: 700 16px Orbitron;
    letter-spacing: .26em; color: #ff5a3c; opacity: 0; }
  #fx .tagline { position: absolute; right: 72px; bottom: 36px; font: 600 12px Orbitron; letter-spacing: .3em; color: #4d6878; }
  #fx .fade { position: absolute; inset: 0; background: #000; opacity: 0; }
  `;
  const fx = {};
  const el = (cls, html = '', parent = null) => {
    const d = document.createElement('div');
    d.className = cls;
    d.innerHTML = html;
    (parent || fx.root).appendChild(d);
    return d;
  };
  function holo(target, label) {                          // corners, scan lines and a label on a page element
    if (!target) return;
    for (const k of 'abcd') { const c = document.createElement('i'); c.className = `hc ${k}`; target.appendChild(c); }
    const s = document.createElement('i'); s.className = 'scan'; target.appendChild(s);
    const l = document.createElement('i'); l.className = 'hlabel'; l.textContent = label; target.appendChild(l);
  }
  function build() {
    document.documentElement.classList.add('film');
    const st = document.createElement('style');
    st.textContent = css;
    document.head.appendChild(st);
    const view = document.querySelector('#stage > canvas');
    if (view) view.classList.add('view');
    holo(document.querySelector('.badge .bezel'), 'LEFT EAR · LIVE');
    holo(document.getElementById('tcam'), 'CROWN CAMERA');
    const r = document.createElement('div');
    r.id = 'fx';
    document.body.appendChild(r);
    fx.root = r;
    fx.fxc = document.createElement('canvas');
    fx.fxc.width = 1920; fx.fxc.height = 1080;
    r.appendChild(fx.fxc);
    fx.g = fx.fxc.getContext('2d');
    el('scrim');
    fx.code = el('panel code');
    holo(fx.code, 'GENERATING · rhythm.lua');
    fx.codeBody = el('body', '', fx.code);
    fx.mem = el('panel mem', '<img><div class="ts"></div><div class="found"><span>RED FLASK · TABLE · 14:02</span></div><canvas class="bar" width="960" height="26"></canvas>');
    holo(fx.mem, 'MEMORY · CROWN CAMERA');
    fx.radar = el('panel radar', '<canvas width="400" height="400"></canvas>');
    holo(fx.radar, 'TRACKING · FROM ABOVE');
    fx.read = el('read');
    fx.warn = el('warn', 'REAR LEFT · 4 M · CLOSING');
    fx.chapter = el('chapter', '<div class="num"><span></span><span class="tag"></span></div><div class="title"></div><div class="rule"></div>');
    fx.subs = el('subs');
    fx.cardEls = film.cards.map((c) => el(`card ${c.cls || ''}`, c.html));
    fx.tap = el('tap');
    el('tagline', 'SIMULATED HELMET · REAL FIRMWARE');
    fx.dark = el('dark');
    fx.fade = el('fade');
  }
  // The look: the helmet in the dark over a glowing floor grid (the room stays for the crown
  // camera, which still sees it), a cold rim light.
  function look() {
    const v = window.__view;
    if (!v || v.__look) return;
    v.__look = true;
    const rr = v.r, render = rr.render.bind(rr);
    const grid = v.room.group.children.find((o) => o.type === 'GridHelper');
    if (grid) {
      grid.material.vertexColors = false;
      grid.material.color.set(0x1b7f99);
      grid.material.transparent = true;
      grid.material.opacity = 0.55;
      grid.material.needsUpdate = true;
    }
    rr.render = (sc, cam) => {
      const main = cam === v.cam;
      if (main) for (const o of v.room.group.children) o.visible = o === grid;
      render(sc, cam);
      if (main) for (const o of v.room.group.children) o.visible = true;
    };
    rr.setClearColor(0x000000, 0);
    const L = v.sc.children.find((o) => o.isDirectionalLight);
    if (L) {
      const rim = new L.constructor(0x34d2f5, 0.9);
      rim.position.set(-200, 400, -900);
      v.sc.add(rim);
      const warm = new L.constructor(0xff9f0a, 0.35);
      warm.position.set(900, -100, 200);
      v.sc.add(warm);
    }
  }
  film.build = () => { build(); look(); };
  film.setMemory = (frames) => {
    film.frames = frames.map((b) => { const im = new Image(); im.src = `data:image/jpeg;base64,${b}`; return im; });
  };

  const ramp = (t, a, b, f = 300) => Math.max(0, Math.min(1, (t - a) / f, (b - t) / f));
  const ease = (a) => a * a * (3 - 2 * a);
  film.fadeOut = null;

  // ---------------------------------------------------------------- the rhythm game: the film taps along
  const play = { start: null, k: 1, up: null };
  function rhythm(ft) {
    if (!film.rhythm) return;
    if (play.start == null) {
      const e = film.events.find((x) => x.name === 'rhythm');
      if (!e) return;
      play.start = e.at - film.t0 - 4;                     // (the program's clock started just before it said so)
      play.beat = e.data.beat;
      play.seq = e.data.seq;
    }
    if (play.up != null && ft >= play.up) { film.tap(play.x, 186, false); play.up = null; }
    const due = play.start + play.k * play.beat;
    if (ft >= due && ft >= film.rhythm[0] && ft < film.rhythm[1]) {
      const lane = play.seq[(play.k - 1) % play.seq.length];
      play.x = [64, 120, 176][lane - 1];
      film.tap(play.x, 186, true);
      film.taps.push({ at: ft, x: play.x, y: 186 });
      play.up = ft + 70;
    }
    while (play.start + play.k * play.beat <= ft) play.k++;
  }

  // ---------------------------------------------------------------- drawing
  function ribbons(g, ft) {                               // speech as light: the wearer's in, Vega's out
    const you = film.captions.some((c) => ft >= c.from && ft < c.to - 500);
    const vega = film.lines.some((l) => l.start != null && ft >= l.start - film.t0 && ft < l.start - film.t0 + l.dur);
    if (!you && !vega) return;
    const col = you ? '52,210,245' : '255,170,70';
    for (let k = 0; k < 4; k++) {
      g.beginPath();
      for (let x = 0; x <= 1920; x += 12) {
        const u = x / 1920, dir = you ? 1 : -1;
        const env = Math.sin(Math.PI * u) ** 2;
        const y = 1000 - 40 * k + env * 38 * Math.sin(u * 14 + k * 1.7 - dir * ft / 140) * Math.sin(ft / 300 + k);
        if (x === 0) g.moveTo(x, y); else g.lineTo(x, y);
      }
      g.strokeStyle = `rgba(${col},${0.10 + 0.05 * k})`;
      g.lineWidth = 2;
      g.stroke();
    }
  }

  function cold(g, ft) {                                   // the ear lights igniting, one ring after another
    for (let i = 0; i < 3; i++) {
      const a = ft - (1000 + 350 * i);
      if (a < 0 || a > 2400) continue;
      const u = a / 2400;
      g.beginPath();
      g.arc(960, 520, 60 + 700 * ease(u), 0, Math.PI * 2);
      g.strokeStyle = `rgba(${i === 1 ? '255,159,10' : '52,210,245'},${(0.6 * (1 - u)).toFixed(3)})`;
      g.lineWidth = 3 - 2 * u;
      g.stroke();
    }
  }

  function codePanel(ft) {
    const c = film.code;
    const a = c ? ramp(ft, c[0], c[1] + 900, 400) : 0;
    fx.code.style.opacity = a.toFixed(3);
    if (!a) return;
    const lines = film.codeText.split('\n');
    const u = Math.max(0, Math.min(1, (ft - c[0]) / (c[1] - c[0])));
    const n = Math.floor(u * lines.length);
    const shown = lines.slice(Math.max(0, n - 22), n);
    fx.codeBody.innerHTML = shown.map((l, i) => i === shown.length - 1 ? `<span class="cur">${esc(l)}</span>` : esc(l)).join('\n');
    // sparks from the code to the ear
    const g = fx.g, bz = document.querySelector('.badge .bezel')?.getBoundingClientRect();
    if (bz && u > 0 && u < 1.05) {
      for (let k = 0; k < 26; k++) {
        const s = ((ft / 900 + k / 26) % 1);
        const x0 = 1180, y0 = 220 + (k * 37) % 480, x1 = bz.left + bz.width / 2, y1 = bz.top + bz.height / 2;
        const x = x0 + (x1 - x0) * ease(s), y = y0 + (y1 - y0) * s - 120 * Math.sin(Math.PI * s);
        g.fillStyle = `rgba(52,210,245,${(0.8 * (1 - s)).toFixed(3)})`;
        g.fillRect(x, y, 3, 3);
      }
    }
  }
  const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;');

  function memoryPanel(ft) {
    const m = film.memory;
    const a = m ? ramp(ft, m[0], m[2], 450) : 0;
    fx.mem.style.opacity = a.toFixed(3);
    if (!a || !film.frames.length) return;
    const fr = film.frames, img = fx.mem.querySelector('img');
    const u = Math.max(0, Math.min(1, (ft - m[0]) / (m[1] - m[0])));   // backwards through the day
    const i = Math.round((fr.length - 1) * (1 - ease(u)) * 0.999);
    const pick = u >= 1 ? film.memoryPick ?? Math.floor(fr.length * 0.55) : Math.min(fr.length - 1, Math.max(0, i));
    if (img.dataset.i !== String(pick)) { img.src = fr[pick].src; img.dataset.i = String(pick); }
    const mins = Math.round((18 * 60 + 41) - (18 * 60 + 41 - (14 * 60 + 2)) * ease(u));
    fx.mem.querySelector('.ts').textContent = `${String(Math.floor(mins / 60)).padStart(2, '0')}:${String(mins % 60).padStart(2, '0')}  ◂◂`;
    const bar = fx.mem.querySelector('.bar').getContext('2d');
    bar.clearRect(0, 0, 960, 26);
    for (let x = 0; x < 960; x += 24) { bar.fillStyle = '#34d2f544'; bar.fillRect(x, 8, 1, 10); }
    bar.fillStyle = '#34d2f5';
    bar.fillRect(0, 12, 960 * (1 - 0.72 * ease(u)), 2);
    bar.fillRect(960 * (1 - 0.72 * ease(u)) - 2, 2, 4, 22);
    const f = fx.mem.querySelector('.found');
    const b = film.memoryBox || [0.62, 0.55, 0.12, 0.2];
    Object.assign(f.style, { left: `${b[0] * 960}px`, top: `${b[1] * 720}px`, width: `${b[2] * 960}px`, height: `${b[3] * 720}px` });
    f.style.opacity = ramp(ft, m[1] + 150, m[2], 250).toFixed(3);
  }

  // The guardian: a bike (a marker) comes up from behind; the turret's own firmware tracks it, its
  // IMU holding the lock while the wearer glances away. Map and numbers are the firmware's live state.
  const BIKE = [[0, 250, -5200], [0.47, 700, -2600], [0.8, 1100, -900], [1, 1250, 900]];   // [u, x (+ left), z (+ ahead)] mm
  function bikeAt(ft) {
    const b = film.bike;
    if (!b || ft < b[0] || ft > b[1]) return null;
    const u = (ft - b[0]) / (b[1] - b[0]);
    let k = 0;
    while (k < BIKE.length - 2 && u > BIKE[k + 1][0]) k++;
    const [u0, x0, z0] = BIKE[k], [u1, x1, z1] = BIKE[k + 1];
    const f = (u - u0) / (u1 - u0);
    return { x: x0 + (x1 - x0) * f, z: z0 + (z1 - z0) * f };
  }
  function glance(ft) {                                   // the wearer looks right and back
    const gl = film.glance;
    if (!gl || ft <= gl[0] || ft >= gl[1]) return 0;
    const u = (ft - gl[0]) / (gl[1] - gl[0]);
    return 38 * (u < 0.3 ? ease(u / 0.3) : u > 0.7 ? ease((1 - u) / 0.3) : 1);
  }
  function guardRig() {                                   // once: the room's cart becomes the bike
    const v = window.__view;
    if (!v || v.__guard) return;
    v.__guard = true;
    const update = v.room.update.bind(v.room);
    v.room.update = (now) => {
      const ft = now - (film.t0 ?? 0), b = bikeAt(ft);
      if (b) v.room.cart.position.set(b.x, 0, b.z);
      else update(now);
      if (window.__sim && film.glance) window.__sim.base.yaw = glance(ft);
    };
  }
  const track = { on: false };
  function setTrack(on) {
    const box = document.getElementById('tTrack');
    if (!box || box.checked === on) return;
    box.checked = on;
    box.dispatchEvent(new Event('change'));
  }
  const trail = [];
  function guardian(ft) {
    const gd = film.guard;
    guardRig();
    if (film.track) {
      const want = ft >= film.track[0] && ft < film.track[1];
      if (want !== track.on) { track.on = want; setTrack(want); }
    }
    const a = gd ? ramp(ft, gd[0], gd[2], 500) : 0;
    fx.radar.style.opacity = fx.read.style.opacity = a.toFixed(3);
    const vw = window.__view, vc = document.querySelector('#stage > canvas');
    if (vw && vc) {                                        // the helmet left of the map: shift the picture, not the view
      const dx = Math.round(330 * ease(gd ? ramp(ft, gd[0] - 900, gd[2] + 900, 900) : 0));
      if (dx) vw.cam.setViewOffset(vc.width, vc.height, dx * vc.width / 1920, 0, vc.width, vc.height);
      else if (vw.cam.view?.enabled) vw.cam.clearViewOffset();
    }
    if (!a) { fx.warn.style.opacity = 0; return; }
    const g = fx.g;                                        // the ground going by (walking)
    for (let k = 0; k < 14; k++) {
      const z = ((k / 14) + ft / 2600) % 1, y = 700 + 380 * z * z;
      g.strokeStyle = `rgba(52,210,245,${(0.25 * z * a).toFixed(3)})`;
      g.lineWidth = 1;
      g.beginPath(); g.moveTo(0, y); g.lineTo(1920, y); g.stroke();
    }
    const tu = window.__probeTurret, sim = window.__sim, v = window.__view;
    const head = sim ? sim.pose.yaw : 0;                   // the head (the turret's IMU follows it)
    const tp = tu ? tu.pose() : { yaw: 0, pitch: 0 };      // the turret, relative to the head (servo)
    const mode = tu ? tu.mode() : 'off';
    const locked = mode === 'tracking';
    const b = bikeAt(ft);
    const hot = ft >= gd[1] && ft < gd[2] - 600;
    // the map, from above; up = the way you walk
    const c = fx.radar.querySelector('canvas').getContext('2d');
    const W = 400, cx = 200, cy = 170, S = 0.034;           // px per mm
    c.clearRect(0, 0, W, W);
    c.strokeStyle = '#34d2f540'; c.lineWidth = 1;
    c.fillStyle = '#34d2f580'; c.font = '600 11px Orbitron';
    for (const m of [1, 2, 3, 4, 5]) {
      c.beginPath(); c.arc(cx, cy, m * 1000 * S, 0, Math.PI * 2); c.stroke();
      if (m % 2) c.fillText(`${m} M`, cx + 4, cy + m * 1000 * S - 4);
    }
    c.beginPath(); c.moveTo(cx, 0); c.lineTo(cx, W); c.moveTo(0, cy); c.lineTo(W, cy); c.stroke();
    c.fillStyle = '#7fa3b5'; c.fillText('WALKING', cx - 30, 14);
    const dir = (deg, r) => [cx + Math.sin(deg * Math.PI / 180) * r, cy - Math.cos(deg * Math.PI / 180) * r];
    const w = head + tp.yaw;                                // where the camera looks, in the world
    const cone = c.createRadialGradient(cx, cy, 0, cx, cy, 230);
    cone.addColorStop(0, locked ? '#34d2f566' : '#34d2f533'); cone.addColorStop(1, '#34d2f500');
    c.fillStyle = cone;
    c.beginPath(); c.moveTo(cx, cy);
    c.arc(cx, cy, 230, (w - 90 - 26) * Math.PI / 180, (w - 90 + 26) * Math.PI / 180); c.closePath(); c.fill();
    if (b) {
      trail.push([b.x, b.z]);
      if (trail.length > 40) trail.shift();
      c.strokeStyle = '#ff9f0a66'; c.lineWidth = 2; c.beginPath();
      trail.forEach(([x, z], k) => (k ? c.lineTo : c.moveTo).call(c, cx - x * S, cy - z * S));
      c.stroke();
      const bx = cx - b.x * S, by = cy - b.z * S;
      c.fillStyle = hot ? '#ff5a3c' : '#ff9f0a';
      c.beginPath(); c.arc(bx, by, 8, 0, Math.PI * 2); c.fill();
      if (locked) {
        c.strokeStyle = hot ? `rgba(255,90,60,${(0.6 + 0.4 * Math.sin(ft / 90)).toFixed(3)})` : '#34d2f5';
        c.lineWidth = 2;
        c.strokeRect(bx - 15, by - 15, 30, 30);
      }
    } else trail.length = 0;
    c.save(); c.translate(cx, cy); c.rotate(head * Math.PI / 180);           // the head: turns as you glance
    c.fillStyle = '#eef6fa';
    c.beginPath(); c.moveTo(0, -20); c.lineTo(10, 8); c.lineTo(0, 3); c.lineTo(-10, 8); c.closePath(); c.fill();
    c.restore();
    const [hx, hy] = dir(head, 34);
    c.fillStyle = '#eef6fa'; c.font = '600 10px Orbitron'; c.fillText('HEAD', hx - 14, hy - 4);
    // the numbers: head (IMU) + turret (servo) = where the bike is
    const sgn = (d) => `${d >= 0 ? '+' : '−'}${Math.abs(d).toFixed(0)}°`;
    const wrap = (d) => ((d + 540) % 360) - 180;
    const dist = b ? Math.hypot(b.x, b.z) / 1000 : null;
    const rows = [['HEAD · IMU', sgn(head)], ['TURRET · SERVO', sgn(wrap(tp.yaw))],
      ['= BIKE BEARING', locked ? sgn(wrap(w)) : '—'], ['LOCK', locked ? 'HELD' : mode === 'target lost' ? 'LOST' : '—']];
    const html = rows.map(([k, x]) => `<div><span>${k}</span><b>${x}</b></div>`).join('');
    if (fx.read.innerHTML !== html) fx.read.innerHTML = html;
    if (b) fx.warn.textContent = `REAR LEFT · ${dist.toFixed(1)} M · CLOSING`;
    fx.warn.style.opacity = (hot ? ramp(ft, gd[1], gd[2] - 600, 200) : 0).toFixed(3);
    // in 3D: the bike as a marker, and the line the turret's camera holds on it
    const view = document.querySelector('#stage > canvas');
    if (b && v && view) {
      const t = v.room.targets[1], r = view.getBoundingClientRect();
      const to2d = (p) => { const q = p.clone().project(v.cam); return q.z < 1 ? [r.left + (q.x + 1) / 2 * r.width, r.top + (1 - q.y) / 2 * r.height] : null; };
      const P = v.room.where(t), m = to2d(P), o = to2d(v.tcam.getWorldPosition(P.clone()));
      if (m) {
        const col = hot ? '255,90,60' : '255,159,10';
        const glow = g.createRadialGradient(m[0], m[1], 0, m[0], m[1], 46);
        glow.addColorStop(0, `rgba(${col},${(0.9 * a).toFixed(3)})`); glow.addColorStop(1, `rgba(${col},0)`);
        g.fillStyle = glow; g.beginPath(); g.arc(m[0], m[1], 46, 0, Math.PI * 2); g.fill();
        g.fillStyle = `rgba(255,240,220,${a.toFixed(3)})`; g.beginPath(); g.arc(m[0], m[1], 7, 0, Math.PI * 2); g.fill();
        g.font = '700 13px Orbitron'; g.fillStyle = `rgba(${col},${a.toFixed(3)})`;
        g.fillText(`BIKE · ${dist.toFixed(1)} M`, m[0] + 18, m[1] - 14);
        if (o && locked) {
          g.strokeStyle = `rgba(52,210,245,${(0.7 * a).toFixed(3)})`; g.lineWidth = 2; g.setLineDash([10, 8]);
          g.lineDashOffset = -ft / 30;
          g.beginPath(); g.moveTo(o[0], o[1]); g.lineTo(m[0], m[1]); g.stroke();
          g.setLineDash([]);
        }
      }
    }
  }

  film.afterFrame.push((t) => {
    if (!fx.root) return;
    const ft = t - (film.t0 ?? 0);
    const g = fx.g;
    g.clearRect(0, 0, 1920, 1080);
    fx.dark.style.opacity = Math.max(0, 1 - ft / 3200).toFixed(3);
    document.documentElement.style.setProperty('--lift', Math.min(1, 0.25 + ft / 4500).toFixed(3));
    cold(g, ft);
    ribbons(g, ft);
    film.cards.forEach((c, i) => { fx.cardEls[i].style.opacity = ramp(ft, c.from, c.to, c.fade ?? 500).toFixed(3); });
    const ch = film.chapters.find((c) => ft >= c.from - 400 && ft < c.to + 400);
    if (ch) {
      fx.chapter.querySelector('.num span').textContent = ch.num;
      const tag = fx.chapter.querySelector('.tag');
      tag.textContent = ch.tag || '';
      tag.style.display = ch.tag ? '' : 'none';
      fx.chapter.querySelector('.title').textContent = ch.title;
      fx.chapter.querySelector('.rule').style.width = `${Math.min(1, (ft - ch.from) / 700) * 420}px`;
      fx.chapter.style.opacity = ramp(ft, ch.from, ch.to, 400).toFixed(3);
    } else fx.chapter.style.opacity = 0;
    // captions: the wearer's, Vega's (as its audio plays) and the narrator's
    const items = [];
    for (const c of film.captions) if (ft >= c.from - 200 && ft < c.to + 250) items.push({ who: 'YOU', text: c.text, a: ramp(ft, c.from, c.to, 200), cls: 'you' });
    for (const l of film.lines) {
      if (l.start == null) continue;
      const a0 = l.start - film.t0, b0 = a0 + l.dur + 450;
      if (ft >= a0 - 200 && ft < b0 + 250) items.push({ who: 'VEGA', text: l.text, a: ramp(ft, a0, b0, 200), cls: 'vega', lat: l.lat });
    }
    for (const c of film.narr) if (ft >= c.from - 200 && ft < c.to + 250) items.push({ who: '', text: c.text, a: ramp(ft, c.from, c.to, 300), cls: 'narr' });
    const html = items.slice(-2).map((x) => `<div class="line ${x.cls}" style="opacity:${x.a.toFixed(3)}">${x.who ? `<div class="who">${x.who}${x.lat ? `<span class="lat">▸ ${x.lat}</span>` : ''}</div>` : ''}<div class="text">${x.text}</div></div>`).join('');
    if (fx.subs.innerHTML !== html) fx.subs.innerHTML = html;
    // the ear, large while its screen is the point
    const bd = document.querySelector('.badge');
    if (bd) {
      bd.style.opacity = Math.max(0, Math.min(1, (ft - 2600) / 900)).toFixed(3);
      let a = 0;
      for (const [f, to] of film.big) a = Math.max(a, ramp(ft, f, to, 700));
      const e = ease(a);
      bd.style.transform = e ? `translateY(${(-30 * e).toFixed(1)}px) scale(${(1 + 1.05 * e).toFixed(3)})` : '';
    }
    const tc = document.getElementById('tcam');
    if (tc) {
      let a = 0;
      for (const [f, to] of film.inset) a = Math.max(a, ramp(ft, f, to, 700));
      tc.style.right = `${(72 - (1 - ease(a)) * 800).toFixed(1)}px`;
    }
    rhythm(ft);
    const cv = document.getElementById('left');
    const tp = [...film.taps].reverse().find((x) => ft >= x.at - 120 && ft < x.at + 600);
    if (cv && tp) {
      const r = cv.getBoundingClientRect();
      fx.tap.style.left = `${(r.left + (60 + tp.x) / 360 * r.width).toFixed(1)}px`;
      fx.tap.style.top = `${(r.top + (60 + tp.y) / 360 * r.height).toFixed(1)}px`;
      const u = (ft - tp.at + 120) / 720;
      fx.tap.style.opacity = (u < 0.2 ? u / 0.2 : Math.max(0, 1 - (u - 0.2) / 0.8)).toFixed(3);
      fx.tap.style.transform = `scale(${(0.8 + 0.5 * u).toFixed(3)})`;
    } else fx.tap.style.opacity = 0;
    codePanel(ft);
    memoryPanel(ft);
    guardian(ft);
    fx.fade.style.opacity = film.fadeOut ? Math.max(0, Math.min(1, (ft - film.fadeOut) / 700)).toFixed(3) : 0;
  });
})();
