"""The helmet's concept film: what it does today, and what comes next, shot in the web simulator.

Like film.py (and on its machinery: sim/web/virtual.js, the page on a virtual clock with Vega's
recorded answers), with a futuristic look (concept.js) and a narrator, and three scenes of what is
next, marked on screen: a program made on request (PROTOTYPE: the badge runs it), the crown camera's
memory and a guardian mode (CONCEPT). Today's scenes keep the real firmware and the real answers.

    python3 sim/studio/web/concept.py <work>     work/: audio/<id>.wav, helmet_model.bin
    STILLS=10,30 ...                              stills at those seconds only
    SPAN=0:2200 ... & SPAN=2200:99999 ...; MIX=1 ...   in two halves side by side (one per CPU), then joined

Needs Google Chrome + Playwright, ffmpeg, numpy, soundfile.
"""
import asyncio
import base64
import json
import math
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent))
import film as F                                      # noqa: E402 (the first film: its helpers)

HERE, ROOT, studio = F.HERE, F.ROOT, F.studio
FPS, W, H, SR, ASR_MS = F.FPS, F.W, F.H, F.SR, F.ASR_MS
BEAT = 0.6                                            # 100 bpm: the music and the badge's game

SUBS = dict(F.SUBS, **{
    "w10": "Make me a rhythm game.", "v10": "Here it is. Tap with the beat.",
    "w11": "Where did I leave the red flask?", "v11": "On the table, at two oh two.",
    "v12": "Bike behind you, on your left.",
})
F.SUBS.update(SUBS)                                   # (F.with_text looks the lines up there)
NARR = {
    "n0": "Some tools you hold. This one, you wear.",
    "n1": "It listens. It answers. It acts.",
    "n2": "An eye on the crown. It looks wherever you ask.",
    "n3": "Its ears are screens. It shows you. It asks you. And it waits for your answer.",
    "n4": "Describe it. Wear it.",
    "n5": "What it sees, it can remember.",
    "n6": "And when you can't look back, it does.",
}
RHYTHM = (HERE / "rhythm.lua").read_text()
TITLE = """<div class="logo">HELMET OS</div><div class="sub">A helmet that listens, sees and answers.</div>"""
END = """<div class="logo">HELMET OS</div>
<div class="sub">Talk to it. It looks, it shows, it asks, it acts.</div>
<div class="small">Filmed in the helmet's simulator: its own firmware in WebAssembly, the helmet from its CAD model.
Today's scenes replay the assistant's real answers with their measured timing.
Scenes marked PROTOTYPE or CONCEPT show what comes next.</div>"""


def turn(i, w, first, steps):
    return {"id": i, "heard": SUBS[w], "asr": ASR_MS, "steps": F.with_text(steps, [f"{(ASR_MS + first) / 1000:.2f} s" if first else None])}


