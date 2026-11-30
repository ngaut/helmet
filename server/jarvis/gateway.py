"""WebSocket /helmet (helmets connect here) + the admin page at /."""
import asyncio
import collections
import ipaddress
import json
import logging
import time
from pathlib import Path

from aiohttp import WSMsgType, web

from . import apps, auth, pairing, scripts, sim, standing
from . import protocol as P
from . import tools
from .session import Session
from .helmet import Helmet
from .turn import _snap, aims_turret, camera_for, prewarm, run_turn, wants_eyes

log = logging.getLogger("jarvis.gateway")
HELMET_ID = __import__("re").compile(r"^[a-z0-9-]{1,32}$")
REPLACED = "replaced: this node connected again from somewhere else"
ADMIN_HTML = (Path(__file__).parent / "admin.html").read_text(encoding="utf-8")
CTX = web.AppKey("ctx", dict)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def is_local(remote):
    try:
        return ipaddress.ip_address((remote or "").split("%")[0]).is_loopback
    except ValueError:
        return False


@web.middleware
async def admin_guard(request, handler):
    """The admin page and /api show conversation logs and can speak for the helmet (which moves
    the visor), so by default they only answer local requests."""
    if request.path == "/helmet":
        return await handler(request)
    if not request.app[CTX]["cfg"]["server"].get("admin_from_lan"):
        if not is_local(request.remote):
            return web.Response(status=403, text="admin page is local-only (server.admin_from_lan in config.toml)")
        if request.host.rsplit(":", 1)[0] not in LOCAL_HOSTS:          # DNS-rebinding guard
            return web.Response(status=403, text="unexpected Host header")
    # Both types force a CORS preflight, which a page from another origin does not get past.
    if request.method == "POST" and request.content_type not in ("application/json", "application/octet-stream"):
        return web.Response(status=415, text="expected application/json")
    return await handler(request)


def make_app(ctx):
    app = web.Application(middlewares=[admin_guard])
    app[CTX] = ctx
    ctx["sessions"] = {}
    if "devices" not in ctx:
        s = ctx["cfg"]["server"]
        ctx["devices"] = auth.DeviceStore(s["devices_file"], s["device_key"])
    ctx["turns"] = collections.deque(maxlen=50)
    ctx["turn_seq"] = 0
    log_dir = Path(ctx["cfg"]["server"]["log_dir"])
    log_dir.mkdir(parents=True, exist_ok=True)
    turn_log = open(log_dir / "turns.jsonl", "a", encoding="utf-8")

    def log_turn(sess, m):
        ctx["turn_seq"] += 1
        m["turn_id"] = ctx["turn_seq"]
        m["session"] = sess.id
        m["time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        ctx["turns"].appendleft(m)
        turn_log.write(json.dumps(m, ensure_ascii=False) + "\n")
        turn_log.flush()
        log.info("turn %d: %s -> %s | %s", m["turn_id"], m.get("transcript", ""), m.get("reply", ""),
                 " ".join(f"{k}={v}" for k, v in m.items() if k.endswith("_ms")))

    ctx["log_turn"] = log_turn
    app.router.add_get("/helmet", ws_helmet)
    app.router.add_get("/", lambda r: web.Response(text=ADMIN_HTML, content_type="text/html"))
    app.router.add_get("/api/status", api_status)
    app.router.add_post("/api/say", api_say)
    app.router.add_post("/api/pair", api_pair)
    app.router.add_post("/api/device", api_device)
    sim.setup(app, CTX)
    scripts.setup(app, CTX)
    standing.setup(app, CTX)
    return app


async def api_status(request):
    ctx = request.app[CTX]
    c = ctx["cfg"]
    return web.json_response({
        "sessions": [s.summary() for s in ctx["sessions"].values()],
        "pairs": pairing.pending(ctx),
        "devices": ctx["devices"].listing(),
        "turns": list(ctx["turns"]),
        "backends": {"llm": f'{c["llm"]["url"]} · {c["llm"]["model"]}',
                     "asr": f'{c["asr"]["backend"]} · {c["asr"]["model"]}',
                     "tts": f'{c["tts"]["backend"]} · {c["tts"]["model"]} · {c["tts"]["voice"]}'},
    }, dumps=lambda o: json.dumps(o, ensure_ascii=False))


async def api_say(request):
    """The admin page's input box: say something on behalf of a helmet (full pipeline, audio goes to the helmet)."""
    ctx = request.app[CTX]
    try:
        body = await request.json()
        sid = int(body.get("session") or 0)
        text = str(body.get("text") or "")
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"ok": False, "error": "bad request"}, status=400)
    sess = ctx["sessions"].get(sid) or next(iter(ctx["sessions"].values()), None)
    if not sess:
        return web.json_response({"ok": False, "error": "no helmet online"}, status=409)
    await start_turn(sess, ctx, text=text)
    return web.json_response({"ok": True, "session": sess.id})


