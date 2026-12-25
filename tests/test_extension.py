"""Load the real unpacked extension in Chrome and drive a real third-party motion game with it.

    python tests/test_extension.py [game_dir]

game_dir defaults to a local copy of Cyber Orb (https://github.com/EnclaveGames/Cyber-Orb, the
game behind https://orb.enclavegames.com/), which reads `deviceorientation` beta/gamma.
Needs: pip install playwright, and Chrome (CHROME env var, default /usr/bin/google-chrome)."""
import functools
import json
import http.server
import math
import os
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"
GAME = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/orb")
PORT = 8899
ORIGIN = f"http://127.0.0.1:{PORT}"
FRAME_PORT, PORTAL_PORT, OTHER_PORT = 8900, 8901, 8902   # game iframe origin / embedding "portal" / a portal not enabled
PORTAL = f"http://127.0.0.1:{PORTAL_PORT}"
OTHER = f"http://127.0.0.1:{OTHER_PORT}"
VERSION = json.loads((EXT / "manifest.json").read_text())["version"]
SHOTS = Path(tempfile.gettempdir()) / "extension_shots"
FRAME_ORIGIN = f"http://localhost:{FRAME_PORT}"     # a different origin than the portal (like itch.zone vs itch.io)
results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{info}]" if info and not cond else ""))


def serve(directory, port=PORT):
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    handler = functools.partial(Quiet, directory=str(directory))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def pose_packet(pitch_up_deg=0.0, roll_right_deg=0.0, seq=0):
    """A BLE pose packet as the badge firmware will send it (head frame: x right, y forward, z up)."""
    def q_axis(axis, deg):
        h = math.radians(deg) / 2
        return [math.cos(h)] + [math.sin(h) * a for a in axis]

    def qmul(a, b):
        return [a[0]*b[0]-a[1]*b[1]-a[2]*b[2]-a[3]*b[3], a[0]*b[1]+a[1]*b[0]+a[2]*b[3]-a[3]*b[2],
                a[0]*b[2]-a[1]*b[3]+a[2]*b[0]+a[3]*b[1], a[0]*b[3]+a[1]*b[2]-a[2]*b[1]+a[3]*b[0]]
    q = qmul(q_axis((1, 0, 0), pitch_up_deg), q_axis((0, 1, 0), roll_right_deg))   # Rx(pitch) * Ry(roll)
    return list(struct.pack("<H4h3h3h", seq, *[round(v * 16384) for v in q], 0, 0, 0, 0, 0, 1000))