def plan(dur):
    """The film's timeline (s): presses, taps, skips, narration, chapters, cards, the turns."""
    p = {"presses": [], "captions": [], "narr": [], "chapters": [], "cards": [], "turns": [], "taps": [],
         "skips": [], "big": [], "inset": [], "marks": {}}
    T = {t["w"]: t for t in F.TURNS}

    def narrate(k, at):
        p["narr"].append({"id": k, "from": at * 1000, "to": (at + dur[k] + 0.4) * 1000, "text": NARR[k]})
        return at + dur[k]

    def press(w, at):
        speak = at + 0.25
        release = speak + dur[w] + 0.2
        p["presses"].append((at, release))
        p["captions"].append({"id": w, "from": speak * 1000, "to": (release + 0.6) * 1000, "text": SUBS[w]})
        return release

    def chapter(num, title, a, b, tag=None):
        p["chapters"].append({"from": a * 1000, "to": b * 1000, "num": num, "title": title, "tag": tag})

    # 0 cold open: the helmet out of the dark, the ear lights, the title
    narrate("n0", 1.4)
    p["cards"].append({"from": 4200, "to": 8200, "html": TITLE, "cls": "title", "fade": 700})
    t = 8.6
    # 1 talk to it (the first film's first answer)
    s = t
    r = press("w1", t)
    p["turns"].append(turn(1, "w1", T["w1"]["first"], T["w1"]["steps"]))
    end = r + (ASR_MS + T["w1"]["first"]) / 1000 + dur["v1a"] + dur["v1b"] + 0.2
    end = narrate("n1", end + 0.5)
    chapter("01", "Talk to it", s - 0.3, end)
    p["marks"]["s1"] = (s, r, end)
    # 2 it looks (the turret to the table, and what is on it); the camera's frames are kept for 5
    t = end + 1.2
    s = t
    t = narrate("n2", t) + 0.5
    r = press("w3", t)
    p["turns"].append(turn(2, "w3", T["w3"]["first"], T["w3"]["steps"]))
    end = r + (ASR_MS + 2414) / 1000 + dur["v3b"] + 0.8
    chapter("02", "It sees where you ask", s - 0.3, end)
    p["inset"].append(((r - 0.4) * 1000, (end + 0.5) * 1000))
    p["marks"]["s2"] = (s, r, end)
    p["memory_from"], p["memory_to"] = r + 0.3, end
    # 3 the ears: a timer, then questions (tap one, say the other), the visor opens
    t = end + 1.2
    s = t
    t = narrate("n3", t) + 0.6
    r = press("w7", t)
    p["turns"].append(turn(3, "w7", 1280, T["w7"]["steps"]))
    shown = r + (ASR_MS + 867) / 1000
    v7_end = r + (ASR_MS + 1280) / 1000 + dur["v7"]
    skip_at = v7_end + 1.3
    left = 2.6
    p["skips"].append((skip_at, (F.TIMER_S - (skip_at - shown) - left) * 1000))
    p["cards"].append({"from": (skip_at - 0.15) * 1000, "to": (skip_at + 1.7) * 1000, "cls": "later",
                       "html": "<div>Three minutes later</div>", "fade": 250})
    t = skip_at + left + 1.8
    r = press("w8", t)
    p["turns"].append(turn(4, "w8", 0, T["w8"]["steps"]))
    shown = r + (ASR_MS + 854) / 1000
    tap = shown + 2.7
    p["taps"] += [(tap, *F.TAP_LOVE, True), (tap + 0.08, *F.TAP_LOVE, False)]
    r2 = press("w9", tap + 2.2)
    visor = r2 + (ASR_MS + 520) / 1000
    end = r2 + (ASR_MS + 638) / 1000 + dur["v9"] + 1.4
    chapter("03", "Its ears are screens", s - 0.3, end)
    p["big"].append(((s + 1.0) * 1000, (r2 + 0.9) * 1000))
    p["marks"]["s3"] = (s, r, visor, end)
    # 4 PROTOTYPE: a program on request (the code streams in; the badge runs it; the film taps along)
    t = end + 1.2
    s = t
    r = press("w10", t)
    code_at, run_at = 900, 3600
    p["turns"].append(turn(5, "w10", 0, [{"at": run_at, "script": RHYTHM}, {"at": run_at + 300, "say": "v10"}]))
    p["code"] = ((r + code_at / 1000) * 1000, (r + run_at / 1000 + 0.3) * 1000)
    play_from = r + (ASR_MS + run_at) / 1000 + dur["v10"] + 0.2
    end = narrate("n4", play_from + 3.0) + 2.6
    p["rhythm"] = (play_from * 1000, (end - 0.6) * 1000)
    p["home_at"] = end + 0.4                          # the badge back on its home screen
    chapter("04", "Say it, and it exists", s - 0.3, end, "PROTOTYPE")
    p["big"].append(((s + 0.4) * 1000, (end - 0.2) * 1000))
    # 5 CONCEPT: the crown camera's memory, played back to when the flask was seen
    t = end + 1.2
    s = t
    r = press("w11", t)
    scrub = (r + 0.5, r + 3.2)
    p["turns"].append(turn(6, "w11", 0, [{"at": int((scrub[1] - r) * 1000) + 300, "say": "v11"}]))
    v11_end = scrub[1] + 0.3 + ASR_MS / 1000 + dur["v11"]
    end = narrate("n5", v11_end + 0.6) + 1.2
    p["memory"] = (scrub[0] * 1000, scrub[1] * 1000, (end - 0.3) * 1000)
    chapter("05", "It remembers what it saw", s - 0.3, end, "CONCEPT")
    # 6 CONCEPT: guardian: walking; the turret looks back and its firmware tracks a bike coming up on
    # the left, holding the lock (IMU feed-forward) while the wearer glances right
    t = end + 1.2
    s = t
    t = narrate("n6", t + 0.4) + 0.3
    warn = 5.6                                   # Vega speaks: the bike about 2 m behind
    p["turns"].append({"id": 7, "heard": "", "asr": 0, "steps": [
        {"at": 0, "cmd": "turret_aim", "args": {"yaw": -176, "pitch": -4}},
        {"at": int(warn * 1000), "say": "v12", "text": SUBS["v12"]},
        {"at": int((warn + dur["v12"] + 1.4) * 1000), "cmd": "turret_home"}]})
    end = t + warn + dur["v12"] + 2.6
    p["guard"] = (s * 1000, (t + warn) * 1000, end * 1000)
    p["guard_turn"] = t
    p["bike"] = ((t + 0.3) * 1000, (t + 9.3) * 1000)
    p["glance"] = ((t + 2.4) * 1000, (t + 4.9) * 1000)
    p["track"] = ((t + 1.2) * 1000, (t + warn + dur["v12"] + 1.2) * 1000)
    chapter("06", "It watches your back", s - 0.3, end, "CONCEPT")
    # end card
    outro = end + 0.6
    total = outro + 8.0
    p["cards"].append({"from": outro * 1000, "to": (total + 2) * 1000, "html": END, "cls": "end", "fade": 900})
    p.update(outro=outro, total=total)
    return p


