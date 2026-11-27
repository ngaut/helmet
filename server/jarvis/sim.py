"""The web simulator at /sim/: the two badges (firmware compiled to WebAssembly), the helmet in 3D
and the left badge's Jarvis client, in a Chrome page. Local only, like the admin page.

    GET  /sim/                 the page and its files (sim_web/)
    GET  /sim/helmet_model.bin the helmet model, once imported (404 before)
    POST /api/sim-model        store the helmet model (application/octet-stream, helmet_model.bin form)
    GET  /api/sim-key          the simulator's own device id and key

The simulator is a device like a paired badge ("web-sim" in the admin page's list), so it can be
revoked there; the next /api/sim-key makes a new key.
"""
import logging
import re
import struct
from pathlib import Path

from aiohttp import web

log = logging.getLogger("jarvis.sim")
WEB = Path(__file__).parent / "sim_web"
NODE = "web-sim"
MAX_MODEL = 64 * 1024 * 1024
# The helmet preview artifact may also send its parts straight here (CORS), from its own frame.
PREVIEW_ORIGIN = re.compile(r"^https://[0-9a-f-]+\.frame\.claudeusercontent\.com$")


def cors(request):
    origin = request.headers.get("Origin", "")
    if not PREVIEW_ORIGIN.match(origin):
        return {}
    return {"Access-Control-Allow-Origin": origin, "Access-Control-Allow-Methods": "POST",
            "Access-Control-Allow-Headers": "Content-Type", "Access-Control-Allow-Private-Network": "true",
            "Vary": "Origin"}
TYPES = {".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm", ".css": "text/css",
         ".bin": "application/octet-stream", ".png": "image/png", ".svg": "image/svg+xml"}


def model_path(ctx):
    return Path(ctx["cfg"]["server"]["devices_file"]).parent / "helmet_model.bin"


def setup(app, ctx_key):
    async def page(request):
        name = request.match_info.get("name") or "index.html"
        if name == "helmet_model.bin":
            p = model_path(request.app[ctx_key])
        else:
            p = (WEB / name).resolve()
            if WEB.resolve() not in p.parents and p.parent != WEB.resolve():
                raise web.HTTPNotFound()
        if not p.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(p, headers={"Content-Type": TYPES.get(p.suffix, "application/octet-stream"),
                                            "Cache-Control": "no-cache"})

    async def sim_key(request):
        store = request.app[ctx_key]["devices"]
        for device, d in store.devices.items():
            if d.get("node") == NODE:
                return web.json_response({"device": device, "key": d["key"]}, headers={"Cache-Control": "no-store"})
        device, key = store.add(NODE, request.remote)
        log.info("simulator device %s created", device)
        return web.json_response({"device": device, "key": key}, headers={"Cache-Control": "no-store"})

    async def sim_model_preflight(request):
        h = cors(request)
        return web.Response(status=204 if h else 403, headers=h)

    async def sim_model(request):
        resp = await _sim_model(request)
        resp.headers.update(cors(request))
        return resp

    async def _sim_model(request):
        if request.content_length and request.content_length > MAX_MODEL:
            return web.json_response({"ok": False, "error": "too large"}, status=413)
        data = await request.read()
        if len(data) < 8 or data[:4] != b"HLM1" or len(data) > MAX_MODEL:
            return web.json_response({"ok": False, "error": "not a helmet_model.bin"}, status=400)
        (n,) = struct.unpack_from("<I", data, 4)
        if 8 + n > len(data):
            return web.json_response({"ok": False, "error": "truncated"}, status=400)
        p = model_path(request.app[ctx_key])
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)
        log.info("helmet model stored: %s (%d bytes)", p, len(data))
        return web.json_response({"ok": True, "bytes": len(data)})

    app.router.add_get("/sim", lambda r: web.HTTPFound("/sim/"))
    app.router.add_get("/sim/", page)
    app.router.add_get("/sim/{name:[A-Za-z0-9_./-]+}", page)
    app.router.add_get("/api/sim-key", sim_key)
    app.router.add_post("/api/sim-model", sim_model)
    app.router.add_route("OPTIONS", "/api/sim-model", sim_model_preflight)
