"""Writes server/jarvis/testdata/vision_rooms/: the vision check's random rooms (seeds 1-3) as the
turret camera sees each thing (640 x 480 JPEG), with the question the wearer would ask and the
answer key. For testing vision models offline (python -m jarvis.llm_ab). Needs headless Chrome;
runs Jarvis with fake models like the other web tests, and the helmet model built from the CAD
(helmet_model.bin: the turret camera sits where the CAD puts it).
    python3 tests/make_vision_rooms.py path/to/helmet_model.bin"""
import asyncio
import base64
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))
import fake_services  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402
from test_e2e import FAKE, JV, jarvis, start  # noqa: E402

OUT = ROOT / "server" / "jarvis" / "testdata" / "vision_rooms"


async def main():
    await start(fake_services.make_app(), FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    tmp = Path(tempfile.mkdtemp())
    await jarvis({"server": {"device_key": "k", "log_dir": str(tmp / "logs"), "devices_file": str(tmp / "d.json")},
                  "llm": {"url": base}, "asr": {"backend": "mlx", "url": base}, "tts": {"backend": "mlx", "url": base}})
    import aiohttp
    async with aiohttp.ClientSession() as http:
        async with http.post(f"http://127.0.0.1:{JV}/api/sim-model", data=Path(sys.argv[1]).read_bytes(),
                             headers={"Content-Type": "application/octet-stream"}) as r:
            assert r.status == 200, await r.text()
    async with async_playwright() as pw:
        b = await pw.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--enable-unsafe-swiftshader"])
        page = await b.new_page(viewport={"width": 1440, "height": 960})
        await page.goto(f"http://127.0.0.1:{JV}/sim/")
        await page.wait_for_function("window.__sim && window.__sim.turretNode === 'online' && window.__eval"
                                     " && document.getElementById('tcam').classList.contains('show')",
                                     timeout=60000)
        await page.wait_for_function("window.__sim.turretImu && window.__sim.turretImu.state === 'aligned'",
                                     timeout=30000)
        shots = await page.evaluate("__eval.snapshots([1, 2, 3])")
        await b.close()
    OUT.mkdir(parents=True, exist_ok=True)
    for f in OUT.glob("*.jpg"):
        f.unlink()
    index = []
    for i, s in enumerate(shots):
        name = f"room{s['seed']}_{i:02d}_{s['item']['kind']}.jpg"
        (OUT / name).write_bytes(base64.b64decode(s["jpg"]))
        index.append({"file": name, "seed": s["seed"], "question": s["question"], **s["item"]})
    (OUT / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    print(f"{len(index)} pictures in {OUT}")


asyncio.run(main())
