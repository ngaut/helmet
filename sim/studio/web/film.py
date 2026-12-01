"""The helmet film, shot in the web simulator.

The page (server/jarvis/sim_web) runs as it does for the wearer: the badge firmware in WebAssembly
(screens, Jarvis client, visor link, lighting), the turret controller, the 3D helmet from the CAD
and the room. sim/web/virtual.js puts it on a virtual clock and stands in for Jarvis with the answers and
response times recorded from the real models on the Mac (2026-11-27); the firmware and the
turret firmware do everything else. Every frame is rendered, so the result does not depend on
the machine's speed. Nothing is recorded from a microphone or a screen.

    python3 sim/studio/web/film.py <work>         work/: lines.json, audio/<id>.wav, helmet_model.bin
    STILLS=6.5,21 python3 sim/studio/web/film.py <work>     stills at those seconds only
    MIX_ONLY=1 ...                                 the sound again, on the last render's frames
    SCENES=3,4 ...                                 render those scenes again (the rest is simulated)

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

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
WEB = ROOT / "server" / "jarvis" / "sim_web"
FONTS = HERE.parent / "stage" / "fonts"
_spec = __import__("importlib.util").util.spec_from_file_location("studio_film", HERE.parent / "film.py")
studio = __import__("importlib.util").util.module_from_spec(_spec)      # the studio's sound helpers
_spec.loader.exec_module(studio)

FPS = 30
W, H = 1920, 1080
SR = studio.SR
CHROME = "/usr/bin/google-chrome"
VISOR_OPEN_SPEED, VISOR_CLOSE_SPEED = 12, 7         # the badge's defaults (jv_visor.h)
ASR_MS = 140                                        # speech recognition on the Mac (median of 3.5 s turns)

# What the real models answered on the Mac (logs/turns.jsonl, 2026-11-27), "Jarvis" -> "Vega".
# Step times are ms after the transcript: when each command went out and when its audio began
# (first_audio_ms; a look's answer at the vision model's first text), as measured there.
SUBS = {
    "w1": "Hey Vega, what can you do?",
    "v1a": "I'm Vega, built into this helmet.",
    "v1b": "I can open and close the visor, aim the crown camera, and set the mood on the ear badges.",
    "w2": "Open the visor.",
    "v2": "Opening the visor.",
    "w3": "Turn the turret to the table on my left. What's on it?",
    "v3a": "Aiming the turret.",
    "v3b": "On the table there is a light blue rectangular pad or book and a small red cylinder.",
    "w4": "Now look at the whiteboard in front of me. What does it say?",
    "v4a": "Centering the turret.",
    "v4b": "It says “HELMET 42” with “lab notes: visor test 14:00” underneath.",
    "w5": "Nice. Give me a happy face on the badge.",
    "v5": "Face set to happy.",
    "w6": "Close the visor.",
    "v6": "Closing the visor.",
    # 2026-11-30, the same way (logs/turns.jsonl and the page's own clock in the simulator on the Mac)
    "w7": "Set a three minute tea timer on my badge.",
    "v7": "Three-minute tea timer is on the badge.",
    "w8": "Ask me on my badge which face to show, and whether to open the visor.",
    "w9": "Yes, open it please.",
    "v9": "Face set to love. Opening the visor.",
}
ASK_PAGES = [                                       # what badge_ask put on the badge (the model's own)
    {"question": "Which face should the badge show?", "options": ["neutral", "happy", "thinking", "love"]},
    {"question": "Should I open the visor?", "options": ["Open", "Keep closed"], "heard": SUBS["w9"]},
]
TAP_LOVE = (120, 190)                               # the 4th option on the badge's canvas (ui.ask)
TIMER_S = 180
TURNS = [
    {"w": "w1", "first": 1463, "steps": [{"at": 1413, "say": "v1a"}, {"at": 1413, "say": "v1b"}],
     "chapter": ("01", "Talk to it")},
    {"w": "w2", "first": 121, "steps": [{"at": 0, "cmd": "visor_set", "args": {"open": True}}, {"at": 71, "say": "v2"}],
     "chapter": ("02", "The visor answers to your voice")},
    {"w": "w3", "first": 776, "steps": [
        {"at": 60, "cmd": "turret_aim", "args": {"yaw": -35, "pitch": -20}, "then": [{"cmd": "camera_snap"}]},
        {"at": 726, "say": "v3a"}, {"at": 2414, "say": "v3b"}],
     "chapter": ("03", "It sees where the turret looks")},
    {"w": "w4", "first": 637, "steps": [
        {"at": 60, "cmd": "turret_home", "then": [{"cmd": "camera_snap"}]},
        {"at": 587, "say": "v4a"}, {"at": 2767, "say": "v4b"}]},
    {"w": "w5", "first": 503, "steps": [{"at": 0, "cmd": "badge_face", "args": {"mood": "happy"}}, {"at": 453, "say": "v5"}],
     "chapter": ("05", "Ear badges with a face")},
    {"w": "w6", "first": 128, "steps": [{"at": 0, "cmd": "visor_set", "args": {"open": False}}, {"at": 78, "say": "v6"}],
     "chapter": ("06", "Closed, and ready")},
    # badge_show: the countdown at the model's first answer (867 ms), its sentence after (1280 ms)
    {"w": "w7", "first": 1280, "steps": [
        {"at": 867, "widget": {"kind": "countdown", "seconds": TIMER_S, "title": "Tea timer", "id": 501}},
        {"at": 1176, "say": "v7"}],
     "chapter": ("07", "A timer on the badge")},
    # badge_ask: the questions at 854 ms; a tap answers the first, speech the second; then the face
    # and the visor (the model's second round) and its sentence, 638 ms after the answer came
    {"w": "w8", "first": 854, "ask": True, "steps": [
        {"at": 854, "ask": ASK_PAGES, "after": [
            {"at": 500, "cmd": "badge_face", "args": {"mood": "love"}},
            {"at": 520, "cmd": "visor_set", "args": {"open": True}},
            {"at": 638, "say": "v9", "lat": "0.78 s"}]}],
     "chapter": ("08", "It asks. Tap, or just say it")},
]
TITLE = """<h1>HELMET OS</h1><h2>A helmet you talk to.<br>Everything runs on your own Mac.</h2>"""
END = """<h1 style="font-size:64px">HELMET OS</h1>
<ul>
<li><b>Firmware</b> · the badge screens, the link to Vega, the visor and the turret run the helmet's own code</li>
<li><b>Answers</b> · a local model on a Mac (M4 Max), with the response times measured there</li>
<li><b>Nothing in the cloud</b> · speech, language and vision all stay on the Mac</li>
</ul>
<div class="small">Filmed in the helmet simulator: the badge and turret firmware compiled to WebAssembly, the helmet
from its CAD model, a simulated room. The assistant's replies are its real answers to these questions, replayed
with their measured timing; voices are generated by the helmet's own speech model.</div>"""


