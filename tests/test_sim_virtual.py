"""The web simulator on its virtual clock (sim/web/virtual.js), against a scripted Jarvis: the
firmware's timing checked to the millisecond, and the same run twice gives the same result.

    python3 tests/test_sim_virtual.py          (needs: pip install playwright; Chrome)

What it checks, with the badge, receiver and turret firmware in WebAssembly:
  - the visor opens in 10000/12 ms and closes in 10000/7 ms (the badge sets the receiver's speed);
  - a turret command that arrives while the visor moves waits for it (the interlock), then is
    acked on arrival;
  - two runs from a fresh page give identical event logs (commands, acks, visor travel).
"""
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "server" / "jarvis" / "sim_web"
VIRTUAL = ROOT / "sim" / "web"
CHROME = "/usr/bin/google-chrome"
results = []


def check(name, ok, info=""):
    results.append((name, bool(ok)))
    print(f"  {'✓' if ok else '✗'} {name}" + ("" if ok else f"  [{info}]"))


async def route(r):
    path = urlparse(r.request.url).path
    if path in ("/sim", "/sim/"):
        f = WEB / "index.html"
    elif path == "/sim/audio.js":
        f = VIRTUAL / "virtual_audio.js"
    elif path.startswith("/sim/"):
        f = WEB / path[5:]
    else:
        f = None
    if not f or not f.is_file():
        return await r.fulfill(status=404, body="")
    types = {".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm"}
    await r.fulfill(body=f.read_bytes(), headers={"Content-Type": types.get(f.suffix, "application/octet-stream")})


# Jarvis's side: three turns, as the server would run them (ms after the transcript).
TURNS = [
    {"heard": "open the visor", "asr": 140, "steps": [{"at": 0, "cmd": "visor_set", "args": {"open": True}}]},
    {"heard": "close the visor and look left", "asr": 140, "steps": [
        {"at": 0, "cmd": "visor_set", "args": {"open": False}},
        {"at": 200, "cmd": "turret_aim", "args": {"yaw": -35, "pitch": -20}}]},
]


async def run_once(browser):
    page = await browser.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.add_init_script(path=str(VIRTUAL / "jarvis_link.js"))
    await page.add_init_script(path=str(VIRTUAL / "virtual.js"))
    await page.route("**/*", route)
    await page.goto("http://localhost:8765/sim/")
    for _ in range(120):
        if await page.evaluate("!!(window.__sim && window.__sim.ready && window.__view)"):
            break
        await asyncio.sleep(0.25)
    await page.evaluate("(t) => { __virtual.turns = t; }", TURNS)
    for _ in range(40):                          # the badge finds "Jarvis", the receiver finds the badge
        await page.evaluate("__virtual.run(1000)")
        if await page.evaluate("__sim.link === 3 && __sim.visor === 'closed' && __sim.turretNode === 'online'"):
            break
    ready = await page.evaluate("[__sim.link, __sim.visor, __sim.turretNode]")
    t0 = await page.evaluate("__virtual.now()")
    samples = []                                  # (ms, visor travel, turret yaw)

    async def advance(ms):
        for _ in range(int(ms / 10)):
            await page.evaluate("__virtual.frame(10, null, false)")
            s = await page.evaluate("[__virtual.now(), window.__sim.travel ?? 0, window.__sim.turretPose ? __sim.turretPose.yaw : 0]")
            samples.append((round(s[0] - t0), round(s[1], 4), round(s[2], 2)))

    for _ in range(2):                            # hold the pad 0.4 s for each turn
        await page.evaluate("__virtual.key('Space', true)")
        await advance(400)
        await page.evaluate("__virtual.key('Space', false)")
        await advance(2600)
    log = await page.evaluate("__virtual.cmdLog")
    await page.close()
    for c in log:
        c["at"] = round(c["at"] - t0)
    return {"ready": ready, "log": log, "samples": samples, "errors": errors}


def span(samples, start_pred, end_pred, after=0):
    a = next((t for t, tr, _ in samples if t >= after and start_pred(tr)), None)
    b = next((t for t, tr, _ in samples if a is not None and t > a and end_pred(tr)), None)
    return (b - a) if a is not None and b is not None else None


async def main():
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=CHROME, args=["--enable-unsafe-swiftshader"])
        one = await run_once(browser)
        two = await run_once(browser)
        await browser.close()

    check("setup: the badge firmware is online, the receiver found, the turret online",
          one["ready"] == [3, "closed", "online"], one["ready"])
    s = one["samples"]
    # sim.travel is read from the panel (every ~120 ms); the moves are timed from the samples
    opened = span(s, lambda tr: tr > 0, lambda tr: tr >= 1)
    closed_at = next((t for t, tr, _ in s if t > 3000 and tr < 1), None)
    closed = span(s, lambda tr: tr < 1, lambda tr: tr <= 0, after=3000)
    check("the visor opens in about 0.83 s (speed 12)", opened is not None and 700 <= opened <= 960, opened)
    check("and closes in about 1.43 s (speed 7)", closed is not None and 1300 <= closed <= 1560, closed)
    acks = {c["name"]: c for c in one["log"] if "ack" in c}
    sent = {c["name"]: c for c in one["log"] if "ack" not in c}
    aim_sent, aim_ack = sent.get("turret_aim", {}).get("at"), acks.get("turret_aim", {}).get("at")
    check("a turret command during the visor move waits for it (interlock), then is acked on arrival",
          aim_ack is not None and closed_at is not None and aim_ack >= closed_at + closed - 150
          and acks["turret_aim"]["ok"], (aim_sent, aim_ack, closed_at, closed))
    check("every command reached its node and was acked",
          all(c.get("node") in ("left-badge", "turret") for c in one["log"] if "ack" not in c)
          and all(c["ok"] for c in one["log"] if "ack" in c) and len(acks) == 2, one["log"])
    check("deterministic: a second run from a fresh page gives the same log, to the millisecond",
          one["log"] == two["log"] and one["samples"] == two["samples"],
          json.dumps([one["log"], two["log"]])[:400])
    check("no errors in the page", not one["errors"] and not two["errors"], (one["errors"] + two["errors"])[:3])
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return not bad


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