def keyframes(p):
    """The 3D view (time, yaw, pitch, dist, target y[, target z]): slow, close, from the side of what moves."""
    m = p["marks"]
    s1, s2, s3 = m["s1"], m["s2"], m["s3"]
    TUR = 148
    g = p["guard_turn"]
    return [
        (0.0, 1.05, 0.10, 1250, 20), (8.0, 0.80, 0.16, 980, 20),
        (s1[1] + 3.0, 0.60, 0.18, 900, 15), (s1[2], 0.45, 0.20, 960, 20),
        # 2: onto the turret as it swings to the table
        (s2[1] - 0.2, 0.55, 0.30, 700, TUR - 20), (s2[1] + 0.5, 0.40, 0.40, 520, TUR),
        (s2[1] + 1.4, 0.80, 0.34, 520, TUR), (s2[2], 0.86, 0.30, 560, TUR - 10),
        # 3: the left side, where the ear is; then to the front as the visor opens
        (s3[0] + 0.8, 1.38, 0.08, 680, -15), (s3[2] - 0.6, 1.28, 0.10, 700, -10),
        (s3[2] + 0.1, 0.30, 0.10, 720, 20), (s3[3], 0.36, 0.12, 780, 25),
        # 4, 5: a slow orbit on the left side (the ear's game, then the camera's memory)
        (s3[3] + 2.0, 1.30, 0.12, 760, 0), (p["memory"][0] / 1000, 1.00, 0.24, 820, 60),
        (p["memory"][2] / 1000, 0.70, 0.28, 760, 90),
        # 6: from behind and above, as the turret turns round
        # 6: high, in front on the right, looking back over the helmet: the bike comes up behind it
        (g - 1.0, -0.35, 0.40, 2000, -100, -500), (g + 1.6, -0.40, 0.42, 4300, -300, -1300),
        (p["guard"][2] / 1000, 0.15, 0.48, 4100, -300, -900),
        (p["outro"], 1.10, 0.18, 1150, 20), (p["total"] + 1, 1.30, 0.16, 1400, 20)]