def preload():
    """The left badge starts with Jarvis's libraries and an empty program on the home screen, as it
    keeps them (badges.js: __virtual.preload), so badge_show and badge_ask have their screen."""
    files = {f.stem: base64.b64encode(f.read_bytes()).decode() for f in (ROOT / "badge_scripts" / "lib").glob("*.lua")}
    return "window.__virtual.preload = " + json.dumps({"L": {"script": 'use "home"; ', "files": files}}) + ";"


def load_voices(work):
    voices, voices16 = {}, {}
    for f in sorted((work / "audio").glob("*.wav")):
        x, sr = sf.read(f, dtype="float32")
        if x.ndim > 1:
            x = x.mean(1)
        voices[f.stem] = np.interp(np.arange(0, len(x), sr / SR), np.arange(len(x)), x).astype("float32")
        y = np.interp(np.arange(0, len(x), sr / 16000), np.arange(len(x)), x)
        voices16[f.stem] = (np.clip(y, -1, 1) * 32767 * 0.9).astype("<i2")
    return voices, voices16


def with_text(steps, lat):
    """The steps for virtual.js: each sentence with its text, the first one with the response time."""
    out = []
    for s in steps:
        s = dict(s)
        if "say" in s:
            s["text"] = SUBS[s["say"]]
            if lat[0]:
                s.setdefault("lat", lat[0])
                lat[0] = None
        if "after" in s:
            s["after"] = with_text(s["after"], [None])
        out.append(s)
    return out