async def api_pair(request):
    """Approve or decline a pairing request: {"code": "482913", "approve": true}."""
    ctx = request.app[CTX]
    try:
        body = await request.json()
        code, approve = str(body.get("code") or ""), bool(body.get("approve"))
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"ok": False, "error": "bad request"}, status=400)
    if not pairing.decide(ctx, code, approve):
        return web.json_response({"ok": False, "error": "no such pairing request"}, status=404)
    return web.json_response({"ok": True})


async def api_device(request):
    """Revoke a paired badge: {"device": "<id>", "revoke": true}. Its key stops working at once and
    a connection it has open is closed."""
    ctx = request.app[CTX]
    try:
        body = await request.json()
        device, revoke = str(body.get("device") or ""), bool(body.get("revoke"))
    except (ValueError, TypeError, AttributeError):
        return web.json_response({"ok": False, "error": "bad request"}, status=400)
    if not revoke or not ctx["devices"].revoke(device):
        return web.json_response({"ok": False, "error": "no such device"}, status=404)
    log.info("revoked device %s", device)
    for sess in list(ctx["sessions"].values()):
        if getattr(sess, "device", None) == device:
            await sess.ws.close(message=b"revoked")
    return web.json_response({"ok": True})


def _asking(sess, ctx):
    """The badge_ask waiting for an answer from this wearer (the question is on the helmet's badge,
    the voice may come through another node of the helmet), or None."""
    for s in ctx["sessions"].values():
        if s.helmet == sess.helmet and getattr(s, "asking", None):
            return s.asking
    return None


async def start_turn(sess, ctx, text=None, pcm=None, eyes=None, origin="wearer", allowed=None):
    await sess.cancel_turn()
    sess.turn_task = asyncio.create_task(run_turn(sess, ctx, text=text, pcm=pcm, eyes=eyes, origin=origin,
                                                  allowed=allowed))


PEEK_BYTES = int(P.AUDIO_RATE * 2 * 0.6)       # transcribe what has been said so far every 0.6 s


def peek(sess, ctx):
    """While the wearer is still talking, transcribe the audio so far (Qwen3-ASR takes well under
    0.1 s) and, if it already asks for eyes, start the camera. Opening it takes about a second,
    which then overlaps the rest of the sentence instead of following it."""
    cam = camera_for(sess, ctx)
    if not cam or sess.eyes or (sess.peek_task and not sess.peek_task.done()):
        return
    if len(sess.rec) - sess.peek_at < PEEK_BYTES:
        return
    sess.peek_at = len(sess.rec)
    sess.peek_task = asyncio.create_task(_peek(sess, ctx, cam, bytes(sess.rec)))


async def _peek(sess, ctx, cam, pcm):
    try:
        partial = await ctx["asr"].transcribe(pcm)
    except Exception as e:
        log.debug("partial transcript failed: %s", e)
        return
    if sess.listening and not sess.eyes and wants_eyes(partial) and not aims_turret(Helmet(ctx, sess), partial):
        log.info("eyes early #%d: %r", sess.id, partial)
        sess.eyes = asyncio.create_task(_snap(cam))
        sess.eyes.add_done_callback(lambda t: _eyes_ready(sess, ctx, t))


def _eyes_ready(sess, ctx, task):
    """The early frame is in while the wearer is still talking: prefill it too."""
    if task.cancelled() or task.exception() or not sess.listening or task is not sess.eyes:
        return
    frame = task.result()
    if "jpg" in frame:
        prewarm(sess, ctx, frame=frame)


def drop_eyes(sess):
    if sess.eyes and not sess.eyes.done():
        sess.eyes.cancel()
    sess.eyes, sess.peek_at = None, 0