async def shoot(work, p, voices16, stills, out, span=None):
    """span (a, b): draw frames a..b-1 only (to silent_<a>.mp4); the run before a is simulated, not drawn."""
    from playwright.async_api import async_playwright
    k = keyframes(p)
    total_frames = int(p["total"] * FPS)
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path=F.CHROME, args=["--enable-unsafe-swiftshader", "--use-angle=swiftshader",
                                                                     "--autoplay-policy=no-user-gesture-required"])
        page = await b.new_page(viewport={"width": W, "height": H})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        await page.add_init_script(path=str(ROOT / "sim" / "web" / "virtual.js"))
        await page.add_init_script(script=F.preload())
        await page.add_init_script(path=str(HERE / "concept.js"))
        await page.route("**/*", lambda r: F.route(r, work))
        await page.goto("http://localhost:8765/sim/")
        for _ in range(240):
            if await page.evaluate("!!(window.__sim && window.__sim.ready && window.__view && window.__view.loaded)"):
                break
            await asyncio.sleep(0.5)
        else:
            raise SystemExit(f"page did not load: {errors[:3]}")
        for kk, v in voices16.items():
            await page.evaluate("([k, b]) => __film.setVoice(k, b)", [kk, base64.b64encode(v.tobytes()).decode()])
        keys = ("turns", "captions", "narr", "chapters", "cards", "inset", "big", "code", "rhythm", "memory", "guard",
                "bike", "glance", "track")
        await page.evaluate("(p) => { Object.assign(__film, p); __film.build(); }",
                            {**{kk: p[kk] for kk in keys}, "taps": [{"at": a * 1000, "x": x, "y": y} for a, x, y, d in p["taps"] if d],
                             "codeText": RHYTHM})
        for _ in range(60):
            await page.evaluate("__film.run(1000)")
            if await page.evaluate("__sim.link === 3 && __sim.visor === 'closed' && __sim.turretNode === 'online'"):
                break
        await page.evaluate("__film.run(1500)")
        print("setup:", await page.evaluate("[__sim.link, __sim.visor, __sim.turretNode, __film.log.join('; ')]"), flush=True)
        await page.evaluate("__film.t0 = __film.now()")

        events = sorted([(a, "Space", True) for a, _ in p["presses"]] + [(b_, "Space", False) for _, b_ in p["presses"]]
                        + [(a, "tap", (x, y, d)) for a, x, y, d in p["taps"]] + [(a, "skip", ms) for a, ms in p["skips"]]
                        + [(p["guard_turn"], "turn", None), (p["home_at"], "home", None)], key=lambda e: e[0])
        want = {int(f * FPS) for f in stills}
        name = f"silent_{span[0]:05d}" if span else "silent"
        memory = []
        ff = None
        dt = 1000 / FPS
        for i in range(total_frames):
            t = i / FPS
            while events and events[0][0] <= t:
                _, code, arg = events.pop(0)
                if code == "tap":
                    await page.evaluate("([x, y, d]) => __film.tap(x, y, d)", list(arg))
                elif code == "skip":
                    await page.evaluate("(ms) => __film.skip(ms)", arg)
                elif code == "turn":                  # a turn of Vega's own (no press): the guardian
                    await page.evaluate("__film.runNext()")
                elif code == "home":
                    await page.evaluate("__film.program('use \"home\"; ')")
                else:
                    await page.evaluate("([c, d]) => __film.key(c, d)", [code, arg])
            if t >= p["outro"] - 0.2 and not getattr(shoot, "faded", False):
                await page.evaluate(f"__film.fadeOut = {(p['total'] - 0.8) * 1000}")
                shoot.faded = True
            grab = p["memory_from"] <= t <= p["memory_to"] and i % 6 == 0
            if span and i >= span[1]:
                break
            draw = (not stills and (not span or i >= span[0])) or grab or any(0 <= w_ - i <= 1 for w_ in want)
            await page.evaluate("([d, c, w]) => __film.frame(d, c, w)", [dt, F.camera(k, t), draw])
            if grab:                                                        # what the crown camera saw
                box = await page.evaluate("(() => { const r = document.getElementById('tcam').getBoundingClientRect(); return [r.x, r.y, r.width, r.height]; })()")
                if box[2] > 10 and 0 <= box[0] < W:
                    shot = await page.screenshot(type="jpeg", quality=80, clip={"x": box[0], "y": box[1], "width": box[2], "height": box[3]})
                    memory.append(base64.b64encode(shot).decode())
            if memory and t > p["memory_to"] and not getattr(shoot, "remembered", False):
                await page.evaluate("(m) => __film.setMemory(m)", memory)
                shoot.remembered = True
            if stills:
                if i in want:
                    (out / f"still_{t:.1f}.jpg").write_bytes(await page.screenshot(type="jpeg", quality=92))
                    print("still", t, flush=True)
                    want.discard(i)
                    if not want:
                        break
                continue
            if span and i < span[0]:
                continue
            if ff is None:
                ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS),
                                       "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                                       "-pix_fmt", "yuv420p", "-r", str(FPS), str(out / f"{name}.part.mp4")], stdin=subprocess.PIPE)
            ff.stdin.write(await page.screenshot(type="jpeg", quality=92))
            if i % 300 == 0:
                print(f"frame {i}/{total_frames} ({t:.1f} s)", flush=True)
        if ff:
            ff.stdin.close()
            ff.wait()
            (out / f"{name}.part.mp4").rename(out / f"{name}.mp4")
        log = await page.evaluate("({lines: __film.lines, cmds: __film.cmdLog, t0: __film.t0, log: __film.log, "
                                  "events: __film.events, skips: __film.skips})")
        print("page errors:", errors[:5], flush=True)
        await b.close()
    return log