def plan(voices):
    """Film time (s) of every press, release, tap and card; the turns' steps for virtual.js."""
    dur = {k: len(v) / SR for k, v in voices.items()}
    t = 6.0
    presses, captions, chapters, turns = [], [], [], []
    cards, taps, skips, big = [], [], [], []
    extra = {}
    for i, tn in enumerate(TURNS):
        if i == 4:                                   # the tracking interlude before the badges
            track = (t + 0.2, t + 10.5)
            chapters.append({"from": (t - 0.3) * 1000, "to": track[1] * 1000, "num": "04", "title": "It keeps its eye on a moving target"})
            t = track[1] + 0.9
        w = tn["w"]
        press = t
        speak = press + 0.25
        release = speak + dur[w] + 0.2
        presses.append((press, release))
        captions.append({"from": speak * 1000, "to": (release + 0.6) * 1000, "text": SUBS[w]})
        lat = f"{(ASR_MS + tn['first']) / 1000:.2f} s"
        turns.append({"id": i + 1, "heard": SUBS[w], "asr": ASR_MS, "steps": with_text(tn["steps"], [lat])})
        says = [s["say"] for s in tn["steps"] if "say" in s]
        if tn.get("ask"):                            # badge_ask: read, tap, then say the second answer
            shown = release + (ASR_MS + tn["first"]) / 1000
            tap = shown + 2.8
            taps += [(tap, *TAP_LOVE, True), (tap + 0.08, *TAP_LOVE, False)]
            press2 = tap + 1.9
            speak2 = press2 + 0.25
            release2 = speak2 + dur["w9"] + 0.2
            presses.append((press2, release2))
            captions.append({"from": speak2 * 1000, "to": (release2 + 0.6) * 1000, "text": SUBS["w9"]})
            after = tn["steps"][0]["after"]
            extra["ask_visor"] = release2 + (ASR_MS + next(a["at"] for a in after if a.get("cmd") == "visor_set")) / 1000
            end = release2 + (ASR_MS + after[-1]["at"]) / 1000 + dur["v9"] + 1.2
            big.append(((press - 0.4) * 1000, (release2 + 0.9) * 1000))
            extra["ask"] = (press, shown, tap, press2, release2)
        else:
            end = release + (ASR_MS + tn["first"]) / 1000 + sum(dur[s] + 0.08 for s in says)
            end = max(end, release + (ASR_MS + max(s["at"] for s in tn["steps"])) / 1000 + dur[says[-1]])
        widget = next((s for s in tn["steps"] if s.get("widget", {}).get("kind") == "countdown"), None)
        if widget:                                   # the countdown: a little of it, then its end
            shown = release + (ASR_MS + widget["at"]) / 1000
            skip_at = end + 2.4
            left = 3.4                               # seconds of it still to run after the skip
            skips.append((skip_at, (TIMER_S - (skip_at - shown) - left) * 1000))
            cards.append({"from": (skip_at - 0.15) * 1000, "to": (skip_at + 1.7) * 1000, "cls": "clear later",
                          "html": "<h2>Three minutes later</h2>", "fade": 250})
            end = skip_at + left + 3.2
            big.append(((press - 0.4) * 1000, (end - 0.6) * 1000))
            extra["timer"] = (press, shown, skip_at, skip_at + left)
        if "chapter" in tn:
            n, title = tn["chapter"]
            chapters.append({"from": (press - 0.5) * 1000, "to": end * 1000, "num": n, "title": title})
        elif chapters:
            chapters[-1]["to"] = end * 1000
        t = end + (2.0 if i in (0, 2) else 1.5)
    outro = t + 0.3
    total = outro + 8.0
    cards = [{"from": 300, "to": 4800, "html": TITLE, "cls": "title", "fade": 700}] + cards + \
            [{"from": outro * 1000, "to": (total + 2) * 1000, "html": END, "fade": 900}]
    return {"presses": presses, "captions": captions, "chapters": chapters, "turns": turns, "cards": cards,
            "track": track, "outro": outro, "total": total, "taps": taps, "skips": skips, "big": big, **extra,
            "inset": [(presses[2][0] - 1.2) * 1000, (track[1] + 0.4) * 1000]}


