"""The web simulator end to end in headless Chrome, against Jarvis with fake model services:
page loads, both badges run (WebAssembly), the left badge's own firmware client (voice.c,
jv_client.c under Asyncify) finds Jarvis and passes the handshake with the simulator's key, the
visor receiver is found and the firmware adds the visor cap, a typed turn gets a reply and a visor_set that Jarvis routes to the badge, whose firmware acks it,
hold-to-talk with the fake microphone goes through the firmware with its pre-roll, turret commands
are routed to the turret's own node (its firmware, with its own IMU and the visor interlock from
the badge's broadcast), a dropped preview page becomes the stored model, and revoking the
key locks the badge out until the wearer holds the link dot to pair again.

    python3 tests/test_sim_web.py          (needs: pip install playwright; Chrome)
"""
import asyncio
import hashlib
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import fake_services                     # noqa: E402
from playwright.async_api import async_playwright   # noqa: E402

from jarvis.helmet import Helmet        # noqa: E402
from test_e2e import FAKE, JV, check, jarvis, results, start  # noqa: E402

CHROME = "/usr/bin/google-chrome"
SHOTS = Path(tempfile.gettempdir()) / "sim_web_shots"


def tiny_preview_html():
    """A stand-in for the CAD preview page (same PARTS / CFG form): a box shell, a visor plate and
    two bezels. Only for the test: it checks the import path, not the helmet."""
    import base64
    import struct

    def box(x0, y0, z0, x1, y1, z1):
        v = [(x, y, z) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        f = [(0, 1, 3), (0, 3, 2), (4, 6, 7), (4, 7, 5), (0, 4, 5), (0, 5, 1), (2, 3, 7), (2, 7, 6), (0, 2, 6), (0, 6, 4), (1, 5, 7), (1, 7, 3)]
        return (base64.b64encode(struct.pack(f"<{len(v) * 3}f", *[c for p in v for c in p])).decode(),
                base64.b64encode(struct.pack(f"<{len(f) * 3}I", *[i for t in f for i in t])).decode())
    parts = []
    for name, label, color, moving, b in [
            ("shell", "主壳", "#c8ccd0", False, box(-90, -60, -110, 90, 110, 80)),
            ("visor_shield", "面罩片", "#202428", True, box(-80, -40, 80, 80, 70, 95)),
            ("bezel_l", "徽章面圈", "#111111", False, box(-110, 0, -10, -92, 60, 50)),
            ("bezel_r", "徽章面圈", "#111111", False, box(92, 0, -10, 110, 60, 50)),
            ("turret_stage", "炮塔", "#dddddd", "yaw", box(-30, 112, -20, 30, 140, 20)),
            ("turret_head", "炮塔", "#333333", "pitch", box(-15, 130, -12, 15, 150, 15)),
            ("turret_lens", "炮塔", "#050505", "pitch", box(-5, 135, 15, 5, 145, 17))]:
        tur = moving if isinstance(moving, str) else ""
        parts.append({"name": name, "label": label, "color": color, "moving": moving is True, "tur": tur,
                      "v": b[0], "i": b[1]})
    return ("<html><script>var PARTS=" + json.dumps(parts) +
            ',CFG={"pivot": [85, 28], "open": 100, "C": [0, 110, 0], "hy": 140};\n</script></html>')


async def main():
    SHOTS.mkdir(exist_ok=True)
    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    tmp = Path(tempfile.mkdtemp())
    ctx, jr, http = await jarvis({"server": {"device_key": "secret-k", "log_dir": str(tmp / "logs"),
                                             "devices_file": str(tmp / "devices.json"),
                                             "scripts_dir": str(tmp / "badge_scripts"),
                                             "face_dir": str(tmp / "face_styles")},
                                  "llm": {"url": base}, "asr": {"backend": "mlx", "url": base},
                                  "tts": {"backend": "mlx", "url": base}})
    demo = (ROOT / "badge_scripts/examples/thinking-pulse.lua").read_text()   # the demo script
    (tmp / "badge_scripts/sim").mkdir(parents=True)
    (tmp / "badge_scripts/sim/left-badge.lua").write_text(demo)
    url = f"http://127.0.0.1:{JV}/sim/"
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=CHROME, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            "--autoplay-policy=no-user-gesture-required", "--enable-unsafe-swiftshader"])
        page = await browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "404" not in m.text and errors.append(m.text))
        await page.goto(url)

        await page.wait_for_function("window.__sim && window.__sim.link === 3", timeout=20000)

        def node(name):
            return next((x for x in ctx["sessions"].values() if x.node == name), None)
        for _ in range(50):
            if node("turret"):
                break
            await asyncio.sleep(0.1)
        sess, mb = node("left-badge"), node("turret")
        check("the badge firmware's own client (jv_client.c) finds Jarvis and passes the handshake "
              "with the simulator's device key (web-sim)",
              sess is not None and sess.fw == "ear-voice-0.1" and sess.device != "shared"
              and any(d["node"] == "web-sim" and d["device"] == sess.device for d in ctx["devices"].listing()),
              sess and (sess.node, sess.fw))
        check("the turret firmware is a second node of the same helmet", mb is not None and mb.device == sess.device)
        check("the simulator is its own helmet (\"sim\"), never mixed with the wearer's",
              sess.helmet == "sim" and mb.helmet == "sim"
              and next(d["helmet"] for d in ctx["devices"].listing() if d["node"] == "web-sim") == "sim")
        check("model not imported yet: the drop zone shows",
              await page.locator("#drop.show").count() == 1)

        # the receiver scans the channels (1 s each) until it hears the left badge on channel 6
        for _ in range(170):
            if "visor" in sess.caps and sess.state.get("visor"):
                break
            await asyncio.sleep(0.1)
        check("visor receiver found: firmware adds the visor cap and reports the state",
              "visor" in sess.caps and sess.state.get("visor") == "closed", f"{sess.caps} {sess.state}")
        check("battery from the firmware's own battery poll", sess.state.get("battery") == 87, sess.state)

        await page.fill("#text", "close the visor please")
        await page.press("#text", "Enter")
        await page.wait_for_function("document.querySelectorAll('.msg.ai').length > 0", timeout=15000)
        await page.wait_for_function("document.querySelectorAll('#metrics .chip').length > 0", timeout=15000)
        reply = await page.locator(".msg.ai").last.text_content()
        check("typed turn: the reply shows and metrics arrive", "visor" in reply.lower(), reply)
        logtext = await page.locator("#log").text_content()
        check("visor_set routed to the badge and acked by its firmware (jv_visor_link, jv_client ack)",
              "→ badge: visor_set" in logtext and "L ack " in logtext and "ok" in logtext.split("L ack ")[-1][:40],
              logtext[-600:])
        await page.screenshot(path=str(SHOTS / "1_typed.png"), full_page=True)
        phases = [e["data"] for e in ctx.get("script_events", []) if e["name"] == "phase"][::-1]
        kept = await page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('helmet-sim.script.'))"
                                   ".map(k => localStorage.getItem(k).length)")
        check("the badge's Lua script (badge_scripts/sim/left-badge.lua) is pushed, signed, kept and run in the "
              "browser: it reports the turn's phases",
              sess.script_hash == hashlib.sha256(demo.encode()).hexdigest() and sess.script_error is None
              and "thinking" in phases and phases[-1:] == ["idle"] and kept == [len(demo)], (sess.script_hash, phases, kept))

        # the demo script in action: while Jarvis thinks, both ears' side lighting breathes (arcs);
        # afterwards the visor's lighting (ring) is back
        n_ai = await page.locator(".msg.ai").count()
        await page.evaluate("""() => { window.__lightLog = []; window.__lt = setInterval(() => {
            const l = window.__badges.light();
            window.__lightLog.push([window.__sim.phase, l.left.style, l.left.glow, l.right.style, l.right.glow]); }, 25); }""")
        await page.fill("#text", "ponder this please")
        await page.press("#text", "Enter")
        await page.wait_for_function(f"document.querySelectorAll('.msg.ai').length > {n_ai}", timeout=20000)
        await page.wait_for_function("window.__sim.phase === 'idle'", timeout=20000)
        await asyncio.sleep(1.2)
        samples = await page.evaluate("clearInterval(window.__lt), window.__lightLog")
        think = [s for s in samples if s[0] == "thinking"]
        arcs = [s[4] for s in think if s[3] == 2]
        check("demo script: while Jarvis thinks, the right ear's lighting breathes in the arcs style (from the left "
              "badge's script, over the lighting radio); afterwards the visor's ring style is back",
              len(think) > 15 and len(arcs) > 0.6 * len(think) and max(arcs) - min(arcs) > 80
              and samples[-1][3] == 1 and samples[-1][1] == 1,
              (len(think), len(arcs), arcs and (min(arcs), max(arcs)), samples[-1:]))
        await page.screenshot(path=str(SHOTS / "1b_script_pulse.png"), full_page=True)

        # asked in the chat, Jarvis has its LLM write a program for the badge, which runs in the page
        async def chat_turn(text):
            n = await page.locator(".msg.ai").count()
            await page.fill("#text", text)
            await page.press("#text", "Enter")
            await page.wait_for_function(f"document.querySelectorAll('.msg.ai').length > {n}", timeout=30000)
            await page.wait_for_function("window.__sim.phase === 'idle'", timeout=30000)
            await asyncio.sleep(0.6)
            return await page.locator(".msg.ai").nth(n).text_content()    # the reply (more may follow it)
        said = await chat_turn("make the badge show a happy face")
        prog = await page.evaluate("[window.__badges.script(), window.__badges.light()]")
        logtext = await page.locator("#log").text_content()
        check("asked in the chat, Jarvis writes a Lua program for the badge with its LLM; the badge in the page "
              "runs it (happy face, arcs on both ears)",
              prog[0]["face"] == "happy" and prog[1]["right"] == {"style": 2, "glow": 99}
              and "Done" in said and "L ← script left-badge" in logtext and "L script running" in logtext,
              (said, prog))
        await page.screenshot(path=str(SHOTS / "1c_programmed.png"), full_page=True)
        said = await chat_turn("badge back to normal")
        prog = await page.evaluate("window.__badges.script()")
        check("'back to normal': the program is removed", prog == {"face": "", "light": None}
              and not (tmp / "badge_scripts/sim/left-badge.lua").exists(), (said, prog))


        # hold to talk on the badge itself (fake microphone: a tone), through the firmware's pad
        n_asr = len(fake["asr_calls"])
        box = await page.locator("#left").bounding_box()
        await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.42)
        await page.mouse.down()
        await page.wait_for_function("window.__sim.talking === true", timeout=8000)
        await asyncio.sleep(1.5)
        await page.mouse.up()
        await page.wait_for_function("window.__sim.talking === false", timeout=5000)
        for _ in range(100):
            if len(fake["asr_calls"]) > n_asr:
                break
            await asyncio.sleep(0.1)
        got = fake["asr_calls"][-1] if len(fake["asr_calls"]) > n_asr else None
        check("hold the badge screen: the firmware streams the microphone up (pcm16, with its pre-roll) "
              "and it is transcribed", got is not None and got > 1.0, got)
        try:
            await page.wait_for_function("window.__sim.heard.length > 0", timeout=8000)
        except Exception:
            pass
        check("the badge's own screen state: it heard the transcript (voice.c on_text)",
              len(await page.evaluate("window.__sim.heard")) > 0, await page.evaluate("window.__sim.heard"))
        await page.wait_for_function("document.querySelectorAll('.msg.you').length >= 2", timeout=15000)

        # model import: drop the preview page (here a tiny stand-in) through the file picker
        html = tmp / "preview.html"
        html.write_text(tiny_preview_html())
        await page.set_input_files("#pick", str(html))
        await page.wait_for_function("!document.querySelector('#drop').classList.contains('show')", timeout=10000)
        stored = Path(ctx["cfg"]["server"]["devices_file"]).parent / "helmet_model.bin"
        check("dropped preview page becomes helmet_model.bin, stored by Jarvis",
              stored.exists() and stored.read_bytes()[:4] == b"HLM1", stored)
        await page.evaluate("document.getElementById('rxPower').click()")
        await asyncio.sleep(0.3)
        await page.evaluate("document.getElementById('rxPower').click()")
        await asyncio.sleep(1)
        await page.screenshot(path=str(SHOTS / "2_model.png"))
        # the turret calibrates its own IMU: the gyro bias in a still second, then the board's tilt by
        # turning once round its yaw axis (checked against the yaw servo's encoder); saved like NVS
        for _ in range(100):
            imu = await page.evaluate("window.__sim.turretImu")
            if imu and imu["state"] == "aligned":
                break
            await asyncio.sleep(0.1)
        logtext = await page.evaluate("document.getElementById('log').textContent")
        check("turret IMU calibrated by itself: bias within 0.1 deg/s, the board's 2.5 deg tilt within 0.3 deg",
              imu and imu["state"] == "aligned" and 0 <= imu["biasErr"] < 0.1 and 0 <= imu["axisErr"] < 0.3
              and "turning once round to align the IMU" in logtext and "IMU calibration saved" in logtext, imu)
        # the crown turret: Jarvis aims it, the controller confirms on arrival, the camera takes pictures
        check("turret and camera in the caps, turret state reported",
              {"turret", "camera"} <= mb.caps and mb.state.get("turret", {}).get("mode") == "idle",
              (mb.caps, mb.state.get("turret")))
        hv = Helmet(ctx, sess)
        check("one helmet: the badge's caps and the turret's together",
              {"face", "battery", "visor", "turret", "camera"} <= hv.caps, hv.caps)
        t0 = asyncio.get_running_loop().time()
        r = await hv.call("turret_aim", {"yaw": -60, "pitch": 15})        # routed to the turret node
        took = asyncio.get_running_loop().time() - t0
        res = r.get("result") or {}
        check("turret_aim acked on arrival with the pose (servo speed: 60 deg in ~0.4-0.9 s)",
              r.get("ok") and abs(res.get("yaw", 0) + 60) < 0.2 and abs(res.get("pitch", 0) - 15) < 0.3
              and 0.3 < took < 1.5, (r, round(took, 2)))
        check("the turret state reaches Jarvis before the ack",
              abs((mb.state.get("turret") or {}).get("yaw", 0) + 60) < 0.2, mb.state.get("turret"))
        r = await hv.call("turret_aim", {"yaw": 0, "pitch": 80})
        check("turret_aim outside the pitch range refused", not r.get("ok") and "pitch" in r.get("error", ""), r)
        r = await hv.call("camera_snap", {})
        import base64 as b64
        jpg = b64.b64decode((r.get("result") or {}).get("jpg", ""))
        check("camera_snap: a 640x480 JPEG from the turret camera", r.get("ok") and jpg[:2] == b"\xff\xd8"
              and r["result"].get("w") == 640, (r.get("ok"), r.get("error"), len(jpg)))
        (SHOTS / "turret_camera.jpg").write_bytes(jpg)
        r = await hv.call("turret_home", {})
        check("turret_home", r.get("ok") and abs((r.get("result") or {}).get("yaw", 9)) < 0.1, r)
        # a real camera in place of the turret's (an iPhone via Continuity Camera; here Chrome's fake one)
        await page.click("#camFind")
        await page.wait_for_function("window.__sim.realCamera", timeout=10000)
        await asyncio.sleep(0.5)
        r = await hv.call("camera_snap", {})
        real = b64.b64decode((r.get("result") or {}).get("jpg", ""))
        logtext = await page.evaluate("document.getElementById('log').textContent")
        shown = await page.evaluate("document.getElementById('tcam').classList.contains('real')")
        check("real camera: camera_snap is a 640x480 JPEG from it, and the inset shows it",
              r.get("ok") and real[:2] == b"\xff\xd8" and r["result"].get("w") == 640 and real != jpg and shown
              and "picture for Jarvis from" in logtext, (r.get("ok"), len(real), shown))
        (SHOTS / "turret_camera_real.jpg").write_bytes(real)
        await page.screenshot(path=str(SHOTS / "5_real_camera.png"))
        await page.select_option("#camSrc", "")
        await asyncio.sleep(0.3)
        check("back to the 3D view", not await page.evaluate("window.__sim.realCamera")
              and not await page.evaluate("document.getElementById('tcam').classList.contains('real')"))
        # tracking: the cart's target moves; the controller follows it
        await page.evaluate("document.getElementById('tTrack').click()")
        await asyncio.sleep(3)
        errs = []
        for _ in range(20):
            errs.append(await page.evaluate("window.__sim.trackErr"))
            await asyncio.sleep(0.1)
        tr = await page.evaluate("[window.__sim.turretMode, window.__sim.turretPose]")
        errs = sorted(e for e in errs if e is not None)
        check("tracking: the turret follows the moving target (camera within 2 deg)",
              tr[0] == "tracking" and abs(tr[1]["yaw"]) > 1 and len(errs) >= 15 and errs[len(errs) // 2] < 2,
              (tr, [round(e, 2) for e in errs]))
        # realistic sensors (the default): the head turns while it tracks; the turret estimates the
        # head with its own IMU on the stage (noise, drift, lever arm), the detector jitters and errs
        errs = []
        for k in range(40):
            yaw = round(25 * __import__("math").sin(k / 40 * 2 * __import__("math").pi))
            await page.evaluate(f"const e=document.getElementById('yaw'); e.value={yaw}; e.dispatchEvent(new Event('input'))")
            await asyncio.sleep(0.1)
            errs.append(await page.evaluate("window.__sim.trackErr"))
        await page.evaluate("const e=document.getElementById('yaw'); e.value=0; e.dispatchEvent(new Event('input'))")
        seen = sorted(e for e in errs if e is not None)
        mode = await page.evaluate("window.__sim.turretMode")
        check("realistic sensors, head turning +/-25 deg: the camera stays on the target (median < 3 deg)",
              mode == "tracking" and len(seen) >= 30 and seen[len(seen) // 2] < 3,
              (mode, len(seen), [round(e, 1) for e in seen[::4]]))
        await page.evaluate("document.getElementById('tTrack').click()")
        await page.evaluate("document.getElementById('tAttached').click()")
        for _ in range(30):
            if not ({"turret", "camera"} & hv.caps):
                break
            await asyncio.sleep(0.1)
        check("turret comes off (its power): its node, turret and camera leave Jarvis",
              node("turret") is None and not ({"turret", "camera"} & hv.caps), hv.caps)
        r = await hv.call("camera_snap", {})
        check("no picture without the turret", not r.get("ok"), r)
        await page.evaluate("document.getElementById('tAttached').click()")
        for _ in range(100):
            if {"turret", "camera"} <= hv.caps:
                break
            await asyncio.sleep(0.1)
        check("put back: it boots, finds Jarvis and its caps are back (within 10 s)",
              {"turret", "camera"} <= hv.caps and node("turret") is not None, hv.caps)
        await asyncio.sleep(2)
        imu = await page.evaluate("window.__sim.turretImu")
        turns = (await page.evaluate("document.getElementById('log').textContent")).count("turning once round")
        check("after the power cycle it keeps its saved alignment (no second turn) and relearns the bias",
              imu["state"] == "aligned" and turns == 1 and 0 <= imu["biasErr"] < 0.1, (imu, turns))
        # a new board with the helmet tilted 40 deg (as if lying askew): it learns the bias but does
        # not turn (the turret may be against the table); upright again, it turns
        await page.evaluate("__probeTurret.eraseCalibration()")
        await page.evaluate("const e=document.getElementById('pitch'); e.value=40; e.dispatchEvent(new Event('input'))")
        await page.evaluate("document.getElementById('tAttached').click()")
        await asyncio.sleep(0.5)
        await page.evaluate("document.getElementById('tAttached').click()")
        await asyncio.sleep(4)
        imu = await page.evaluate("window.__sim.turretImu")
        turns = (await page.evaluate("document.getElementById('log').textContent")).count("turning once round")
        check("helmet tilted 40 deg: bias learned, no alignment turn", imu["state"] == "bias" and turns == 1, (imu, turns))
        await page.evaluate("const e=document.getElementById('pitch'); e.value=0; e.dispatchEvent(new Event('input'))")
        for _ in range(60):
            imu = await page.evaluate("window.__sim.turretImu")
            if imu["state"] == "aligned":
                break
            await asyncio.sleep(0.1)
        turns = (await page.evaluate("document.getElementById('log').textContent")).count("turning once round")
        check("upright again: it turns once and is aligned", imu["state"] == "aligned" and turns == 2
              and 0 <= imu["axisErr"] < 0.3, (imu, turns))
        for _ in range(100):
            if {"turret", "camera"} <= hv.caps:
                break
            await asyncio.sleep(0.1)
        # aiming by hand: the yaw slider turns the turret left and right through the controller
        await page.evaluate("const e=document.getElementById('tYaw'); e.value=-75; e.dispatchEvent(new Event('input'))")
        await asyncio.sleep(1.2)
        tp = await page.evaluate("window.__sim.turretPose")
        check("manual yaw slider turns the turret (to -75)", abs(tp["yaw"] + 75) < 0.2, tp)
        await page.evaluate("const e=document.getElementById('tPitch'); e.value=40; e.dispatchEvent(new Event('input'))")
        await asyncio.sleep(1.2)
        tp = await page.evaluate("window.__sim.turretPose")
        check("manual pitch slider (to 40, yaw kept)", abs(tp["pitch"] - 40) < 0.3 and abs(tp["yaw"] + 75) < 0.2, tp)
        # the turret's own IMU sits on the yawing stage: with the turret at -75 deg and the head
        # turned and nodding, its estimate of the head (stage turned back by the yaw servo) holds
        await page.evaluate("const e=document.getElementById('yaw'); e.value=25; e.dispatchEvent(new Event('input'))")
        await page.evaluate("const e=document.getElementById('pitch'); e.value=15; e.dispatchEvent(new Event('input'))")
        await asyncio.sleep(2.5)
        th = await page.evaluate("[window.__sim.turretHead, window.__sim.pose]")
        check("the turret's own IMU, turret at -75: head yaw 25 / pitch 15 seen within 1.5 deg",
              abs(th[0]["yaw"] - 25) < 1.5 and abs(th[0]["pitch"] - 15) < 1.5, th)
        await page.evaluate("const e=document.getElementById('yaw'); e.value=0; e.dispatchEvent(new Event('input'))")
        await page.evaluate("const e=document.getElementById('pitch'); e.value=0; e.dispatchEvent(new Event('input'))")
        await asyncio.sleep(1)
        await page.set_viewport_size({"width": 820, "height": 1100})
        await asyncio.sleep(0.5)
        await page.screenshot(path=str(SHOTS / "4_narrow.png"), full_page=True)
        wide = await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1 && "
                                   "document.querySelector('footer').getBoundingClientRect().top >= "
                                   "document.querySelector('main').getBoundingClientRect().bottom - 1 && "
                                   "[...document.querySelectorAll('main > div')].every(d => d.scrollHeight <= d.clientHeight + 1)")
        check("narrow window: nothing overflows or overlaps", wide)
        await page.set_viewport_size({"width": 1440, "height": 960})

        # random rooms and the vision check (here against the fake models: the mechanics only)
        man = await page.evaluate("__view.room.random(7)")
        first = man[0] if man else {}
        await page.evaluate(f"document.getElementById('tYaw').value={first.get('yaw', 0)}; "
                            f"document.getElementById('tPitch').value={first.get('pitch', 0)}; "
                            "document.getElementById('tPitch').dispatchEvent(new Event('input'))")
        await asyncio.sleep(1.5)
        off = await page.evaluate("""(m) => { const a = m.yaw * Math.PI / 180, y = -1600 + 735 + 1.5 * (m.kind === 'sign' ? 200 : 140);
            const b = __view.bearing(new THREE.Vector3(-Math.sin(a) * m.dist, y, Math.cos(a) * m.dist));
            return b.inView ? Math.hypot(b.yaw, b.pitch) : 99; }""", first)
        check("a random room: 5-7 things with a manifest; aimed at one, it is in the middle of the picture",
              5 <= len(man) <= 7 and off < 3, (len(man), first, off))
        await page.evaluate("document.getElementById('roomStd').click()")
        res = await page.evaluate("__eval.run([3])")
        check("the vision check asks Jarvis about every thing in the room and scores the answers",
              res["summary"]["things"] >= 5 and all(r.get("reply") for r in res["results"])
              and await page.evaluate("__view.room.seed") == 0,
              (res["summary"], [r.get("reply", "")[:40] for r in res["results"]][:3]))

        # head motion through the right badge's own IMU fusion and gesture detector, and the left
        # badge's (head.c): its program and Jarvis get the nod, and a standing instruction runs
        from jarvis import standing as _standing
        from jarvis.tools import execute as _ex
        from jarvis.helmet import Helmet as _H
        imu_prog = ("on('gesture', function(g) send('gesture', g) end) "
                    "on('message', function() local p, r, y, gx, gy, gz, ax, ay, az = imu() send('imu', {p = p, az = az}) end)")
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "sim", "node": "left-badge", "code": imu_prog}) as r:
            assert r.status == 200
        await _ex(_H(ctx, node("left-badge")), "standing_add", json.dumps({"instruction": "Say: nodded.", "on": "nod"}))
        seq = ctx["turn_seq"]
        await page.click("#nod")
        await page.wait_for_function("window.__sim.lastGesture === 'nod'", timeout=4000)
        for _ in range(100):
            if ctx["turn_seq"] > seq:
                break
            await asyncio.sleep(0.05)
        nod_turn = ctx["turns"][0] if ctx["turn_seq"] > seq else {}
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"helmet": "sim", "node": "left-badge", "data": {}}) as r:
            pass
        await asyncio.sleep(0.5)
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:20][::-1]}
        _standing.store(ctx).items.clear()
        check("the left badge's own IMU: its detector sees the nod, its program gets it, Jarvis runs the "
              "standing instruction on 'nod'; imu() reads the head (level: 1 g down)",
              evs.get("gesture") == "nod" and "Say: nodded." in nod_turn.get("transcript", "")
              and abs((evs.get("imu") or {}).get("az", 0) - 1) < 0.05,
              (evs.get("gesture"), nod_turn.get("transcript"), evs.get("imu")))
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "sim", "node": "left-badge", "code": demo}) as r:
            assert r.status == 200
        await asyncio.sleep(1.2)                          # the detector's cool-down
        await page.click("#shake")
        await page.wait_for_function("window.__sim.lastGesture === 'shake'", timeout=4000)
        check("nod and shake recognised by the badge firmware's detector", True)
        await page.evaluate("const e=document.getElementById('yaw'); e.value=30; e.dispatchEvent(new Event('input'))")
        await asyncio.sleep(1)
        fused = await page.evaluate("document.getElementById('fFused').textContent")
        check("the badge's fusion follows the head (yaw 30, within 1 deg)", abs(float(fused.split("°")[0]) - 30) < 1, fused)
        await page.screenshot(path=str(SHOTS / "3_turret.png"))
        check("no errors in the page", not errors, errors[:3])

        # faults
        async def wait_for(cond, secs):
            for _ in range(int(secs * 10)):
                if cond():
                    return True
                await asyncio.sleep(0.1)
            return cond()
        hv = Helmet(ctx, node("left-badge"))
        await page.evaluate("document.getElementById('fxBadgeWifi').click()")
        gone = await wait_for(lambda: node("left-badge") is None, 3)
        caps_gone = "visor" not in Helmet(ctx, node("turret")).caps
        try:
            await page.wait_for_function("window.__sim.detail === 'no Wi-Fi'", timeout=6000)
            says = True
        except Exception:
            says = await page.evaluate("window.__sim.detail")
        check("badge Wi-Fi down: the badge says no Wi-Fi (not that it cannot find Jarvis)", says is True, says)
        await page.evaluate("document.getElementById('fxBadgeWifi').click()")
        back = await wait_for(lambda: node("left-badge") is not None and "visor" in node("left-badge").caps, 25)
        check("badge Wi-Fi down: its node and the visor leave Jarvis; back up, the firmware reconnects by itself",
              gone and caps_gone and back, (gone, caps_gone, back))
        hv = Helmet(ctx, node("left-badge"))
        await hv.call("turret_home", {})                     # already home: the ack is the round trip
        t0 = asyncio.get_running_loop().time()
        await hv.call("turret_home", {})
        base = asyncio.get_running_loop().time() - t0
        await page.evaluate("const e=document.getElementById('fxLatency'); e.value=300; e.dispatchEvent(new Event('input'))")
        t0 = asyncio.get_running_loop().time()
        r = await hv.call("turret_home", {})
        slow = asyncio.get_running_loop().time() - t0
        await page.evaluate("const e=document.getElementById('fxLatency'); e.value=0; e.dispatchEvent(new Event('input'))")
        check("network delay 300 ms each way: a command's round trip grows by about 0.6 s",
              r.get("ok") and 0.35 < slow - base < 1.3, (round(base, 2), round(slow, 2)))
        await page.evaluate("const e=document.getElementById('fxLoss'); e.value=30; e.dispatchEvent(new Event('input'))")
        r = await hv.call("visor_set", {"open": True})
        moved = True
        for _ in range(60):
            travel = await page.evaluate("window.__sim.travel")
            if travel > 0.99:
                break
            await asyncio.sleep(0.1)
        await page.evaluate("const e=document.getElementById('fxLoss'); e.value=0; e.dispatchEvent(new Event('input'))")
        opened = moved and travel > 0.99 and await wait_for(lambda: node("left-badge").state.get("visor") == "open", 6)
        check("ESP-NOW losing 30% of packets: the badge resends until the receiver confirms; the visor opens",
              r.get("ok") and opened, (r, node("left-badge").state.get("visor")))
        # (heavy loss can make the receiver miss the badge for 1 s and scan the channels again:
        # up to 13 s before it answers; wait for it)
        await wait_for(lambda: node("left-badge").state.get("visor") == "open" and "visor" in node("left-badge").caps, 20)
        await asyncio.sleep(1.0)
        await page.evaluate("document.getElementById('fxBlock').click()")
        r = await hv.call("visor_set", {"open": False})
        await asyncio.sleep(2.5)
        stuck = await page.evaluate("window.__sim.travel")
        reported = node("left-badge").state.get("visor")
        await page.evaluate("document.getElementById('fxBlock').click()")
        freed = await wait_for(lambda: True, 0) and await page.evaluate(
            "new Promise(r => setTimeout(() => r(window.__sim.travel), 2500))")
        check("visor blocked: the receiver still reports it closed (it cannot sense it), the visor stays open; "
              "freed, it closes", r.get("ok") and reported == "closed" and stuck > 0.9 and freed < 0.01,
              (r, reported, stuck, freed))
        # the interlock from the badge's broadcast: the blocked visor's servos stall at full current
        # while the receiver's pulse travels, so the turret waits (it used to go by the visor's
        # physical travel, which a blocked visor does not have)
        await wait_for(lambda: node("left-badge").state.get("visor") == "closed", 5)
        await hv.call("visor_set", {"open": True})
        await asyncio.sleep(3)
        await page.evaluate("document.getElementById('fxBlock').click()")
        await hv.call("turret_home", {})
        v = asyncio.ensure_future(hv.call("visor_set", {"open": False}))
        await asyncio.sleep(0.05)
        a = asyncio.ensure_future(hv.call("turret_aim", {"yaw": 60, "pitch": 0}))
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        ys, holds = [], []
        while loop.time() - t0 < 2.6:
            await asyncio.sleep(0.05)
            st = await page.evaluate("[window.__sim.turretPose.yaw, window.__sim.visorHold]")
            ys.append((round(loop.time() - t0, 2), round(st[0], 1)))
            holds.append(st[1])
        await v
        ra = await a
        await page.evaluate("document.getElementById('fxBlock').click()")
        moved = next((t for t, y in ys if y > 1), 99)
        check("visor blocked while closing: the turret holds still for the servo pulse's travel (~1.4 s), then "
              "arrives", any(holds[:4]) and 1.35 <= moved <= 2.4 and ra.get("ok")
              and abs((ra.get("result") or {}).get("yaw", 0) - 60) < 0.2, (ys, holds, ra))
        await asyncio.sleep(2)
        await hv.call("turret_home", {})
        await page.evaluate("document.getElementById('fxCamera').click()")
        no_cam = await wait_for(lambda: "camera" not in Helmet(ctx, node("left-badge")).caps, 3)
        r = await Helmet(ctx, node("left-badge")).call("camera_snap", {})
        await page.evaluate("document.getElementById('fxCamera').click()")
        cam = await wait_for(lambda: "camera" in Helmet(ctx, node("left-badge")).caps, 3)
        check("turret camera broken: the camera leaves the caps and a picture fails; fixed, it is back",
              no_cam and not r.get("ok") and cam, (no_cam, r, cam))
        ids = {node("left-badge").id, node("turret").id}
        hist = ctx.setdefault("histories", {})
        hist["sim/left-badge"] = [{"role": "user", "content": "remember me"}]
        hist["main/left-badge"] = [{"role": "user", "content": "the real helmet"}]
        await page.evaluate("document.getElementById('fxDrop').click()")
        both = await wait_for(lambda: node("left-badge") and node("turret")
                              and not ({node("left-badge").id, node("turret").id} & ids), 20)
        check("Jarvis restarts (connections drop): both firmware nodes reconnect by themselves", both)
        check("Jarvis restarts: the simulator's conversation is forgotten, the real helmet's is not",
              not hist.get("sim/left-badge") and hist.get("main/left-badge"), sorted(hist))
        hist.pop("main/left-badge", None)

        # Space: a focused button keeps it; a window that loses focus lets go of the talk pad
        held = "document.getElementById('talkBtn').classList.contains('held')"
        await page.focus("#tHome")                  # (homes the turret on keyup: harmless)
        await page.keyboard.down("Space")
        on_button = await page.evaluate(held)
        await page.keyboard.up("Space")
        await page.evaluate("document.activeElement.blur()")
        await page.keyboard.down("Space")
        on_page = await page.evaluate(held)
        await page.evaluate("dispatchEvent(new Event('blur'))")
        after_blur = await page.evaluate(held)
        await page.keyboard.up("Space")
        check("Space: ignored on a focused button; held on the page; released when the window loses focus",
              not on_button and on_page and not after_blur, (on_button, on_page, after_blur))
        await asyncio.sleep(1.5)

        # a script pushed live from the admin API: its face, its light over script_msg, a refused
        # script that leaves it running, and kept in the browser across a reload
        api = f"http://127.0.0.1:{JV}/api"
        live = ("on('start', function() face('love') end) "
                "on('message', function(d) light(d.style, d.glow) send('lit', d) end)")
        async with http.post(f"{api}/script", json={"helmet": "sim", "node": "left-badge", "code": live}) as r:
            pushed = r.status
        await asyncio.sleep(0.5)
        st1 = await page.evaluate("window.__badges.script()")
        async with http.post(f"{api}/script-msg", json={"helmet": "sim", "node": "left-badge",
                                                         "data": {"style": "core", "glow": 77}}) as r:
            msg = r.status
        await asyncio.sleep(0.8)
        lit = await page.evaluate("[window.__badges.script(), window.__badges.light()]")
        check("a script pushed live: its face shows, and a script_msg sets the light on both ears",
              pushed == 200 and msg == 200 and st1["face"] == "love" and lit[0]["light"] == {"style": 0, "glow": 77}
              and lit[1]["right"] == {"style": 0, "glow": 77} and lit[1]["left"] == {"style": 0, "glow": 77},
              (pushed, msg, st1, lit))
        async with http.post(f"{api}/script", json={"helmet": "sim", "node": "left-badge", "code": "this is not lua"}) as r:
            bad = (r.status, await r.json())
        await asyncio.sleep(0.3)
        st2 = await page.evaluate("window.__badges.script()")
        check("a broken script is refused (422) and the badge goes on with the one it had; so does the file",
              bad[0] == 422 and "syntax error" in bad[1].get("error", "") and st2["face"] == "love"
              and (tmp / "badge_scripts/sim/left-badge.lua").read_text() == live, (bad, st2))
        n_status = sum(e["name"] == "script_status" for e in ctx["script_events"])
        await page.reload()
        await page.wait_for_function("window.__sim && window.__sim.link === 3", timeout=20000)
        await asyncio.sleep(1.0)
        st3 = await page.evaluate("window.__badges.script()")
        sess = node("left-badge")
        check("reloaded: the badge runs its kept script at once and Jarvis sends nothing (the hashes match)",
              st3["face"] == "love" and sum(e["name"] == "script_status" for e in ctx["script_events"]) == n_status
              and sess.script_hash == hashlib.sha256(live.encode()).hexdigest(), (st3, sess and sess.script_hash))
        await page.wait_for_function("window.__sim.link === 3", timeout=20000)
        async with http.post(f"{api}/script", json={"helmet": "sim", "node": "left-badge", "code": demo}) as r:
            assert r.status == 200
        await asyncio.sleep(0.3)
        for _ in range(170):                     # the receiver finds the badge again after the reload
            sess = node("left-badge")
            if sess and "visor" in sess.caps and sess.state.get("visor"):
                break
            await asyncio.sleep(0.1)

        # the libraries and the home screen in the page: Jarvis sends the files (kept in the browser's
        # storage), runs the program on home, and badge_show puts a countdown on the badge
        import shutil
        shutil.copytree(ROOT / "badge_scripts" / "lib", tmp / "badge_scripts" / "lib")
        from jarvis import scripts as js
        async with http.post(f"{api}/script", json={"helmet": "sim", "node": "left-badge", "code": demo}) as r:
            home_push = (r.status, await r.json())
        sess = node("left-badge")
        said = await chat_turn("show a countdown")
        await asyncio.sleep(0.5)
        await page.screenshot(path=str(SHOTS / "1d_badge_show.png"), full_page=True)
        stored = await page.evaluate("Object.keys(localStorage).filter(k => k.startsWith('helmet-sim.file.')).sort()")
        check("in the page: the badge keeps the libraries in the browser's storage, runs the program on home, "
              "and badge_show puts a countdown on it",
              home_push[0] == 200 and sess.script_home and sorted(sess.files) == ["core", "facekit", "home", "sfx", "ui"]
              and sess.script_hash == js.sha(js.HOME + demo) and "On the badge: countdown" in said
              and stored == [f"helmet-sim.file.L.{n}" for n in ("core", "facekit", "home", "sfx", "ui")],
              (home_push, sess and sess.files, said, stored))
        await asyncio.sleep(3.0)
        check("the countdown ends: the badge tells Jarvis", sess.widget and sess.widget.get("done"), sess.widget)
        from jarvis.helmet import Helmet as _Helmet
        from jarvis.tools import execute as _execute
        zh = await _execute(_Helmet(ctx, sess), "badge_show", json.dumps({"kind": "card", "title": "专注时间到了",
                                                                       "text": "站起来走走"}))
        await asyncio.sleep(0.8)
        check("a card in common Chinese is taken (the badge's fonts have it)",
              zh.get("ok") is True, zh)
        # badge_ask: Jarvis asks on the badge and waits; a tap answers, ticks, "OK"; typing (or
        # speaking) answers instead; then the same turn goes on with the answers
        await page.fill("#text", "ask me about dinner")
        await page.press("#text", "Enter")

        async def asked(k):
            for _ in range(400):
                if sess.asking and len(sess.asking.answers) == k and (sess.widget or {}).get("kind") == "ask":
                    return True
                await asyncio.sleep(0.05)
            return False

        async def tap(x, y):                                # x, y on the 240 x 240 canvas
            await page.evaluate(f"window.__badges.left.pointer({60 + x}, {60 + y}, true)")
            await asyncio.sleep(0.06)
            await page.evaluate(f"window.__badges.left.pointer({60 + x}, {60 + y}, false)")
            await asyncio.sleep(0.45)
        page1 = await asked(0)
        await asyncio.sleep(0.8)
        await page.locator("#left").screenshot(path=str(SHOTS / "1d_badge_ask.png"))
        shown = await page.evaluate("""() => {          // the recommended option, filled cyan, at 60, 84
          const c = document.getElementById('left'), g = c.getContext('2d');
          const p = g.getImageData(Math.round(120 * c.width / 360), Math.round(144 * c.height / 360), 1, 1).data;
          return [p[0], p[1], p[2]];
        }""")
        await tap(120, 94)                                  # the first option (the recommended one)
        page2 = await asked(1)
        await asyncio.sleep(0.3)
        await tap(120, 94)                                  # tick the first and the third, then OK
        await tap(120, 158)
        await tap(120, 190)
        page3 = await asked(2)
        await page.fill("#text", "八点半")                  # a different answer, typed (like speaking)
        await page.press("#text", "Enter")
        try:
            await page.wait_for_function("[...document.querySelectorAll('.msg.ai')].some(m => m.textContent.includes('Answers'))",
                                         timeout=30000)
        except Exception:                                   # noqa: BLE001 (the check below says what came)
            pass
        await asyncio.sleep(0.6)
        said = await page.locator(".msg.ai").last.text_content()
        check("badge_ask: Jarvis says its line, then waits with the question on the badge (not its talking "
              "face); a tap on an option answers, a multiple choice "
              "takes ticks and OK, a typed (or spoken) answer counts too; then the same turn goes on with the "
              "answers, and the question leaves the screen",
              page1 and page2 and page3 and "Answers: 面条; 水果+面包; said 八点半." in said
              and shown[2] > 180 and shown[1] > 150 and shown[0] < 150
              and await page.locator(".msg.you", has_text="八点半").count() == 1
              and sess.asking is None and sess.widget is None,
              (page1, page2, page3, shown, said, sess.widget,
               [(r["messages"][-1].get("content"), [t["function"]["name"] for t in r.get("tools", [])])
                for r in fake["llm_requests"][-3:]]))
        # a face style made on request: Jarvis's model writes it (a first try that fails is fixed), the
        # badge draws it in every phase (also while Jarvis speaks: there it turns cyan), "normal" ends it
        async def face_px():
            return await page.evaluate("""() => {
              const c = document.getElementById('left'), g = c.getContext('2d');
              const p = g.getImageData(Math.round(144 * c.width / 360), Math.round(170 * c.height / 360), 1, 1).data;
              return p[0] > 200 && p[1] < 60 && p[2] > 200 ? 'magenta' : p[0] < 60 && p[1] > 200 && p[2] > 200 ? 'cyan' : 'other';
            }""")
        from jarvis import faces as faces_mod
        applied, real_apply = [], faces_mod.apply

        async def timed_apply(hv):
            t0 = time.monotonic()
            r = await real_apply(hv)
            applied.append((round(time.monotonic() - t0, 2), r))
            return r
        faces_mod.apply = timed_apply
        said_f = await chat_turn("make my face style magenta squares, broken at first")
        faces_mod.apply = real_apply
        print(f"   face style: on the badge and tried in {applied and applied[0][0]} s")
        await asyncio.sleep(0.5)
        idle_px = await face_px()
        await page.locator("#left").screenshot(path=str(SHOTS / "1e_face_style.png"))
        tries = [r["attempt"] for r in fake["program_requests"] if r["system"].startswith("You design a face style")]
        n_ai = await page.locator(".msg.ai").count()
        await page.fill("#text", "what time is it")
        await page.press("#text", "Enter")
        busy_px = set()
        for _ in range(160):
            ph = await page.evaluate("window.__sim.phase")
            if ph in ("thinking", "speaking"):
                busy_px.add((ph, await face_px()))
            if ph == "idle" and await page.locator(".msg.ai").count() > n_ai and busy_px:
                break
            await asyncio.sleep(0.05)
        kept = sorted(x.name for x in (tmp / "face_styles").glob("*"))
        said_n = await chat_turn("the normal face style again")
        await asyncio.sleep(0.5)
        normal_px = await face_px()
        check("a face style made on request: Jarvis's model describes it (a facekit spec; its first answer does "
              "not parse and goes back to be fixed), the badge's home draws it with facekit, also while Jarvis "
              "thinks and speaks (its eyes stay); it is kept by name, with its spec; 'normal' brings the built-in "
              "face back; the badge's verdict on it (face_ok after each mood once) comes within a second",
              "Face:" in said_f and tries == [1, 2] and len(applied) == 1 and applied[0][1] is None
              and applied[0][0] < 1.0 and idle_px == "magenta" and ("speaking", "magenta") in busy_px
              and "test_squares.lua" in kept and "test_squares.json" in kept and "current.txt" in kept
              and normal_px == "other" and (tmp / "face_styles/current.txt").read_text().strip() == ""
              and "Face:" in said_n,
              (said_f, tries, applied, idle_px, busy_px, kept, normal_px, said_n))
        # realtime: a program draws where the finger is, every frame (on "frame", touch(), gfx);
        # from the press to the green square on the page's screen, counted in display frames
        rt = ("gfx.clear('black') gfx.present() "
              "on('frame', function() local d, x, y = touch() "
              "  if d then gfx.rect(x - 6, y - 6, 12, 12, 0x00ff00) gfx.present() end end) "
              "on('message', function() send('perf', perf()) end)")
        async with http.post(f"{api}/script", json={"helmet": "sim", "node": "left-badge", "code": rt}) as r:
            rt_push = r.status
        await asyncio.sleep(1.0)
        lat = await page.evaluate("""async () => {
          const c = document.getElementById('left'), g = c.getContext('2d');
          const at = (x, y) => g.getImageData(Math.round(x * c.width / 360), Math.round(y * c.height / 360), 1, 1).data;
          const green = (x, y) => { const p = at(x, y); return p[1] > 200 && p[0] < 80 && p[2] < 80; };
          const out = {before: green(200, 190)};
          let r0 = performance.now();                                // the page's own frame rate
          for (let i = 0; i < 20; i++) await new Promise(r => requestAnimationFrame(r));
          out.page_fps = 20000 / (performance.now() - r0);
          let t0 = performance.now(), frames = 0;
          window.__badges.left.pointer(200, 190, true);
          while (!green(200, 190) && frames < 30) { await new Promise(r => requestAnimationFrame(r)); frames++; }
          Object.assign(out, {press_frames: frames, press_ms: performance.now() - t0});
          frames = 0; t0 = performance.now();
          window.__badges.left.pointer(240, 260, true);              // the finger moves
          while (!green(240, 260) && frames < 30) { await new Promise(r => requestAnimationFrame(r)); frames++; }
          Object.assign(out, {move_frames: frames, move_ms: performance.now() - t0});
          await new Promise(r => setTimeout(r, 500));                // held inside: the program's, not talking
          out.talking = window.__sim.talking;
          window.__badges.left.pointer(240, 260, false);
          return out;
        }""")
        async with http.post(f"{api}/script-msg", json={"helmet": "sim", "node": "left-badge", "data": {}}) as r:
            pass
        await asyncio.sleep(0.5)
        perf = next((e["data"] for e in ctx["script_events"] if e["name"] == "perf"), {})
        print(f"   realtime: {json.dumps(lat)}\n   perf: {json.dumps(perf)}")
        check("realtime in the page: a program draws where the finger is, every frame; press and move reach "
              "the screen within 2 display frames; holding inside its square does not start talking",
              rt_push == 200 and lat.get("before") is False and lat.get("press_frames", 99) <= 2
              and lat.get("move_frames", 99) <= 2 and lat.get("talking") is False, lat)
        check("perf(): frames run at the display's pace, under the frame budget",
              perf.get("frames", 0) > 30 and perf.get("fps", 0) > 0.7 * lat.get("page_fps", 60)
              and perf.get("over") == 0, (perf, lat.get("page_fps")))
        # an app in the page: Jarvis installs the repo's demo (pictures, a module; kept in the page's
        # memory) and runs it: the ship sprite over the JPEG background, every frame
        shutil.copytree(ROOT / "badge_apps" / "demo", tmp / "badge_apps" / "demo")
        ctx["cfg"]["server"]["apps_dir"] = str(tmp / "badge_apps")
        t_app = time.monotonic()
        async with http.post(f"{api}/app", json={"helmet": "sim", "node": "left-badge", "name": "demo",
                                                  "action": "run"}) as r:
            app_run = (r.status, await r.json())
        app_s = time.monotonic() - t_app
        await asyncio.sleep(1.5)
        ship = await page.evaluate("""() => {
          const c = document.getElementById('left'), g = c.getContext('2d');
          const sx = c.width / 360, sy = c.height / 360;
          let hull = 0, blue = 0;
          for (let y = 253; y < 281; y += 2) for (let x = 164; x < 197; x += 2) {   // the canvas: 240 at 60, 60
            const p = g.getImageData(Math.round(x * sx), Math.round(y * sy), 1, 1).data;
            if (p[0] > 170 && p[1] > 170 && p[2] > 190) hull++;
          }
          for (let x = 70; x < 150; x += 5) {                     // the background, away from the ship
            const p = g.getImageData(Math.round(x * sx), Math.round(250 * sy), 1, 1).data;
            if (p[2] > p[0] + 15 && p[2] > 40) blue++;
          }
          return {hull, blue};
        }""")
        queued = await page.evaluate("""async () => {
          let most = 0;
          for (let i = 0; i < 20; i++) { most = Math.max(most, window.__sim.speakerQueued()); await new Promise(r => setTimeout(r, 50)); }
          return most;
        }""")
        sess = node("left-badge")
        print(f"   app: {app_run} in {app_s:.1f} s, ship {ship}, speaker queue up to {queued} samples")
        await page.screenshot(path=str(SHOTS / "1e_app_demo.png"), full_page=True)
        check("an app in the page: Jarvis installs the demo (pictures, sounds, a module) and runs it: the ship "
              "sprite over the JPEG background, its music kept a little ahead of the speaker (not seconds)",
              app_run[0] == 200 and app_run[1].get("ok") and "demo" in (sess.apps or {})
              and ship.get("hull", 0) >= 3 and ship.get("blue", 0) >= 8 and 1000 < queued <= 6000,
              (app_run, ship, queued, sess and sess.apps))
        # an app's sounds through the firmware's speaker pump (voice.c), as the page's speaker gets them:
        # a 500 Hz loop at half volume, a 1200 Hz effect on a touch; paused while the wearer talks
        # and while Jarvis speaks (its voice: the fake TTS's 300 Hz)
        import wave as _wave
        import numpy as _np
        sdir_ = tmp / "badge_apps" / "sndtest"
        sdir_.mkdir(parents=True)
        for name, hz, secs in (("loop.wav", 500, 0.5), ("tone.wav", 1200, 0.15)):
            with _wave.open(str(sdir_ / name), "wb") as w:
                w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
                w.writeframes((_np.sin(2 * _np.pi * hz * _np.arange(int(16000 * secs)) / 16000) * 20000).astype("<i2").tobytes())
        (sdir_ / "main.lua").write_text(
            "gfx.clear('black') gfx.present()\n"            # (it holds the screen: a press in it is its touch())
            "sound.play('loop.wav', {loop = true, volume = 50})\n"
            "local was = false\n"
            "on('frame', function() local d = touch() if d and not was then sound.play('tone.wav') end was = d end)\n"
            "on('sound_done', function(id) send('sound_done', {id = id}) end)\n")
        async with http.post(f"{api}/app", json={"helmet": "sim", "node": "left-badge", "name": "sndtest",
                                                  "action": "run"}) as r:
            snd_run = r.status
        await asyncio.sleep(1.0)

        def tone(pcm, hz):
            """How much of hz is in the block (amplitude)."""
            x = _np.asarray(pcm, dtype=float)
            t = _np.arange(len(x)) / 16000
            return 2 * abs(_np.dot(x, _np.exp(-2j * _np.pi * hz * t))) / max(1, len(x))

        def kinds(blocks):
            out = []
            for b in blocks:                                   # (a short piece cannot tell 300 Hz from 500 Hz)
                a = {hz: tone(b["pcm"], hz) for hz in (300, 500, 1200)}
                out.append({**b, "amp": a, "has": {hz for hz, v in a.items() if v > 300} if len(b["pcm"]) >= 256 else None})
            return out
        # the music, and the latency of an effect from a touch to where it plays
        lat = await page.evaluate("""async () => {
          window.__sim.audioTap = [];
          await new Promise(r => setTimeout(r, 1200));
          const t0 = performance.now();
          window.__badges.left.pointer(180, 180, true);
          await new Promise(r => setTimeout(r, 120));
          window.__badges.left.pointer(180, 180, false);
          await new Promise(r => setTimeout(r, 900));
          const tap = window.__sim.audioTap;
          window.__sim.audioTap = null;
          return { t0, tap };
        }""")
        blocks = kinds(lat["tap"])
        music = [b for b in blocks if b["at"] < lat["t0"]]
        peaks = [max(abs(v) for v in b["pcm"]) for b in music if b["pcm"]]
        effect = next((b for b in blocks if b["has"] and 1200 in b["has"]), None)
        latency = round(effect["at"] + effect["queued"] / 16 - lat["t0"]) if effect else None
        print(f"   sound: music peak {max(peaks) if peaks else None} (want about 2730), "
              f"touch to effect {latency} ms, queue {max((b['queued'] for b in blocks), default=0)} samples")
        check("an app's sound in the page: the 500 Hz loop at half volume (about 2730 of the amplifier's 9000 "
              "headroom), unbroken, nothing else in it",
              snd_run == 200 and len(music) > 30 and all(b["has"] == {500} for b in music[2:])
              and peaks and 2400 < max(peaks) < 3100, (snd_run, len(music), peaks[:5],
                                                         [sorted(b["has"]) for b in music[:6]]))
        check("a touch sets off the effect: mixed over the music, heard within 0.4 s of the touch",
              effect is not None and 500 in effect["has"] and latency is not None and latency < 400,
              (latency, effect and effect["amp"]))
        await asyncio.sleep(0.5)
        check("the effect's end reaches the program (on 'sound_done')",
              any(e["name"] == "sound_done" for e in ctx["script_events"]),
              [e["name"] for e in list(ctx["script_events"])[:8]])
        # Jarvis speaks: its voice alone, then the music again
        await page.evaluate("window.__sim.audioTap = []")
        await chat_turn("hello there")
        await asyncio.sleep(1.0)
        blocks = kinds(await page.evaluate("(() => { const t = window.__sim.audioTap; window.__sim.audioTap = null; return t; })()"))
        speaking = [b for b in blocks if b["phase"] == "speaking" and b["has"] is not None]
        after = [b for b in blocks if b["phase"] == "idle" and b["has"] is not None
                 and b["at"] > max((x["at"] for x in speaking), default=0) + 300]
        check("while Jarvis speaks the music pauses (its voice alone reaches the speaker), and goes on after",
              len(speaking) > 5 and not any(500 in b["has"] for b in speaking)
              and any(300 in b["has"] for b in speaking) and len(after) > 5 and all(500 in b["has"] for b in after[1:]),
              (len(speaking), [sorted(b["has"]) for b in speaking[:8]], len(after)))
        # the wearer holds the ring to talk: the microphone must not hear the music
        await page.evaluate("window.__sim.audioTap = []")
        await page.locator("#left").scroll_into_view_if_needed()
        box = await page.locator("#left").bounding_box()          # the ring, outside the program's square
        await page.mouse.move(box["x"] + box["width"] * 0.1, box["y"] + box["height"] / 2)   # (left of the square)
        await page.mouse.down()
        await page.wait_for_function("window.__sim.talking === true", timeout=8000)
        talk_from = await page.evaluate("performance.now()")
        await asyncio.sleep(1.2)
        talk_to = await page.evaluate("performance.now()")
        await page.mouse.up()
        await page.wait_for_function("window.__sim.phase === 'idle'", timeout=30000)
        await page.wait_for_function(f"performance.now() > {talk_to} + 2500", timeout=30000)
        blocks = kinds(await page.evaluate("(() => { const t = window.__sim.audioTap; window.__sim.audioTap = null; return t; })()"))
        during = [b for b in blocks if talk_from + 50 < b["at"] < talk_to]
        check("while a program holds the screen, holding the ring around its square talks to Jarvis (the pad "
              "reaches the ring); meanwhile nothing of the app reaches the speaker (the microphone would hear it); "
              "afterwards the music goes on",
              not during and any(b["has"] and 500 in b["has"] for b in blocks if b["at"] > talk_to + 1500),
              ([sorted(b["has"] or []) for b in during][:6], len(blocks)))
        # an app's video in the page: its frames follow its sound as the page's speaker plays it (red
        # with a 500 Hz tone for a second, then green with 1200 Hz)
        vdir = tmp / "badge_apps" / "vidtest"
        vdir.mkdir(parents=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex",
                        "color=c=red:s=120x90:r=30:d=1[a];color=c=lime:s=120x90:r=30:d=1[b];[a][b]concat=n=2:v=1:a=0[v];"
                        "sine=frequency=500:sample_rate=16000:duration=1[x];sine=frequency=1200:sample_rate=16000:duration=1[y];"
                        "[x][y]concat=n=2:v=0:a=1[s]",
                        "-map", "[v]", "-map", "[s]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                        str(vdir / "clip.mp4")], check=True, capture_output=True)
        (vdir / "main.lua").write_text(
            "local v = video.play('clip.mp4')\n"
            "on('frame', function() gfx.clear('black') gfx.video(v, 60, 75) gfx.present() end)\n"
            "on('video_done', function(id) send('video_done', {mine = id == v}) end)\n")
        ctx["script_events"].clear()
        await page.evaluate("window.__sim.audioTap = []")
        async with http.post(f"{api}/app", json={"helmet": "sim", "node": "left-badge", "name": "vidtest",
                                                  "action": "run"}) as r:
            vid_run = r.status
        watched = await page.evaluate("""async () => {
          const c = document.getElementById('left'), g = c.getContext('2d');
          const sx = c.width / 360, sy = c.height / 360, seen = [];
          const t_end = performance.now() + 3500;
          while (performance.now() < t_end) {
            const p = g.getImageData(Math.round(180 * sx), Math.round(180 * sy), 1, 1).data;   // the video's middle
            seen.push({t: performance.now(), c: p[0] > 150 && p[1] < 90 ? 'red' : p[1] > 150 && p[0] < 90 ? 'green' : '?'});
            await new Promise(r => setTimeout(r, 15));
          }
          const tap = window.__sim.audioTap;
          window.__sim.audioTap = null;
          return {seen, tap};
        }""")
        vblocks = kinds(watched["tap"])
        red_at = next((x["t"] for x in watched["seen"] if x["c"] == "red"), None)
        green_at = next((x["t"] for x in watched["seen"] if x["c"] == "green"), None)
        high = next((b for b in vblocks if b["has"] and 1200 in b["has"]), None)
        heard_high = high["at"] + high["queued"] / 16 if high else None
        skew = round(green_at - heard_high) if green_at and heard_high else None
        print(f"   video: red {red_at and round(red_at - watched['seen'][0]['t'])} ms in, green {skew} ms from its sound")
        await asyncio.sleep(0.3)
        check("an app's video in the page: its frames reach the screen and follow its sound as the speaker plays "
              "it (the picture turns green within 0.15 s of the 1200 Hz half being heard); its end reaches the "
              "program (on 'video_done')",
              vid_run == 200 and red_at is not None and skew is not None and abs(skew) < 150
              and any(e["name"] == "video_done" and e["data"] == {"mine": True} for e in ctx["script_events"]),
              (vid_run, red_at, green_at, heard_high, skew, [e["name"] for e in list(ctx["script_events"])[:6]]))
        shutil.rmtree(vdir)
        shutil.rmtree(tmp / "badge_scripts" / "lib")
        async with http.post(f"{api}/script", json={"helmet": "sim", "node": "left-badge", "code": demo}) as r:
            assert r.status == 200

        # revoke on the admin page's API: the page is locked out and says so
        dev = next(d["device"] for d in ctx["devices"].listing() if d["node"] == "web-sim")
        async with http.post(f"http://127.0.0.1:{JV}/api/device", json={"device": dev, "revoke": True}) as r:
            ok = r.status == 200
        await page.wait_for_function("window.__sim.link !== 3", timeout=5000)
        await page.wait_for_function("window.__sim.detail.includes('does not know this badge')", timeout=20000)
        check("revoked: the badge firmware is refused and says so", ok, await page.evaluate("window.__sim.detail"))
        # the wearer holds the link dot 3 s: voice_forget -> jv_client erases the key and loads one
        box = await page.locator("#left").bounding_box()
        await page.mouse.move(box["x"] + box["width"] * 180 / 360, box["y"] + box["height"] * 287 / 360)
        await page.mouse.down()
        await asyncio.sleep(3.4)
        await page.mouse.up()
        await page.wait_for_function("window.__sim.link === 3", timeout=20000)
        sess = node("left-badge")
        check("held the dot: the firmware forgets the key, gets the new one and is back online",
              sess is not None and sum(1 for d in ctx["devices"].listing() if d["node"] == "web-sim") == 1
              and sess.device == next(d["device"] for d in ctx["devices"].listing() if d["node"] == "web-sim"))
        # a hidden tab: no animation frames, timers slowed; the firmware runs on the worker's beat
        await page.evaluate("Object.defineProperty(document, 'hidden', {configurable: true, get: () => true});"
                            "window.requestAnimationFrame = () => 0;")
        await asyncio.sleep(1.0)
        hv = Helmet(ctx, node("left-badge"))
        r = await hv.call("visor_set", {"open": True})
        await asyncio.sleep(2.5)
        r2 = await hv.call("turret_aim", {"yaw": 20, "pitch": 0})
        check("hidden tab: the firmware keeps running (visor opens, turret turns and acks)",
              r.get("ok") and node("left-badge").state.get("visor") == "open" and r2.get("ok"),
              (r, node("left-badge").state.get("visor"), r2))
        # a second tab takes the helmet over; the first lets go and does not fight back
        page2 = await browser.new_page(viewport={"width": 1280, "height": 900})
        await page2.goto(url)
        await page2.wait_for_function("window.__sim && window.__sim.link === 3", timeout=30000)
        await page.wait_for_function("document.getElementById('takenOver').classList.contains('show')", timeout=10000)
        await asyncio.sleep(3)
        sims = sorted(x.node for x in ctx["sessions"].values() if x.helmet == "sim")
        check("a second tab takes over: the first shows it let go, one badge and one turret stay connected",
              sims == ["left-badge", "turret"] and await page2.evaluate("window.__sim.link") == 3, sims)
        await browser.close()

    # a simulator key from before the simulator had its own helmet moves to "sim"
    store = ctx["devices"]
    dev = next(d for d, v in store.devices.items() if v.get("node") == "web-sim")
    store.devices[dev].pop("helmet", None)
    async with http.get(f"http://127.0.0.1:{JV}/api/sim-key") as r:
        same = (await r.json())["device"] == dev
    check("an old simulator key (no helmet) is moved to helmet sim, same key", same and store.helmet_for(dev) == "sim",
          (same, store.helmet_for(dev)))

    async with http.get(f"http://127.0.0.1:{JV}/sim/../gateway.py") as r:
        check("no path escape from /sim/", r.status == 404, r.status)
    async with http.post(f"http://127.0.0.1:{JV}/api/sim-model", data=b"junk",
                         headers={"Content-Type": "application/octet-stream"}) as r:
        check("model upload checks the format", r.status == 400, r.status)
    async with http.post(f"http://127.0.0.1:{JV}/api/sim-model", data=b"HLM1....",
                         headers={"Content-Type": "text/plain"}) as r:
        check("model upload needs a preflighted content type", r.status == 415, r.status)
    import struct
    big = b"HLM1" + struct.pack("<I", 2) + b"{}" + bytes(3 * 1024 * 1024)      # a real model is ~6.5 MB
    async with http.post(f"http://127.0.0.1:{JV}/api/sim-model", data=big,
                         headers={"Content-Type": "application/octet-stream"}) as r:
        check("a model of several MB is accepted (over the API's 1 MB body limit)", r.status == 200, r.status)

    await http.close()
    await jr.cleanup()
    await fr.cleanup()
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed; screenshots in {SHOTS}")
    return not bad


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
