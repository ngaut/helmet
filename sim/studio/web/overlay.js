// The film's layout, captions and cards (sim/studio/web/film.py), on top of the simulator's
// virtual mode (sim/web/virtual.js, loaded first).
// SPDX-License-Identifier: Apache-2.0
(() => {
  const film = window.__virtual;
  // ---------------------------------------------------------------- layout and captions
  film.cards = [];        // {from, to, html, cls}
  film.chapters = [];     // {from, to, num, title}
  film.captions = [];     // wearer: {from, to, text}
  film.notes = [];        // {from, to, text} small callouts
  film.big = [];          // [from, to]: the badge's screen large (what it shows is the point)
  film.taps = [];         // {at, x, y}: a finger on the badge's canvas (x, y in its 240 x 240)
  const css = `
  @font-face { font-family: Sora; src: url(/film/fonts/Sora.ttf); font-weight: 100 900; }
  @font-face { font-family: Orbitron; src: url(/film/fonts/Orbitron.ttf); font-weight: 400 900; }
  html.film, html.film body { overflow: hidden; }
  html.film body { display: block; width: 1920px; height: 1080px; background: #07090c; }
  html.film header, html.film footer, html.film .facts, html.film .hint, html.film .stage .tag,
  html.film .stage .visorbar, html.film .drop { display: none !important; }
  html.film main { display: block; position: absolute; inset: 0; }
  html.film .stage { position: absolute; inset: 0; border: 0; background: radial-gradient(ellipse at 45% 45%, #1b232c 0%, #07090c 72%); }
  html.film .badge { position: absolute; padding: 0; z-index: 5; gap: 14px; width: auto; }
  html.film .badge:first-of-type { left: 64px; bottom: 70px; }
  html.film .badge:last-of-type { left: 64px; bottom: 70px; display: none; }
  html.film .badge h2 { order: 2; font: 600 14px Sora; letter-spacing: .26em; color: #8a99a8; }
  html.film .bezel { width: 300px; padding: 15px; }
  html.film .tcam { width: 640px; height: 480px; right: 64px; top: 64px; border: 1px solid #3c4a58; border-radius: 10px;
    box-shadow: 0 24px 60px #000c; overflow: hidden; transition: none; }
  html.film .tcam .cap, html.film .tcam .rec { font: 500 15px Sora; letter-spacing: .04em; }
  html.film .tcam .cap { left: 14px; bottom: 12px; }
  html.film .tcam .rec { right: 14px; top: 12px; }
  #fx { position: fixed; inset: 0; z-index: 20; pointer-events: none; font-family: Sora, sans-serif; color: #eef3f7; }
  #fx .chapter { position: absolute; left: 64px; top: 60px; opacity: 0; }
  #fx .chapter .num { font: 600 16px Sora; letter-spacing: .32em; color: #34d2f5; }
  #fx .chapter .title { font: 600 40px/1.15 Sora; margin-top: 10px; letter-spacing: -.01em; max-width: 760px; }
  #fx .scrim { position: absolute; left: 0; right: 0; bottom: 0; height: 300px;
    background: linear-gradient(180deg, #05070a00 0%, #05070a99 55%, #05070ad0 100%); }
  #fx .subs { position: absolute; left: 420px; right: 420px; bottom: 74px; display: flex; flex-direction: column; gap: 18px; align-items: center; }
  #fx .line { opacity: 0; text-align: center; max-width: 1080px; }
  #fx .who { font: 600 14px Sora; letter-spacing: .28em; color: #8a99a8; display: flex; gap: 12px; align-items: center; justify-content: center; }
  #fx .who .lat { font: 600 13px Sora; letter-spacing: .04em; color: #06121a; background: #34d2f5; border-radius: 12px; padding: 2px 10px; }
  #fx .text { font: 400 32px/1.3 Sora; margin-top: 8px; text-shadow: 0 2px 14px #000; }
  #fx .line.vega .text { color: #bdefff; }
  #fx .note { position: absolute; font: 500 17px/1.35 Sora; color: #cfe3ee; background: #0c141bcc; border: 1px solid #24425166;
    border-radius: 10px; padding: 10px 16px; opacity: 0; max-width: 520px; }
  #fx .card { position: absolute; inset: 0; display: flex; flex-direction: column; align-items: center; justify-content: center;
    text-align: center; opacity: 0; background: radial-gradient(ellipse at 50% 45%, #0e151ccc, #05070acc 75%); }
  #fx .card.clear { background: none; }
  #fx .card.title { align-items: flex-start; text-align: left; padding-left: 110px;
    background: linear-gradient(90deg, #05070ae0 0%, #05070a99 30%, #05070a00 52%); }
  #fx .card.title h2 { line-height: 1.4; }
  #fx .card h1 { font: 700 84px Orbitron; letter-spacing: .08em; margin: 0; }
  #fx .card h2 { font: 400 30px Sora; color: #a9c3d2; margin: 18px 0 0; }
  #fx .card ul { list-style: none; padding: 0; margin: 34px 0 0; font: 400 24px/1.6 Sora; color: #cfe0ea; }
  #fx .card ul li b { color: #34d2f5; font-weight: 600; }
  #fx .card .small { font: 400 17px/1.5 Sora; color: #7d8f9e; margin-top: 30px; max-width: 1200px; }
  #fx .tagline { position: absolute; right: 64px; bottom: 40px; font: 500 14px Sora; letter-spacing: .12em; color: #6f8292; text-align: right; }
  #fx .fade { position: absolute; inset: 0; background: #000; opacity: 0; }
  #fx .card.later h2 { font: 600 44px Sora; color: #eef3f7; text-shadow: 0 2px 18px #000; }
  #fx .tap { position: absolute; width: 56px; height: 56px; margin: -28px 0 0 -28px; border-radius: 50%;
    border: 3px solid #ffffffd0; background: #ffffff40; opacity: 0; }
  html.film .badge { transform-origin: 0 100%; }
  `;
  const fx = { root: null };
  function build() {
    document.documentElement.classList.add('film');
    const st = document.createElement('style');
    st.textContent = css;
    document.head.appendChild(st);
    const r = document.createElement('div');
    r.id = 'fx';
    r.innerHTML = '<div class="scrim"></div><div class="chapter"><div class="num"></div><div class="title"></div></div><div class="subs"></div>'
      + '<div class="tagline">SIMULATED HELMET · REAL FIRMWARE · REAL ANSWERS</div><div class="tap"></div><div class="fade"></div>';
    document.body.appendChild(r);
    fx.root = r;
    fx.chapter = r.querySelector('.chapter');
    fx.subs = r.querySelector('.subs');
    fx.fade = r.querySelector('.fade');
    fx.tap = r.querySelector('.tap');
    fx.cardEls = film.cards.map((c) => {
      const d = document.createElement('div');
      d.className = `card ${c.cls || ''}`;
      d.innerHTML = c.html;
      r.insertBefore(d, fx.fade);
      return d;
    });
    fx.noteEls = film.notes.map((n) => {
      const d = document.createElement('div');
      d.className = 'note';
      d.style.cssText += n.style || '';
      d.innerHTML = n.text;
      r.appendChild(d);
      return d;
    });
  }
  film.build = build;
  film.afterFrame.push((t) => overlay(t));
  const ramp = (t, a, b, f = 300) => Math.max(0, Math.min(1, (t - a) / f, (b - t) / f));
  film.fadeOut = null;
  function overlay(t) {
    if (!fx.root) return;
    const ft = t - (film.t0 ?? 0);
    film.cards.forEach((c, i) => { fx.cardEls[i].style.opacity = ramp(ft, c.from, c.to, c.fade ?? 500).toFixed(3); });
    film.notes.forEach((n, i) => { fx.noteEls[i].style.opacity = ramp(ft, n.from, n.to, 300).toFixed(3); });
    const ch = film.chapters.find((c) => ft >= c.from - 400 && ft < c.to + 400);
    if (ch) {
      fx.chapter.querySelector('.num').textContent = ch.num;
      fx.chapter.querySelector('.title').textContent = ch.title;
      fx.chapter.style.opacity = ramp(ft, ch.from, ch.to, 400).toFixed(3);
    } else fx.chapter.style.opacity = 0;
    // captions: the wearer's (film.py's timing) and Vega's (when its audio really plays)
    const items = [];
    for (const c of film.captions) if (ft >= c.from - 200 && ft < c.to + 250) items.push({ who: 'YOU', text: c.text, a: ramp(ft, c.from, c.to, 200), cls: 'you' });
    for (const l of film.lines) {
      if (l.start == null) continue;
      const a = l.start - film.t0, b = a + l.dur + 450;
      if (ft >= a - 200 && ft < b + 250) items.push({ who: 'VEGA', text: l.text, a: ramp(ft, a, b, 200), cls: 'vega', lat: l.lat });
    }
    const html = items.slice(-2).map((x) => `<div class="line ${x.cls}" style="opacity:${x.a.toFixed(3)}"><div class="who">${x.who}${x.lat ? `<span class="lat">${x.lat}</span>` : ''}</div><div class="text">${x.text}</div></div>`).join('');
    if (fx.subs.innerHTML !== html) fx.subs.innerHTML = html;
    const bd = document.querySelector('.badge');
    if (bd && film.badgeFrom != null) bd.style.opacity = Math.max(0, Math.min(1, (ft - film.badgeFrom) / 600)).toFixed(3);
    if (bd) {                                      // the badge large while its screen is the point
      let a = 0;
      for (const [f, to] of film.big) a = Math.max(a, ramp(ft, f, to, 600));
      const e = a * a * (3 - 2 * a);
      bd.style.transform = e ? `translateY(${(-40 * e).toFixed(1)}px) scale(${(1 + 1.1 * e).toFixed(3)})` : '';
    }
    const cv = document.getElementById('left');     // a finger on it: a ring where it touches
    const tp = film.taps.find((x) => ft >= x.at - 120 && ft < x.at + 600);
    if (cv && tp) {
      const r = cv.getBoundingClientRect();
      fx.tap.style.left = `${(r.left + (60 + tp.x) / 360 * r.width).toFixed(1)}px`;
      fx.tap.style.top = `${(r.top + (60 + tp.y) / 360 * r.height).toFixed(1)}px`;
      const u = (ft - tp.at + 120) / 720;
      fx.tap.style.opacity = (u < 0.2 ? u / 0.2 : Math.max(0, 1 - (u - 0.2) / 0.8)).toFixed(3);
      fx.tap.style.transform = `scale(${(0.8 + 0.5 * u).toFixed(3)})`;
    } else fx.tap.style.opacity = 0;
    const tc = document.getElementById('tcam');
    if (tc && film.inset) {
      const a = ramp(ft, film.inset[0], film.inset[1], 700);
      const e = a * a * (3 - 2 * a);
      tc.style.right = `${(64 - (1 - e) * 760).toFixed(1)}px`;
    }
    fx.fade.style.opacity = film.fadeOut ? Math.max(0, Math.min(1, (ft - film.fadeOut) / 700)).toFixed(3) : 0;
  }
})();