def smooth(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def keyframes(p):
    """The 3D view: (time, yaw, pitch, dist, target y). yaw 0 = in front of the face, + = toward the
    wearer's left. The camera follows what moves: it closes in on the visor as it opens and
    closes, on the turret as it swings to the table and back, and on the ear badge."""
    pr = p["presses"]

    def cmd(i):                                   # film time of turn i's first command
        steps = [s for s in TURNS[i]["steps"] if "cmd" in s]
        return pr[i][1] + (ASR_MS + steps[0]["at"]) / 1000
    TUR = 148                                     # the turret head in the view (the head pose sits lower)
    tr = p["track"]
    return [
        (0.0, 1.25, 0.26, 1500, 20), (4.6, 0.95, 0.22, 1350, 20), (6.0, 0.85, 0.20, 1000, 15),
        (pr[0][1] + 6.0, 0.75, 0.20, 960, 15),
        # 02: the visor, close and from the front, as it opens
        (pr[1][0] - 0.2, 0.55, 0.16, 860, 15), (cmd(1) - 0.1, 0.28, 0.10, 720, 20), (cmd(1) + 1.8, 0.32, 0.12, 760, 25),
        # 03: wide while the wearer asks, then onto the turret and with it as it swings left and down
        (pr[2][0] + 0.2, 0.60, 0.26, 960, 40), (cmd(2) - 0.15, 0.30, 0.40, 520, TUR),
        (cmd(2) + 0.65, 0.78, 0.34, 520, TUR), (pr[3][0] - 0.5, 0.82, 0.32, 500, TUR - 10),
        # and back to the whiteboard
        (cmd(3) - 0.1, 0.82, 0.36, 520, TUR), (cmd(3) + 0.7, 0.18, 0.38, 520, TUR),
        (pr[3][1] + 6.5, 0.12, 0.40, 540, TUR - 10),
        # 04: tracking: turret and head both in shot, from the front and above
        (tr[0] + 0.6, 0.10, 0.48, 760, 110), (tr[1] - 0.5, -0.20, 0.42, 700, 110),
        # 05: the left ear badge, side on
        (pr[4][0] + 1.6, 1.50, 0.06, 600, -25), (pr[5][0] - 0.4, 1.40, 0.08, 640, -20),
        # 06: the visor closes (slower than it opened)
        (cmd(5) - 0.1, 0.28, 0.10, 720, 20), (cmd(5) + 1.8, 0.32, 0.12, 760, 25),
        # 07: the timer: the left side, where the badge is (its screen, large, in the corner)
        (pr[6][0] + 0.6, 1.40, 0.08, 660, -20), (p["timer"][3] + 2.0, 1.32, 0.10, 700, -15),
        # 08: the questions on the badge, then the visor opens with the spoken answer
        (pr[7][0] + 0.6, 1.42, 0.08, 640, -20), (p["ask_visor"] - 0.5, 1.30, 0.10, 680, -15),
        (p["ask_visor"] + 0.1, 0.30, 0.10, 720, 20), (p["ask_visor"] + 2.0, 0.34, 0.12, 760, 25),
        (p["outro"], 0.75, 0.20, 1050, 20), (p["total"] + 1, 1.05, 0.22, 1300, 20)]


def camera(k, t):
    """Keyframes (time, yaw, pitch, dist, target y[, target z]) -> the 3D view at t."""
    k = [tuple(a) + (0,) * (6 - len(a)) for a in k]
    for a, b in zip(k, k[1:]):
        if a[0] <= t <= b[0]:
            u = smooth((t - a[0]) / max(1e-6, b[0] - a[0]))
            v = [a[i] + (b[i] - a[i]) * u for i in range(1, 6)]
            return {"yaw": v[0], "pitch": v[1], "dist": v[2], "target": [0, v[3], v[4]]}
    a = k[-1]
    return {"yaw": a[1], "pitch": a[2], "dist": a[3], "target": [0, a[4], a[5]]}


async def route(r, work):
    from urllib.parse import urlparse
    path = urlparse(r.request.url).path
    if path in ("/sim", "/sim/"):
        f = WEB / "index.html"
    elif path == "/sim/audio.js":
        f = ROOT / "sim" / "web" / "virtual_audio.js"
    elif path == "/sim/helmet_model.bin":
        f = work / "helmet_model.bin"
    elif path.startswith("/sim/"):
        f = WEB / path[5:]
    elif path.startswith("/film/fonts/"):
        f = FONTS / Path(path).name
    else:
        return await r.fulfill(status=404, body="")
    if not f.is_file():
        return await r.fulfill(status=404, body="")
    types = {".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm", ".ttf": "font/ttf"}
    await r.fulfill(body=f.read_bytes(), headers={"Content-Type": types.get(f.suffix, "application/octet-stream")})


async def shoot(work, p, voices16, scenes, stills, out):
    from playwright.async_api import async_playwright
    k = keyframes(p)
    total_frames = int(p["total"] * FPS)
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path=CHROME, args=["--enable-unsafe-swiftshader", "--use-angle=swiftshader",
                                                                   "--autoplay-policy=no-user-gesture-required"])
        page = await b.new_page(viewport={"width": W, "height": H})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        await page.add_init_script(path=str(ROOT / "sim" / "web" / "jarvis_link.js"))
        await page.add_init_script(path=str(ROOT / "sim" / "web" / "virtual.js"))
        await page.add_init_script(script=preload())
        await page.add_init_script(path=str(HERE / "overlay.js"))
        await page.route("**/*", lambda r: route(r, work))
        await page.goto("http://localhost:8765/sim/")
        for _ in range(240):                     # (the page's own timers run on the film's clock)
            if await page.evaluate("!!(window.__sim && window.__sim.ready && window.__view && window.__view.loaded)"):
                break
            await asyncio.sleep(0.5)
        else:
            raise SystemExit(f"page did not load: {errors[:3]}")
        for kk, v in voices16.items():
            await page.evaluate("([k, b]) => __film.setVoice(k, b)", [kk, base64.b64encode(v.tobytes()).decode()])
        await page.evaluate("(p) => { Object.assign(__film, p); __film.build(); }",
                            {"turns": p["turns"], "captions": p["captions"], "chapters": p["chapters"], "cards": p["cards"], "inset": p["inset"], "badgeFrom": 4600,
                             "big": p["big"], "taps": [{"at": a * 1000, "x": x, "y": y} for a, x, y, d in p["taps"] if d],
                             "notes": [{"from": (p["track"][0] + 1.5) * 1000, "to": (p["track"][1] - 0.5) * 1000,
                                        "style": "left:64px;top:190px",
                                        "text": "The turret's controller keeps the target centred while the head turns: "
                                                "it feeds the head's motion forward and predicts where the target goes."}]})
        # setup: the badge finds "Jarvis", the visor receiver finds the badge (channel scan)
        for _ in range(60):
            await page.evaluate("__film.run(1000)")
            ready = await page.evaluate("__sim.link === 3 && __sim.visor === 'closed' && __sim.turretNode === 'online'")
            if ready:
                break
        await page.evaluate("__film.run(1500)")
        print("setup:", await page.evaluate("[__sim.link, __sim.visor, __sim.turretNode, __film.log.join('; ')]"), flush=True)
        await page.evaluate("__film.t0 = __film.now()")

        cuts = [0] + [int((pr[0] - 0.8) * FPS) for pr in p["presses"]] + [int(p["outro"] * FPS), total_frames]
        cuts = sorted(set(cuts))
        names = [f"s{i:02d}" for i in range(len(cuts) - 1)]
        events = sorted([(pr[0], "Space", True) for pr in p["presses"]] + [(pr[1], "Space", False) for pr in p["presses"]]
                        + [(a, "tap", (x, y, d)) for a, x, y, d in p["taps"]] + [(a, "skip", ms) for a, ms in p["skips"]],
                        key=lambda e: e[0])
        tr = p["track"]
        state = {"track": False, "homed": False}
        want_frames = set()
        for f in stills:
            want_frames.add(int(f * FPS))
        ff = None
        cur = None
        dt = 1000 / FPS
        for i in range(total_frames):
            t = i / FPS
            while events and events[0][0] <= t:
                _, code, arg = events.pop(0)
                if code == "tap":
                    await page.evaluate("([x, y, d]) => __film.tap(x, y, d)", list(arg))
                elif code == "skip":
                    await page.evaluate("(ms) => __film.skip(ms)", arg)
                else:
                    await page.evaluate("([c, d]) => __film.key(c, d)", [code, arg])
            if not state["track"] and t >= tr[0]:
                await page.evaluate("__film.input('tTrack', true)")
                state["track"] = True
            if state["track"] and not state["homed"] and t >= tr[1] - 0.6:
                await page.evaluate("__film.input('tTrack', false); document.getElementById('tHome').click(); __film.input('yaw', 0)")
                state["homed"] = True
            if tr[0] + 1.0 <= t <= tr[1] - 1.2:                    # the head turns while it tracks
                u = (t - tr[0] - 1.0) / (tr[1] - tr[0] - 2.2)
                yaw = 28 * math.sin(2 * math.pi * u) * smooth(u * 4) * smooth((1 - u) * 4)
                await page.evaluate("(y) => __film.input('yaw', y)", round(yaw))
            if p["outro"] - 0.2 <= t and not state.get("fade"):
                await page.evaluate(f"__film.fadeOut = {(p['total'] - 0.8) * 1000}")
                state["fade"] = True
            draw = not stills or any(0 <= w - i <= 1 for w in want_frames)
            await page.evaluate("([d, c, w]) => __film.frame(d, c, w)", [dt, camera(k, t), draw])
            scene = next(j for j in range(len(names)) if cuts[j] <= i < cuts[j + 1])
            if stills:
                if i in want_frames:
                    (out / f"still_{t:.1f}.jpg").write_bytes(await page.screenshot(type="jpeg", quality=92))
                    print("still", t, flush=True)
                    want_frames.discard(i)
                    if not want_frames:
                        break
                continue
            if scenes and names[scene] not in scenes:
                continue
            if cur != scene:
                if ff:
                    ff.stdin.close()
                    ff.wait()
                    (out / f"{names[cur]}.part.mp4").rename(out / f"{names[cur]}.mp4")
                cur = scene
                ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS),
                                       "-c:v", "mjpeg", "-i", "-", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                                       "-pix_fmt", "yuv420p", "-r", str(FPS), str(out / f"{names[scene]}.part.mp4")],
                                      stdin=subprocess.PIPE)
            ff.stdin.write(await page.screenshot(type="jpeg", quality=92))
            if i % 150 == 0:
                print(f"frame {i}/{total_frames} ({t:.1f} s)", flush=True)
        if ff:
            ff.stdin.close()
            ff.wait()
            (out / f"{names[cur]}.part.mp4").rename(out / f"{names[cur]}.mp4")
        log = await page.evaluate("({lines: __film.lines, audio: __film.audioLog, cmds: __film.cmdLog, t0: __film.t0, log: __film.log, "
                                  "events: __film.events, skips: __film.skips})")
        print("page errors:", errors[:5], flush=True)
        await b.close()
    return names, log


