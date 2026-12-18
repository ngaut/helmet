"""Contact sheets of face styles: each facekit spec (a JSON file of {name: spec}) drawn by the web
simulator's left badge (its firmware, home.lua and facekit.lua) in all eight moods, one row a
style. For trying the renderer and the specs a model writes, without the Mac.

    python3 tests/face_sheet.py specs.json out.png        (needs: playwright, Chrome, Pillow)
"""
import asyncio
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import fake_services                     # noqa: E402
from PIL import Image, ImageDraw         # noqa: E402
from playwright.async_api import async_playwright   # noqa: E402

from jarvis import faces, scripts       # noqa: E402
from test_e2e import FAKE, JV, jarvis, start  # noqa: E402

CHROME = "/usr/bin/google-chrome"
MOODS = ["neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking", "love"]


async def main(spec_file, out):
    specs = json.loads(Path(spec_file).read_text())
    fr = await start(fake_services.make_app(), FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    tmp = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "badge_scripts" / "lib", tmp / "badge_scripts" / "lib")
    ctx, jr, http = await jarvis({"server": {"device_key": "secret-k", "log_dir": str(tmp / "logs"),
                                             "devices_file": str(tmp / "devices.json"),
                                             "scripts_dir": str(tmp / "badge_scripts"),
                                             "face_dir": str(tmp / "face_styles")},
                                  "llm": {"url": base}, "asr": {"backend": "mlx", "url": base},
                                  "tts": {"backend": "mlx", "url": base}})
    rows = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=CHROME, args=["--enable-unsafe-swiftshader",
                                                                          "--autoplay-policy=no-user-gesture-required"])
        page = await browser.new_page(viewport={"width": 1440, "height": 960})
        await page.goto(f"http://127.0.0.1:{JV}/sim/")
        await page.wait_for_function("window.__sim && window.__sim.link === 3", timeout=30000)
        sess = None
        for _ in range(100):
            sess = next((x for x in ctx["sessions"].values() if x.node == "left-badge"), None)
            if sess and sess.files is not None:
                break
            await asyncio.sleep(0.1)
        d = tmp / "face_styles"
        d.mkdir()
        for name, spec in specs.items():
            n = faces.slug(name)
            (d / f"{n}.lua").write_text(faces.spec_lib(faces.normalize(spec), name))
            (d / "current.txt").write_text(n)
            sess.face_error = None
            print(name, await scripts.sync_files(sess, ctx) or "sent", flush=True)
            cells = []
            for m in MOODS:
                await scripts.push(sess, ctx, f"face('{m}')")
                await asyncio.sleep(1.6)
                shot = await page.locator("#left").screenshot()
                im = Image.open(io.BytesIO(shot)).convert("RGB")
                w, h = im.size
                cells.append(im.crop((w // 6, h // 6, w * 5 // 6, h * 5 // 6)).resize((200, 200)))
            err = getattr(sess, "face_error", None)
            if err:
                print("  face_error:", err, flush=True)
            rows.append((name, cells, err))
        await browser.close()
    await jr.cleanup()
    await fr.cleanup()
    await http.close()
    sheet = Image.new("RGB", (8 * 204 + 150, len(rows) * 226), (18, 18, 18))
    g = ImageDraw.Draw(sheet)
    for r, (name, cells, err) in enumerate(rows):
        g.text((8, r * 226 + 90), name[:18], fill=(230, 230, 230))
        if err:
            g.text((8, r * 226 + 110), "ERROR", fill=(255, 80, 80))
        for c, im in enumerate(cells):
            sheet.paste(im, (150 + c * 204, r * 226 + 4))
            if r == 0:
                pass
            g.text((150 + c * 204 + 4, r * 226 + 206), MOODS[c], fill=(160, 160, 160))
    sheet.save(out)
    print("wrote", out)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2]))
