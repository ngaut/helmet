"""The web simulator end to end in headless Chrome, against Jarvis with fake model services:
page loads, both badges run (WebAssembly), the client passes the handshake with its own key,
the visor receiver is found and the visor cap reaches Jarvis, a typed turn gets a reply with audio
and a visor_set that the firmware acks, hold-to-talk with the fake microphone makes a transcript,
a dropped preview page becomes the stored model, and revoking the key locks the page out.

    python3 tests/test_sim_web.py          (needs: pip install playwright; Chrome)
"""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import fake_services                     # noqa: E402
from playwright.async_api import async_playwright   # noqa: E402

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
            ("bezel_r", "徽章面圈", "#111111", False, box(92, 0, -10, 110, 60, 50))]:
        parts.append({"name": name, "label": label, "color": color, "moving": moving, "v": b[0], "i": b[1]})
    return ("<html><script>var PARTS=" + json.dumps(parts) + ',CFG={"pivot": [85, 28], "open": 100};\n'
            "</script></html>")


async def main():
    SHOTS.mkdir(exist_ok=True)
    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    tmp = Path(tempfile.mkdtemp())
    ctx, jr, http = await jarvis({"server": {"device_key": "secret-k", "log_dir": str(tmp / "logs"),
                                             "devices_file": str(tmp / "devices.json")},
                                  "llm": {"url": base}, "asr": {"backend": "mlx", "url": base},
                                  "tts": {"backend": "mlx", "url": base}})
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

        await page.wait_for_function("window.__sim && window.__sim.link === 3", timeout=15000)
        sess = next(iter(ctx["sessions"].values()))
        check("page connects with its own device key (web-sim) and passes the handshake",
              sess.node == "web-sim" and sess.device != "shared"
              and any(d["node"] == "web-sim" for d in ctx["devices"].listing()), sess.node)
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
        turn = ctx["turns"][0]
        check("visor_set acked by the firmware (jv_visor_link) through the page",
              any(t.get("name") == "visor_set" and t.get("ok") for t in turn.get("tools", [])) or "closed" in reply,
              json.dumps(turn.get("tools", turn))[:300])
        await page.screenshot(path=str(SHOTS / "1_typed.png"))

        # hold to talk on the badge itself (fake microphone: a tone), through the firmware's pad
        n_asr = len(fake["asr_calls"])
        box = await page.locator("#left").bounding_box()
        await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.42)
        await page.mouse.down()
        await page.wait_for_function("window.__sim.talking === true", timeout=5000)
        await asyncio.sleep(1.5)
        await page.mouse.up()
        await page.wait_for_function("window.__sim.talking === false", timeout=5000)
        for _ in range(100):
            if len(fake["asr_calls"]) > n_asr:
                break
            await asyncio.sleep(0.1)
        got = fake["asr_calls"][-1] if len(fake["asr_calls"]) > n_asr else None
        check("hold the badge screen: microphone audio goes up as pcm16 and is transcribed",
              got is not None and got > 1.0, got)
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
        check("no errors in the page", not errors, errors[:3])

        # revoke on the admin page's API: the page is locked out and says so
        dev = next(d["device"] for d in ctx["devices"].listing() if d["node"] == "web-sim")
        async with http.post(f"http://127.0.0.1:{JV}/api/device", json={"device": dev, "revoke": True}) as r:
            ok = r.status == 200
        await page.wait_for_function("window.__sim.link !== 3", timeout=5000)
        check("revoked: the page goes offline", ok)
        await page.wait_for_function("window.__sim.link === 3", timeout=20000)
        check("and comes back with a fresh key from /api/sim-key",
              sum(1 for d in ctx["devices"].listing() if d["node"] == "web-sim") == 1)
        await browser.close()

    async with http.get(f"http://127.0.0.1:{JV}/sim/../gateway.py") as r:
        check("no path escape from /sim/", r.status == 404, r.status)
    async with http.post(f"http://127.0.0.1:{JV}/api/sim-model", data=b"junk",
                         headers={"Content-Type": "application/octet-stream"}) as r:
        check("model upload checks the format", r.status == 400, r.status)
    async with http.post(f"http://127.0.0.1:{JV}/api/sim-model", data=b"HLM1....",
                         headers={"Content-Type": "text/plain"}) as r:
        check("model upload needs a preflighted content type", r.status == 415, r.status)

    pre = "https://da76b40d-6226-4b3d-aedd-965117aa1044.frame.claudeusercontent.com"
    async with http.options(f"http://127.0.0.1:{JV}/api/sim-model", headers={
            "Origin": pre, "Access-Control-Request-Method": "POST"}) as r:
        good = r.status == 204 and r.headers.get("Access-Control-Allow-Origin") == pre
    async with http.options(f"http://127.0.0.1:{JV}/api/sim-model", headers={
            "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}) as r:
        bad = r.status == 403 and "Access-Control-Allow-Origin" not in r.headers
    check("CORS for the model upload: the preview's frame only", good and bad)

    await http.close()
    await jr.cleanup()
    await fr.cleanup()
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed; screenshots in {SHOTS}")
    return not bad


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
