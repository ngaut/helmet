"""Lua scripts for the badges: new behaviour without new firmware.

Each badge runs at most one script (firmware/common/badge_script, PROTOCOL.md "script"). The
script for a badge is a file on this machine:

    <server.scripts_dir>/<helmet>/<node>.lua        e.g. badge_scripts/main/left-badge.lua

The file is the truth. When a badge connects, its hello names the SHA-256 of the script it keeps
("" for none); if that differs from the file (or there is no file but the badge keeps one), the
file is sent, signed with the badge's key over this connection's nonces (auth.script_sig), and the
badge answers script_status. A badge whose hello has no "script" field runs no scripts and is
left alone.

The admin API (local-only, like the rest of /api):
    POST /api/script      {"helmet": "main", "node": "left-badge", "code": "..."}  save + push now
                          ("code": "" removes the script)
    POST /api/script-msg  {"helmet": "main", "node": "left-badge", "data": {...}}  to on("message")
    GET  /api/scripts     the files, what each online badge runs, and recent script events
"""
import collections
import hashlib
import json
import logging
import re
import time
from pathlib import Path

from aiohttp import web

from . import auth
from . import protocol as P

log = logging.getLogger("jarvis.scripts")
MAX_CODE = 32 * 1024            # BADGE_SCRIPT_MAX_CODE in badge_script.h
MAX_MSG = 4096                  # what the badge's send() allows, used for script_msg too
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,31}$")


def _dir(ctx):
    return Path(ctx["cfg"]["server"].get("scripts_dir") or "badge_scripts")


def path_for(ctx, helmet, node):
    if not (_NAME.match(str(helmet)) and _NAME.match(str(node))):
        raise ValueError("helmet and node are letters, digits, - and _ (at most 31)")
    return _dir(ctx) / helmet / f"{node}.lua"


def wanted(ctx, helmet, node):
    """The code this badge should run ("" for none)."""
    try:
        return path_for(ctx, helmet, node).read_text(encoding="utf-8")
    except (OSError, ValueError, UnicodeDecodeError):
        return ""


def sha(code):
    return hashlib.sha256(code.encode()).hexdigest() if code else ""


def _events(ctx):
    if "script_events" not in ctx:
        ctx["script_events"] = collections.deque(maxlen=100)
    return ctx["script_events"]


async def push(sess, ctx, code):
    """Send `code` to this badge (it answers script_status). False if it cannot take scripts."""
    if getattr(sess, "script_hash", None) is None:
        return False
    key = ctx["devices"].key_for(sess.device)
    cnonce, snonce = sess.nonces
    name = sess.node[:31]
    await sess.send(P.SCRIPT, name=name, code=code, sig=auth.script_sig(key, snonce, cnonce, name, code))
    log.info("%s/%s: sent script (%d bytes, %s)", sess.helmet, sess.node, len(code), sha(code)[:12] or "remove")
    return True


async def sync(sess, ctx):
    """On connect: make the badge run what the file says."""
    have = getattr(sess, "script_hash", None)
    if have is None:
        return
    code = wanted(ctx, sess.helmet, sess.node)
    if sha(code) != have:
        await push(sess, ctx, code)


def handle(sess, ctx, m):
    t = m.get("type")
    if t == P.SCRIPT_STATUS:
        h = m.get("hash")
        sess.script_hash = h if isinstance(h, str) else ""
        sess.script_error = None if m.get("ok") else str(m.get("error") or "failed")
        if sess.script_error:
            log.warning("%s/%s: script refused: %s", sess.helmet, sess.node, sess.script_error)
        else:
            log.info("%s/%s: script running (%s)", sess.helmet, sess.node, sess.script_hash[:12] or "none")
        ev = {"name": "script_status", "data": {"ok": bool(m.get("ok")), "error": sess.script_error}}
    else:
        ev = {"name": str(m.get("name") or "?")[:47], "data": m.get("data")}
        if ev["name"] == "script_error":
            sess.script_error = str(ev["data"])[:500]
            log.warning("%s/%s: script error: %s", sess.helmet, sess.node, sess.script_error)
        else:
            log.info("%s/%s: script event %s %s", sess.helmet, sess.node, ev["name"],
                     json.dumps(ev["data"], ensure_ascii=False)[:200])
    ev.update(t=time.strftime("%H:%M:%S"), helmet=sess.helmet, node=sess.node)
    _events(ctx).appendleft(ev)


def _sessions(ctx, helmet, node):
    return [s for s in ctx["sessions"].values() if s.helmet == helmet and s.node == node]


def setup(app, ctx_key):
    async def body_of(request):
        try:
            b = await request.json()
            if not isinstance(b, dict):
                raise ValueError
            helmet, node = str(b.get("helmet") or auth.MAIN), str(b.get("node") or "")
            path_for(request.app[ctx_key], helmet, node)
            return b, helmet, node
        except (ValueError, TypeError) as e:
            raise web.HTTPBadRequest(text=json.dumps({"ok": False, "error": str(e) or "bad request"}),
                                     content_type="application/json")

    async def api_script(request):
        ctx = request.app[ctx_key]
        b, helmet, node = await body_of(request)
        code = b.get("code")
        if not isinstance(code, str) or len(code.encode()) > MAX_CODE:
            return web.json_response({"ok": False, "error": f"code is text, at most {MAX_CODE} bytes"}, status=400)
        p = path_for(ctx, helmet, node)
        if code:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(code, encoding="utf-8")
        else:
            p.unlink(missing_ok=True)
        sent = [s.id for s in _sessions(ctx, helmet, node) if await push(s, ctx, code)]
        return web.json_response({"ok": True, "hash": sha(code), "sent": sent})

    async def api_script_msg(request):
        ctx = request.app[ctx_key]
        b, helmet, node = await body_of(request)
        data = b.get("data")
        if len(json.dumps(data)) > MAX_MSG:
            return web.json_response({"ok": False, "error": f"data is at most {MAX_MSG} bytes of JSON"}, status=400)
        sent = []
        for s in _sessions(ctx, helmet, node):
            if getattr(s, "script_hash", None):
                await s.send(P.SCRIPT_MSG, data=data)
                sent.append(s.id)
        if not sent:
            return web.json_response({"ok": False, "error": "that badge is not online with a script"}, status=409)
        return web.json_response({"ok": True, "sent": sent})

    async def api_scripts(request):
        ctx = request.app[ctx_key]
        root = _dir(ctx)
        files = []
        for p in sorted(root.glob("*/*.lua")) if root.is_dir() else []:
            if p.parent.name == "examples":
                continue
            code = p.read_text(encoding="utf-8", errors="replace")
            files.append({"helmet": p.parent.name, "node": p.stem, "bytes": len(code.encode()), "hash": sha(code)})
        online = [{"session": s.id, "helmet": s.helmet, "node": s.node,
                   "runs": getattr(s, "script_hash", None), "error": getattr(s, "script_error", None),
                   "current": getattr(s, "script_hash", None) == sha(wanted(ctx, s.helmet, s.node))}
                  for s in ctx["sessions"].values() if getattr(s, "script_hash", None) is not None]
        return web.json_response({"dir": str(root), "files": files, "online": online, "events": list(_events(ctx))})

    app.router.add_post("/api/script", api_script)
    app.router.add_post("/api/script-msg", api_script_msg)
    app.router.add_get("/api/scripts", api_scripts)
