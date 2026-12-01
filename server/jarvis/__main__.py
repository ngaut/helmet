"""python -m jarvis [--config config.toml]"""
import argparse
import asyncio
import logging
from pathlib import Path

import aiohttp
from aiohttp import web

from . import config
from .backends import ASR, LLM, TTS
from . import pairing
from .camera import Camera
from .gateway import make_app

ROOT = Path(__file__).resolve().parents[2]


async def _warmup_vision(ctx):
    """One small request so the vision model and its image path are compiled before the first look."""
    if not ctx.get("vision"):
        return
    import base64
    from .camera import test_picture
    url = "data:image/jpeg;base64," + base64.b64encode(test_picture()).decode()
    try:
        await ctx["vision"].stream([{"role": "user", "content": [
            {"type": "text", "text": "Say OK."}, {"type": "image_url", "image_url": {"url": url}}]}], None, lambda s: None)
        logging.info("vision model ready")
    except Exception as e:
        logging.warning("vision warm-up failed (does the LLM server take images? tools/9-vision-test.command checks): %s",
                        str(e)[:200])


async def _warmup(ctx):
    await asyncio.gather(ctx["tts"].warmup(), ctx["asr"].warmup(), _warmup_vision(ctx))


def main():
    ap = argparse.ArgumentParser(description="Jarvis helmet server")
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--port", type=int)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    cfg = config.load(a.config)
    if a.port:
        cfg["server"]["port"] = a.port
    log_dir = Path(cfg["server"]["log_dir"])
    if not log_dir.is_absolute():                       # relative to the repo, not the current directory
        cfg["server"]["log_dir"] = str(ROOT / log_dir)
    sd = Path(cfg["server"]["scripts_dir"])
    if not sd.is_absolute():
        cfg["server"]["scripts_dir"] = str(ROOT / sd)
    ad = Path(cfg["server"]["apps_dir"])
    if not ad.is_absolute():
        cfg["server"]["apps_dir"] = str(ROOT / ad)
    gf = Path(cfg["server"]["grants_file"])
    if not gf.is_absolute():
        cfg["server"]["grants_file"] = str(ROOT / gf)
    stf = Path(cfg["server"]["standing_file"])
    if not stf.is_absolute():
        cfg["server"]["standing_file"] = str(ROOT / stf)
    dev = Path(cfg["server"]["devices_file"])
    if not dev.is_absolute():
        cfg["server"]["devices_file"] = str(ROOT / dev)
    if cfg["server"]["device_key"] in ("", "change-me"):
        if cfg["server"]["host"] not in ("127.0.0.1", "localhost", "::1"):
            raise SystemExit("server.device_key in config.toml is still the default: anyone on the LAN could "
                             "connect and move the visor. Set it to a random string first.")
        logging.warning("device_key is still the default (allowed because the server only listens locally)")

    ctx = {"cfg": cfg}

    async def on_startup(app):
        http = aiohttp.ClientSession()
        ctx["http"] = http
        ctx["asr"], ctx["llm"], ctx["tts"] = ASR(cfg["asr"], http), LLM(cfg["llm"], http), TTS(cfg["tts"], http)
        if cfg["vision"]["enabled"]:
            ctx["camera"] = Camera(cfg["vision"], cfg["server"]["log_dir"])
            ctx["vision"] = LLM(config.vision_llm(cfg), http)
            ctx["server_caps"] = {"camera"}
            logging.info("vision: camera %s, model %s", cfg["vision"]["source"], ctx["vision"].c["model"])
        ctx["warmup"] = asyncio.create_task(_warmup(ctx))
        s = cfg["server"]
        if s.get("discovery_port") and s["host"] not in ("127.0.0.1", "localhost", "::1"):
            try:
                ctx["discovery"] = await pairing.start_discovery(s["host"], int(s["discovery_port"]), int(s["port"]))
            except OSError as e:
                logging.warning("discovery port %s unavailable: %s", s["discovery_port"], e)

    async def on_cleanup(app):
        ctx["warmup"].cancel()
        if ctx.get("discovery"):
            ctx["discovery"].close()
        if ctx.get("camera"):
            ctx["camera"].close()
        await ctx["http"].close()

    app = make_app(ctx)
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    s = cfg["server"]
    logging.info("Jarvis server: ws://%s:%d/helmet   admin page: http://127.0.0.1:%d/", s["host"], s["port"], s["port"])
    web.run_app(app, host=s["host"], port=s["port"], print=None)


if __name__ == "__main__":
    main()