def music(total):
    """A dark pulse at 100 bpm: a low drone, a sub on every beat, a soft arpeggio, swells."""
    n = int(total * SR)
    mix = np.zeros(n, "float32")
    put = lambda x, t: mix.__setitem__(slice(int(t * SR), int(t * SR) + len(x[: n - int(t * SR)])),
                                       mix[int(t * SR):int(t * SR) + len(x[: n - int(t * SR)])] + x[: n - int(t * SR)])
    roots = [55.0, 43.65, 65.41, 49.0]                     # A, F, C, G
    bar = BEAT * 8
    k, t = 0, 0.0
    while t < total:
        f = roots[k % 4]
        d = min(bar + 2.0, total - t)
        put(studio.tone(f, d, 0.07, attack=1.5, release=1.8, kind="saw") + studio.tone(f * 1.5, d, 0.03, attack=2.0, release=1.8), t)
        for j, mult in enumerate([4, 6, 8, 6, 5, 6, 8, 12]):
            put(studio.tone(f * mult, BEAT * 0.9, 0.012, attack=0.01, release=0.4), t + j * BEAT)
        t += bar
        k += 1
    for b in np.arange(0, total, BEAT):
        put(studio.tone(48, 0.3, 0.06, attack=0.004, release=0.28), b)
    return np.convolve(mix, np.ones(10) / 10, mode="same").astype("float32")