async def ws_helmet(request):
    ctx = request.app[CTX]
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4 * 1024 * 1024)
    await ws.prepare(request)
    try:
        first = await ws.receive(timeout=10)
    except asyncio.TimeoutError:
        await ws.close(message=b"no hello")
        return ws
    try:
        hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
    except json.JSONDecodeError:
        hello = {}
    if isinstance(hello, dict) and hello.get("type") == P.PAIR:
        return await pairing.pair(ws, ctx, hello, request.remote)
    if not isinstance(hello, dict) or hello.get("type") != P.HELLO:
        await ws.close(message=b"expected hello")
        return ws
    shaken = await auth.handshake(ws, hello, ctx["devices"])
    if shaken is None:
        log.warning("refused %s from %s", hello.get("node"), request.remote)
        return ws
    device, cnonce, snonce = shaken

    sess = Session(ws, hello)
    sess.device = device
    sess.nonces = (cnonce, snonce)
    sess.script_hash = hello.get("script") if isinstance(hello.get("script"), str) else None   # None: no scripts
    sess.script_note = str(hello["script_note"])[:200] if hello.get("script_note") else None
    if isinstance(hello.get("files"), dict):        # the files it keeps: {name: hash}
        sess.files = {k: v for k, v in hello["files"].items() if isinstance(k, str) and isinstance(v, str)}
    if isinstance(hello.get("apps"), dict):         # the apps it keeps: {name: manifest hash}
        sess.apps = {k: v for k, v in hello["apps"].items() if isinstance(k, str) and isinstance(v, str)}
    sess.helmet = ctx["devices"].helmet_for(device)
    if device == auth.SHARED and isinstance(hello.get("helmet"), str) and HELMET_ID.match(hello["helmet"]):
        sess.helmet = hello["helmet"]          # clients on the shared key may name their helmet
    for old in [s for s in ctx["sessions"].values() if s.helmet == sess.helmet and s.node == sess.node]:
        log.info("helmet #%d %s/%s replaced by a newer connection", old.id, old.helmet, old.node)
        await old.send(P.ERROR, message=REPLACED)
        await old.cancel_turn()
        await old.ws.close(message=b"replaced")
        ctx["sessions"].pop(old.id, None)
    sess.history = list(ctx.setdefault("histories", {}).get(sess.history_key, []))
    first_voice = standing._voice_node(ctx, sess.helmet) is None
    ctx["sessions"][sess.id] = sess
    if first_voice and standing._voice_node(ctx, sess.helmet) is sess:
        standing.event(ctx, sess.helmet, "online")         # the helmet (its talking node) came online
    log.info("helmet online #%d %s fw=%s caps=%s from %s", sess.id, sess.node, sess.fw, sorted(sess.caps),
             request.remote)
    await sess.send(P.WELCOME, session=sess.id,
                    tools=[t["function"]["name"] for t in tools.schemas(Helmet(ctx, sess).caps)])
    prewarm(sess, ctx, delay=1.5)
    sess.sync_task = asyncio.create_task(scripts.sync(sess, ctx))   # (it waits for answers: not in this loop)
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                data = msg.data
                if data and data[0] == P.AUDIO_UP and sess.listening and len(sess.rec) < Session.MAX_RECORD:
                    sess.rec += data[1:]
                    peek(sess, ctx)
            elif msg.type == WSMsgType.TEXT:
                try:
                    m = json.loads(msg.data)
                except json.JSONDecodeError:
                    continue
                if isinstance(m, dict):
                    await handle(sess, ctx, m)
            elif msg.type == WSMsgType.ERROR:
                break
    finally:
        sess.sync_task.cancel()
        await sess.cancel_turn()
        drop_eyes(sess)
        ctx["sessions"].pop(sess.id, None)
        log.info("helmet offline #%d", sess.id)
    return ws


async def handle(sess, ctx, m):
    t = m.get("type")
    if t in (P.SCRIPT_STATUS, P.SCRIPT_EVENT, P.SCRIPT_CALL, P.FILE_STATUS):
        scripts.handle(sess, ctx, m)
    elif t in (P.APP_NEED, P.APP_ACK, P.APP_STATUS):
        apps.handle(sess, ctx, m)
        return
    if t == P.ACK:
        sess.on_ack(m)
    elif t == P.STATE:
        was = sess.state.get("visor")
        sess.state.update({k: v for k, v in m.items() if k not in ("v", "type", "caps")})
        if m.get("visor") in ("open", "closed") and m["visor"] != was and was is not None:
            standing.event(ctx, sess.helmet, "visor_" + m["visor"])
        if "caps" in m:
            sess.set_caps(m["caps"])
    elif t == P.TURN:
        action = m.get("action")
        if action == "start" and _asking(sess, ctx):   # an answer to badge_ask: the turn waits for it
            sess.rec = bytearray()
            sess.listening = True
            await sess.set_phase("listening")
        elif action == "start":                   # the wearer starts talking: interrupts any reply
            await sess.cancel_turn()
            drop_eyes(sess)
            sess.rec = bytearray()
            sess.listening = True
            await sess.set_phase("listening")
            prewarm(sess, ctx, for_turn=True)     # the status note may have changed since the last turn
        elif action == "end":
            sess.listening = False
            pcm, sess.rec = bytes(sess.rec), bytearray()
            eyes, sess.eyes, sess.peek_at = sess.eyes, None, 0
            if len(pcm) < P.AUDIO_RATE * 2 * 0.25:   # under 0.25 s: treat as an accidental press
                if eyes:
                    eyes.cancel()
                await sess.set_phase("idle")
                return
            if _asking(sess, ctx):
                if eyes:
                    eyes.cancel()
                await sess.set_phase("thinking")
                text = (await ctx["asr"].transcribe(pcm) or "").strip()
                await sess.send(P.TRANSCRIPT, text=text)
                if _asking(sess, ctx):
                    _asking(sess, ctx).said(text)
                return
            await start_turn(sess, ctx, pcm=pcm, eyes=eyes)
        elif action == "cancel":
            sess.listening = False
            drop_eyes(sess)
            sess.rec = bytearray()
            await sess.cancel_turn()
            await sess.set_phase("idle")
    elif t == P.TEXT and _asking(sess, ctx):         # typed in the simulator: an answer, like speech
        text = str(m.get("text") or "").strip()
        await sess.send(P.TRANSCRIPT, text=text)
        _asking(sess, ctx).said(text)
    elif t == P.TEXT:
        await start_turn(sess, ctx, text=str(m.get("text") or ""))
    elif t == P.GESTURE:
        log.info("gesture #%d %s", sess.id, m.get("name"))
        if m.get("name") in ("nod", "shake"):
            standing.event(ctx, sess.helmet, m["name"])