def soundtrack(p, voices, log, path):
    total = p["total"]
    n = int(total * SR)
    voice = np.zeros(n, "float32")
    sfx = np.zeros(n, "float32")
    t0 = log["t0"]

    def put(buf, x, t, gain=1.0):
        a = int(t * SR)
        if 0 <= a < n:
            buf[a:a + len(x)] += gain * x[: n - a]

    for (press, release), c in zip(p["presses"], p["captions"]):
        put(sfx, studio.tone(1318.5, 0.12, 0.05, release=0.1), press + 0.05)          # the pad's listening cue
        w = next(k for k, v in SUBS.items() if v == c["text"])
        put(voice, voices[w], c["from"] / 1000, 0.9)
    skips = log.get("skips", [])
    t00 = t0 - sum(k["ms"] for k in skips)         # (film.skip moved t0 on by the time it passed over)

    def ft(at):                                     # a virtual time -> film seconds
        return (at - t00 - sum(k["ms"] for k in skips if k["at"] < at)) / 1000

    for line in log["lines"]:
        if line["start"] is not None:
            put(voice, voices[line["id"]], ft(line["start"]), 1.0)
    for c in log["cmds"]:
        if c.get("name") == "visor_set" and "ack" not in c:      # the servos' travel: 10000 / speed ms
            secs = 10000 / (VISOR_OPEN_SPEED if c["args"].get("open") else VISOR_CLOSE_SPEED) / 1000
            put(sfx, studio.servo(secs), ft(c["at"]) + 0.03)
    for e in log.get("events", []):
        if e["name"] == "widget_done":              # the countdown's end: the badge plays sfx 'chime'
            at = ft(e["at"]) - 0.02
            for f, ms in ((784, 160), (0, 40), (988, 160), (0, 40), (1319, 260)):
                if f:
                    put(sfx, studio.tone(f, ms / 1000, 0.16, release=0.05), at)
                at += ms / 1000
    bed = studio.music(total)
    lvl = np.full(n, 0.9, "float32")
    for (press, release) in p["presses"]:
        a = int((press - 0.3) * SR)
        lvl[max(a, 0):min(n, a + int(9 * SR))] = 0.35
    lvl = np.convolve(lvl, np.ones(SR // 4) / (SR // 4), mode="same")
    tt = np.arange(n) / SR
    lvl *= np.clip(tt / 1.5, 0, 1) * np.clip((total - tt) / 2.0, 0, 1)
    mix = voice + sfx + bed * lvl
    mix /= max(1.0, np.abs(mix).max() / 0.95)
    sf.write(path, np.stack([mix, mix], 1), SR, subtype="PCM_16")


def main():
    work = Path(sys.argv[1]).resolve()
    out = work / "render"
    out.mkdir(exist_ok=True)
    voices, voices16 = load_voices(work)
    p = plan(voices)
    print(f"{p['total']:.1f} s, {int(p['total'] * FPS)} frames; presses {[(round(a, 1), round(b, 1)) for a, b in p['presses']]}", flush=True)
    stills = [float(x) for x in os.environ.get("STILLS", "").split(",") if x]
    scenes = set(f"s{int(x):02d}" for x in os.environ.get("SCENES", "").split(",") if x)
    if os.environ.get("MIX_ONLY"):
        log = json.loads((out / "log.json").read_text())["log"]
        names = [ln.split("'")[1][:-4] for ln in (out / "list.txt").read_text().splitlines()]
    else:
        names, log = asyncio.run(shoot(work, p, voices16, scenes, stills, out))
        (out / "log.json").write_text(json.dumps({"plan": p, "log": log}, indent=1, default=str))
    if stills:
        return
    soundtrack(p, voices, log, out / "sound.wav")
    (out / "list.txt").write_text("".join(f"file '{nm}.mp4'\n" for nm in names))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(out / "list.txt"),
                    "-c", "copy", str(out / "silent.mp4")], check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out / "silent.mp4"), "-i", str(out / "sound.wav"),
                    "-map", "0:v", "-map", "1:a", "-c:v", "copy",
                    "-af", "loudnorm=I=-16:TP=-2:LRA=11,alimiter=limit=0.84:level=false",
                    "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", str(out / "helmet_film.part.mp4")], check=True)
    (out / "helmet_film.part.mp4").rename(out / "helmet_film.mp4")
    print(f"done: {out / 'helmet_film.mp4'}")


if __name__ == "__main__":
    main()