def soundtrack(p, voices, log, path):
    total = p["total"]
    n = int(total * SR)
    voice, sfx = np.zeros(n, "float32"), np.zeros(n, "float32")
    skips = log.get("skips", [])
    t00 = log["t0"] - sum(s["ms"] for s in skips)

    def ft(at):
        return (at - t00 - sum(s["ms"] for s in skips if s["at"] < at)) / 1000

    def put(buf, x, t, gain=1.0):
        a = int(t * SR)
        if 0 <= a < n:
            buf[a:a + len(x)] += gain * x[: n - a]

    for (press, _), c in zip(p["presses"], p["captions"]):
        put(sfx, studio.tone(1318.5, 0.12, 0.05, release=0.1), press + 0.05)
        put(voice, voices[c["id"]], c["from"] / 1000, 0.9)
    for c in p["narr"]:
        put(voice, voices[c["id"]], c["from"] / 1000, 0.95)
    for line in log["lines"]:
        if line["start"] is not None:
            put(voice, voices[line["id"]], ft(line["start"]), 1.0)
    for c in log["cmds"]:
        if c.get("name") == "visor_set" and "ack" not in c:
            secs = 10000 / (F.VISOR_OPEN_SPEED if c["args"].get("open") else F.VISOR_CLOSE_SPEED) / 1000
            put(sfx, studio.servo(secs), ft(c["at"]) + 0.03)
    for e in log.get("events", []):
        if e["name"] == "widget_done":
            at = ft(e["at"]) - 0.02
            for f, ms in ((784, 160), (0, 40), (988, 160), (0, 40), (1319, 260)):
                if f:
                    put(sfx, studio.tone(f, ms / 1000, 0.16, release=0.05), at)
                at += ms / 1000
    rng = np.random.default_rng(7)
    for c in p["chapters"]:                                 # a soft rush at each chapter
        w = rng.normal(0, 1, int(1.2 * SR)).astype("float32")
        w = np.convolve(w, np.ones(80) / 80, mode="same") * np.sin(np.linspace(0, np.pi, len(w))) ** 2 * 0.22
        put(sfx, w.astype("float32"), c["from"] / 1000 - 0.5)
    put(sfx, studio.tone(41.2, 3.0, 0.35, attack=0.02, release=2.8), 0.3)       # the opening: a low boom
    for i, f in enumerate((659.25, 987.77, 1318.5)):                            # the ear lights, one by one
        put(sfx, studio.tone(f, 1.6, 0.035, attack=0.02, release=1.4), 1.0 + 0.35 * i)
    a, b = p["guard"][1] / 1000 - 1.2, p["guard"][1] / 1000
    put(sfx, studio.tone(880, 0.12, 0.06, release=0.08), b - 0.3)               # the guardian's warning
    put(sfx, studio.tone(880, 0.12, 0.06, release=0.08), b - 0.1)
    _ = a
    bed = music(total)
    lvl = np.full(n, 0.95, "float32")
    for c in p["captions"] + p["narr"]:
        lvl[max(0, int((c["from"] / 1000 - 0.3) * SR)):int((c["to"] / 1000 + 0.3) * SR)] = 0.4
    lvl = np.convolve(lvl, np.ones(SR // 4) / (SR // 4), mode="same")
    tt = np.arange(n) / SR
    lvl *= np.clip(tt / 2.0, 0, 1) * np.clip((total - tt) / 2.5, 0, 1)
    mix = voice + sfx + bed * lvl
    mix /= max(1.0, np.abs(mix).max() / 0.95)
    sf.write(path, np.stack([mix, mix], 1), SR, subtype="PCM_16")


def main():
    work = Path(sys.argv[1]).resolve()
    out = work / "render_concept"
    out.mkdir(exist_ok=True)
    voices, voices16 = F.load_voices(work)
    dur = {k: len(v) / SR for k, v in voices.items()}
    p = plan(dur)
    print(f"{p['total']:.1f} s, {int(p['total'] * FPS)} frames", flush=True)
    stills = [float(x) for x in os.environ.get("STILLS", "").split(",") if x]
    # SPAN=a:b draws frames a..b-1 only (run spans side by side, one per CPU); MIX=1 then joins them
    # (the log of the span that reaches the end has everything the soundtrack needs).
    span = tuple(int(x) for x in os.environ["SPAN"].split(":")) if os.environ.get("SPAN") else None
    if os.environ.get("MIX"):
        parts = sorted(out.glob("silent_*.mp4"))
        (out / "parts.txt").write_text("".join(f"file '{x.name}'\n" for x in parts))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(out / "parts.txt"),
                        "-c", "copy", str(out / "silent.part.mp4")], check=True)
        (out / "silent.part.mp4").rename(out / "silent.mp4")
        log = json.loads(sorted(out.glob("log_*.json"))[-1].read_text())["log"]
    else:
        log = asyncio.run(shoot(work, p, voices16, stills, out, span))
        (out / (f"log_{span[0]:05d}.json" if span else "log.json")).write_text(
            json.dumps({"plan": p, "log": log}, indent=1, default=str))
        if stills or span:
            return
    soundtrack(p, voices, log, out / "sound.wav")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out / "silent.mp4"), "-i", str(out / "sound.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-af", "loudnorm=I=-16:TP=-2:LRA=11,alimiter=limit=0.84:level=false",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", str(out / "helmet_concept.part.mp4")], check=True)
    (out / "helmet_concept.part.mp4").rename(out / "helmet_concept.mp4")
    print(f"done: {out / 'helmet_concept.mp4'}")


if __name__ == "__main__":
    _ = math
    main()