def main():
    srv = serve(GAME)
    srv2 = serve(GAME, FRAME_PORT)
    portal = Path(tempfile.mkdtemp())
    (portal / "portal.html").write_text(
        f'<!doctype html><title>Game portal</title><body style="margin:0;background:#222;color:#ccc">'
        f'<p>Some game portal</p><iframe src="{FRAME_ORIGIN}/index.html" width="340" height="500" '
        f'style="border:0"></iframe></body>')
    srv3 = serve(portal, PORTAL_PORT)
    srv4 = serve(portal, OTHER_PORT)
    SHOTS.mkdir(exist_ok=True)
    chrome = os.environ.get("CHROME", "/usr/bin/google-chrome")
    with sync_playwright() as pw, tempfile.TemporaryDirectory() as profile:
        ctx = pw.chromium.launch_persistent_context(
            profile, executable_path=chrome, headless=True,
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--headless=new",
                  "--no-sandbox", "--autoplay-policy=no-user-gesture-required"])
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=10000)
        check("extension service worker loaded", sw is not None)

        page = ctx.new_page()
        page.wait_for_timeout(300)
        st = sw.evaluate("() => chrome.storage.local.get(['origins'])")
        check("Cyber Orb's site is enabled out of the box", "https://orb.enclavegames.com" in st.get("origins", []), st)
        page.goto(ORIGIN + "/index.html")
        page.wait_for_timeout(500)
        check("not active on a site that was not enabled", page.evaluate("!window.__helmetMotion"))

        # Same as clicking the toolbar button on this site (minus the reload, done below)
        sw.evaluate(f"""async () => {{
            await chrome.storage.local.set({{origins: ["{ORIGIN}"]}});
            await syncRegistration(await getState());
        }}""")
        page.reload()
        page.wait_for_function("window.__helmetMotion && window.Phaser && Phaser.GAMES && Phaser.GAMES[0]",
                               timeout=10000)
        check("shim injected after enabling the site", page.evaluate("window.__helmetMotion.version") == VERSION)
        check("panel shown", page.evaluate("!!document.querySelector('body > div') && "
                                            "!!document.querySelector('body > div').shadowRoot"))

        got = page.evaluate("""() => new Promise(res => {
            const seen = {o: 0, m: 0};
            addEventListener('deviceorientation', e => { seen.o++; seen.b = e.beta; });
            addEventListener('devicemotion', e => { seen.m++; seen.z = e.accelerationIncludingGravity.z; });
            setTimeout(() => res(seen), 500);
        })""")
        check("deviceorientation + devicemotion at about 60 Hz", 20 <= got["o"] <= 40 and 20 <= got["m"] <= 40, got)
        check("level head = phone lying flat (beta 0, gravity on +z)",
              abs(got["b"]) < 0.5 and abs(got["z"] - 9.81) < 0.05, got)

        # Start the game itself and let it settle
        page.wait_for_timeout(1500)
        page.evaluate("Phaser.GAMES[0].state.start('Game')")
        page.wait_for_function("window.Ball && Ball._player && Ball._player.body", timeout=10000)
        page.wait_for_timeout(800)

        def ball():
            return page.evaluate("({x: Ball._player.x, y: Ball._player.y})")

        def run(head, ms=700):
            page.evaluate(f"__helmetMotion.setHead({head})")
            a = ball()
            page.wait_for_timeout(ms)
            b = ball()
            page.evaluate("__helmetMotion.setHead({pitch: 0, roll: 0, yaw: 0})")
            page.wait_for_timeout(300)
            return b["x"] - a["x"], b["y"] - a["y"]

        dx, dy = run("{pitch: 0, roll: 0}")
        check("level head: the orb stays put", abs(dx) < 3 and abs(dy) < 3, (dx, dy))
        dx, dy = run("{roll: 20}")
        check("tilt head right: the orb rolls right", dx > 10, (dx, dy))
        dx, dy = run("{roll: -20}")
        check("tilt head left: the orb rolls left", dx < -10, (dx, dy))
        dx, dy = run("{pitch: 20}")
        check("nod down: the orb rolls forward (up the screen)", dy < -10, (dx, dy))

        # Through the BLE packet path (what the badge will send), incl. recenter
        page.evaluate(f"__helmetMotion.feedPosePacket({pose_packet(5, 0)})")      # becomes "straight ahead"
        page.evaluate(f"__helmetMotion.feedPosePacket({pose_packet(5, 25)})")
        h = page.evaluate("__helmetMotion.head()")
        check("BLE pose packet -> head roll relative to the first packet", abs(h["roll"] - 25) < 0.5
              and abs(h["pitch"]) < 0.5, h)
        page.evaluate(f"__helmetMotion.feedPosePacket({pose_packet(-15, 0)})")
        h = page.evaluate("__helmetMotion.head()")
        check("BLE pose packet: chin down 20° from start = pitch +20 (nod down)", abs(h["pitch"] - 20) < 0.5, h)
        page.evaluate("__helmetMotion.recenter()")
        page.evaluate(f"__helmetMotion.feedPosePacket({pose_packet(-15, 0)})")
        h = page.evaluate("__helmetMotion.head()")
        check("recenter makes the current pose straight ahead", abs(h["pitch"]) < 0.5 and abs(h["roll"]) < 0.5, h)

        page.evaluate("__helmetMotion.settings.preset = 'upright'")
        page.wait_for_timeout(100)
        e = page.evaluate("__helmetMotion.emitted()")
        check("'upright' preset: level head = phone held up (beta 90)", abs(e["beta"] - 90) < 1, e)
        page.evaluate("__helmetMotion.settings.preset = 'flat'")

        page.screenshot(path=str(SHOTS / "cyber_orb.png"))

        # ---- the same game embedded in a cross-origin iframe, as on itch.io
        print("cross-origin iframe")
        page.goto(PORTAL + "/portal.html")
        sw.evaluate(f"""async () => {{
            const s = await chrome.storage.local.get(["origins"]);
            await chrome.storage.local.set({{origins: [...(s.origins || []), "{PORTAL}"]}});
            await syncRegistration(await getState());
        }}""")
        page.reload()
        page.wait_for_timeout(1500)
        frame = next((f for f in page.frames if f.url.startswith(FRAME_ORIGIN)), None)
        check("game iframe found", frame is not None, [f.url for f in page.frames])
        frame.wait_for_function("window.__helmetMotion && window.Phaser && Phaser.GAMES && Phaser.GAMES[0]",
                                timeout=10000)
        check("shim injected into the cross-origin game iframe", frame.evaluate("!!window.__helmetMotion"))
        st = sw.evaluate("() => chrome.storage.local.get(['frameOrigins'])")
        check("iframe origin remembered for the portal", FRAME_ORIGIN in st["frameOrigins"].get(PORTAL, []), st)
        reg = sw.evaluate("() => chrome.scripting.getRegisteredContentScripts()")
        check("iframe origin registered for document_start", any(f"{FRAME_ORIGIN}/*" in r["matches"] for r in reg),
              reg)
        check("panel only in the top frame", frame.evaluate("!document.querySelector('body > div[style*=\"2147483647\"]')")
              and page.evaluate("!!document.querySelector('body > div[style*=\"2147483647\"]')"))
        page.wait_for_timeout(1500)
        frame.evaluate("Phaser.GAMES[0].state.start('Game')")
        frame.wait_for_function("window.Ball && Ball._player && Ball._player.body", timeout=10000)
        page.wait_for_timeout(800)

        def fball():
            return frame.evaluate("({x: Ball._player.x, y: Ball._player.y})")
        page.evaluate("__helmetMotion.setHead({roll: 20})")          # head pose set in the TOP frame
        a = fball()
        page.wait_for_timeout(700)
        b = fball()
        page.evaluate("__helmetMotion.setHead({roll: 0, pitch: 0})")
        check("head tilt in the top frame rolls the orb inside the iframe", b["x"] - a["x"] > 10, (a, b))
        page.evaluate("__helmetMotion.settings.preset = 'upright'")
        page.wait_for_timeout(200)
        check("settings follow into the iframe", frame.evaluate("__helmetMotion.settings.preset") == "upright")
        page.evaluate("__helmetMotion.settings.preset = 'flat'")
        frame.evaluate("window.__keys = []; addEventListener('keydown', e => __keys.push(e.key), true)")
        page.evaluate("__helmetMotion.press(' ')")                      # what a nod mapped to Space does
        page.wait_for_timeout(300)
        check("nod key press reaches the game inside the iframe", frame.evaluate("__keys") == [" "],
              frame.evaluate("__keys"))
        page.screenshot(path=str(SHOTS / "iframe.png"))

        # ---- the iframe's origin outside the enabled portal: the shim stays out of the way
        page.goto(FRAME_ORIGIN + "/index.html")
        page.wait_for_function("window.Phaser && Phaser.GAMES && Phaser.GAMES[0]", timeout=10000)
        check("the iframe's origin opened as a page of its own: no shim, no panel",
              page.evaluate("!window.__helmetMotion && !document.querySelector('body > div[style*=\"2147483647\"]')"))
        page.goto(OTHER + "/portal.html")
        page.wait_for_timeout(1000)
        frame = next((f for f in page.frames if f.url.startswith(FRAME_ORIGIN)), None)
        got = frame.evaluate("""() => new Promise(res => {
            let n = 0;
            addEventListener('deviceorientation', () => n++);
            setTimeout(() => res({n, active: window.__helmetMotion ? __helmetMotion.active() : null,
                                  orientation: typeof window.orientation}), 400);
        })""")
        check("the same iframe inside a site that is not enabled: no motion events",
              got["n"] == 0 and not got["active"] and got["orientation"] == "undefined", got)
        ctx.close()
    srv.shutdown()
    srv2.shutdown()
    srv3.shutdown()
    srv4.shutdown()
    print(f"\n{sum(results)}/{len(results)} passed")
    return all(results)


if __name__ == "__main__":
    t = time.time()
    ok = main()
    print(f"({time.time() - t:.1f}s)")
    sys.exit(0 if ok else 1)
