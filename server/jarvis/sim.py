"""The web simulator at /sim/: the two badges (firmware compiled to WebAssembly), the helmet in 3D
and the left badge's Jarvis client, in a Chrome page. Local only, like the admin page.

    GET  /sim/                 the page and its files (sim_web/)
    GET  /sim/helmet_model.bin the helmet model: the newer of the one dropped on the page and the
                               one shipped with the code (sim_web/helmet_model.bin.gz, made from
                               the CAD by cad/sim_model.py), so an update brings the current helmet
    POST /api/sim-model        store the helmet model (application/octet-stream, helmet_model.bin form)
    GET  /api/sim-key          the simulator's own device id and key
    POST /api/sim-restart      "Jarvis restarts" for the simulator's helmet only: its connections
                               close and what Jarvis kept for it (the conversation) is forgotten

The simulator is a device like a paired badge ("web-sim" in the admin page's list), so it can be
revoked there; the next /api/sim-key makes a new key.
"""
import logging
import struct
from pathlib import Path

from aiohttp import web

log = logging.getLogger("jarvis.sim")
WEB = Path(__file__).parent / "sim_web"
NODE = "web-sim"
HELMET = "sim"                # its own helmet: never mixed with the real one (helmet.py)
MAX_MODEL = 64 * 1024 * 1024

TYPES = {".html": "text/html", ".js": "text/javascript", ".wasm": "application/wasm", ".css": "text/css",
         ".bin": "application/octet-stream", ".png": "image/png", ".svg": "image/svg+xml"}


SHIPPED = WEB / "helmet_model.bin.gz"


def model_path(ctx):
    """Where a model dropped on the page is kept."""
    return Path(ctx["cfg"]["server"]["devices_file"]).parent / "helmet_model.bin"


def model_to_serve(ctx):
    """The newer of the dropped model and the shipped one (None if neither exists)."""
    have = [p for p in (model_path(ctx), SHIPPED) if p.is_file()]
    return max(have, key=lambda p: p.stat().st_mtime) if have else None


def setup(app, ctx_key):
    async def page(request):
        name = request.match_info.get("name") or "index.html"
        if name == "helmet_model.bin":
            p = model_to_serve(request.app[ctx_key])
            if p is None:
                raise web.HTTPNotFound()
            if p.suffix == ".gz":                   # gzipped on disk: the browser unpacks it
                return web.Response(body=p.read_bytes(), headers={
                    "Content-Type": "application/octet-stream", "Content-Encoding": "gzip", "Cache-Control": "no-cache"})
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
        device, key = store.add(NODE, request.remote, helmet=HELMET)
        log.info("simulator device %s created", device)
        return web.json_response({"device": device, "key": key}, headers={"Cache-Control": "no-store"})

    async def sim_model(request):
        if request.content_length and request.content_length > MAX_MODEL:
            return web.json_response({"ok": False, "error": "too large"}, status=413)
        data = bytearray()          # read in chunks: the app's 1 MB body limit is for the API, not this
        async for chunk in request.content.iter_chunked(1 << 16):
            data += chunk
            if len(data) > MAX_MODEL:
                return web.json_response({"ok": False, "error": "too large"}, status=413)
        data = bytes(data)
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

    async def sim_restart(request):
        """What a restart of Jarvis would do to the simulator's helmet, without touching the real
        one: every connection of helmet "sim" closes (as the process going away would) and its
        conversations, which only live in memory, are gone."""
        ctx = request.app[ctx_key]
        closed = 0
        sim_devices = {d for d, v in ctx["devices"].devices.items() if v.get("node") == NODE}
        for sess in [s for s in ctx["sessions"].values()
                     if s.helmet == HELMET or getattr(s, "device", None) in sim_devices]:
            ctx["sessions"].pop(sess.id, None)
            await sess.cancel_turn()
            await sess.ws.close(message=b"restart")
            closed += 1
        histories = ctx.setdefault("histories", {})
        forgot = [k for k in histories if k.startswith(HELMET + "/")]
        for k in forgot:
            del histories[k]
        log.info("simulated restart: %d connection(s) closed, %d conversation(s) forgotten", closed, len(forgot))
        return web.json_response({"ok": True, "closed": closed, "forgot": len(forgot)})

    app.router.add_get("/sim", lambda r: web.HTTPFound("/sim/"))
    app.router.add_get("/sim/", page)
    app.router.add_get("/sim/{name:[A-Za-z0-9_./-]+}", page)
    app.router.add_get("/api/sim-key", sim_key)
    app.router.add_post("/api/sim-model", sim_model)
    app.router.add_post("/api/sim-restart", sim_restart)
