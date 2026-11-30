"""The web simulator as deployed on Vercel (sim/cloud, api/*.mjs), end to end in headless Chrome,
with fake model services behind the functions:
the access code gates the functions and the page; the page's own Jarvis (cloud.js) passes the
firmware's handshake; a typed turn reaches the model with the Mac's system prompt and tools and
its visor_set reaches the badge's firmware, which acks it; the voice comes from the service and
plays through the badge; hold-to-talk goes to the service's transcription; the turret moves; a
look takes the turret camera's picture to the model; jarvis.json is up to date.

    python3 tests/test_cloud.py          (needs: node, pip install playwright; Chrome)
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "sim/cloud"))

import fake_services                     # noqa: E402
from playwright.async_api import async_playwright   # noqa: E402

import build                             # noqa: E402
import export                            # noqa: E402
from test_e2e import check, results, start  # noqa: E402

CHROME = "/usr/bin/google-chrome"
FAKE, DEV, DEV_OPEN = 18911, 18912, 18913
CODE = "test-access-code"                # (only for this test)


def post(port, path, body=b"{}", code=None, ctype="application/json"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST",
                                 headers={"Content-Type": ctype, **({"x-access-code": code} if code is not None else {})})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


async def devserver(dist, port, env):
    p = subprocess.Popen(["node", str(ROOT / "sim/cloud/devserver.mjs"), str(dist), str(port)],
                         env={**os.environ, **env}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=1)
            return p
        except OSError:
            await asyncio.sleep(0.1)
    raise RuntimeError("devserver did not start")


async def main():
    print("jarvis.json")
    check("sim/cloud/jarvis.json is up to date with server/jarvis (python3 sim/cloud/export.py)",
          (ROOT / "sim/cloud/jarvis.json").read_text() == export.text())

    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    dist = Path(tempfile.mkdtemp()) / "dist"
    build.build(dist)
    env = {"ACCESS_CODE": CODE, "LLM_URL": f"http://127.0.0.1:{FAKE}/v1", "LLM_MODEL": "fake-llm",
           "LLM_API_KEY": "fake-key", "TTS_MODEL": "fake-tts", "TTS_VOICE": "fake", "ASR_MODEL": "fake-asr"}
    dev = await devserver(dist, DEV, env)
    unset = await devserver(dist, DEV_OPEN, {k: v for k, v in env.items() if k != "ACCESS_CODE"})

    print("the functions")
    st, b = post(DEV, "/api/config", code="wrong")
    check("a wrong access code is refused", st == 401, (st, b))
    st, b = post(DEV, "/api/llm", json.dumps({"messages": [{"role": "user", "content": "hi"}]}).encode())
    check("no access code, no model", st == 401 and not fake["llm_requests"], st)
    st, b = post(DEV_OPEN, "/api/config", code="")
    check("without ACCESS_CODE on the server nobody gets in", st == 503 and b"ACCESS_CODE" in b, (st, b))
    st, b = post(DEV, "/api/config", code=CODE)
    j = json.loads(b)
    check("the right code: what the server offers, and no secrets",
          st == 200 and j == {"ok": True, "llm": True, "tts": True, "asr": True}, (st, b))
    st, b = post(DEV, "/api/llm", b"{}", code=CODE)
    check("a request without messages is refused", st == 400, st)
    unset.kill()

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=CHROME, args=[
            "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
            "--autoplay-policy=no-user-gesture-required", "--enable-unsafe-swiftshader"])
        page = await browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "404" not in m.text and "401" not in m.text
                and errors.append(m.text))         # (401: the wrong code tried on purpose)
        await page.goto(f"http://127.0.0.1:{DEV}/")
        print("the page")
        await page.wait_for_selector("#cloudGate input", timeout=10000)
        await page.fill("#cloudGate input", "wrong")
        await page.click("#cloudGate button")
        await page.wait_for_function("document.querySelector('#cloudGate .err').textContent.length > 0")
        check("the page asks for the access code and refuses a wrong one",
              "wrong access code" in await page.locator("#cloudGate .err").text_content())
        await page.fill("#cloudGate input", CODE)
        await page.click("#cloudGate button")
        await page.wait_for_function("!document.getElementById('cloudGate') && window.__cloud.cfg", timeout=10000)
        check("the right code opens it, and the browser keeps it",
              await page.evaluate("localStorage.getItem('helmetAccessCode')") == CODE)

        await page.wait_for_function("window.__sim && window.__sim.link === 3", timeout=30000)
        check("the badge firmware's own client passes the handshake with the page's Jarvis (cloud.js)", True)
        for _ in range(200):
            if await page.evaluate("(window.__sim.badgeCaps || []).includes('visor')"):
                break
            await asyncio.sleep(0.1)
        check("the visor receiver is found: the firmware adds the visor cap",
              await page.evaluate("(window.__sim.badgeCaps || []).includes('visor')"))
        check("the helmet model is part of the site", await page.locator("#drop.show").count() == 0)

        await page.fill("#text", "close the visor please")
        await page.press("#text", "Enter")
        await page.wait_for_function("document.querySelectorAll('.msg.ai').length > 0", timeout=15000)
        await page.wait_for_function("window.__sim.phase === 'idle' && window.__cloud.history.length >= 2",
                                     timeout=20000)
        req = fake["llm_requests"][-1]
        names = [t["function"]["name"] for t in req.get("tools", [])]
        sysmsg = req["messages"][0]["content"]
        check("the model gets the Mac's system prompt, the live status and the tools the helmet has",
              sysmsg.startswith("You are Jarvis, the voice assistant built into a smart helmet")
              and "a visor that opens and closes" in sysmsg and "visor_set" in names and "turret_aim" in names
              and "badge_program" not in names and any("Live status" in str(m.get("content")) for m in req["messages"])
              and req["model"] == "fake-llm", (names, sysmsg[:80]))
        logs = await page.evaluate("window.__cloud.log")
        check("its visor_set reaches the badge's firmware, which acks it", any("visor_set ok" in x for x in logs), logs)
        reply = await page.locator(".msg.ai").last.text_content()
        check("the reply is on the page", "visor" in reply.lower(), reply)
        check("the voice comes from the service (TTS_MODEL) and plays through the badge",
              any(r.get("model") == "fake-tts" and "visor" in r.get("input", "").lower() for r in fake["tts_requests"])
              and not any("tts:" in x for x in await page.evaluate("window.__cloud.log")),
              (fake["tts_requests"][-1:], await page.evaluate("window.__cloud.log")))

        n = await page.locator(".msg.ai").count()
        await page.fill("#text", "turn the turret left")
        await page.press("#text", "Enter")
        await page.wait_for_function(f"document.querySelectorAll('.msg.ai').length > {n}", timeout=15000)
        await page.wait_for_function("window.__sim.phase === 'idle'", timeout=20000)
        await asyncio.sleep(1.0)
        logs = await page.evaluate("window.__cloud.log")
        check("turret_aim goes to the turret's own node", any("turret_aim ok" in x for x in logs), logs[-3:])

        n = await page.locator(".msg.ai").count()
        await page.fill("#text", "describe what you see")
        await page.press("#text", "Enter")
        await page.wait_for_function(f"document.querySelectorAll('.msg.ai').length > {n}", timeout=20000)
        await page.wait_for_function("window.__sim.phase === 'idle'", timeout=20000)
        vis = fake["llm_requests"][-1]
        last = vis["messages"][-1]["content"]
        check("look: the turret camera's picture goes to the model with the vision prompt",
              isinstance(last, list) and last[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
              and "You are looking through a camera" in vis["messages"][0]["content"],
              str(last)[:120])
        said = await page.locator(".msg.ai").last.text_content()
        check("and its answer is said", "picture" in said.lower() or "see" in said.lower() or "red" in said.lower()
              or "green" in said.lower() or "blue" in said.lower(), said)

        n_asr = len(fake["asr_calls"])
        n = await page.locator(".msg.ai").count()
        box = await page.locator("#left").bounding_box()          # (as test_sim_web: the badge's own pad)
        await page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.42)
        await page.mouse.down()
        await page.wait_for_function("window.__sim.talking === true", timeout=8000)
        await asyncio.sleep(1.5)
        await page.mouse.up()
        try:
            await page.wait_for_function(f"document.querySelectorAll('.msg.ai').length > {n}", timeout=20000)
        except Exception:
            print(await page.evaluate("window.__cloud.log"), fake["asr_calls"], (await page.locator("#log").text_content())[-800:])
            raise
        await page.wait_for_function("window.__sim.phase === 'idle'", timeout=20000)
        heard = [m for m in fake["llm_requests"][-1]["messages"] if m["role"] == "user"][-1]["content"]
        check("hold to talk: the badge's microphone goes to the service's transcription (ASR_MODEL)",
              len(fake["asr_calls"]) == n_asr + 1 and fake["asr_calls"][-1] >= 0.3 and heard == "把面罩合上",
              (fake["asr_calls"], heard, await page.evaluate("window.__cloud.log.slice(-4)")))

        check("no errors on the page", not errors, errors[:5])
        await browser.close()
    dev.kill()
    await fr.cleanup()
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return not bad


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
