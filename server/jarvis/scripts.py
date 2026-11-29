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
                          ("code": "" removes the script). When the online badge refuses it, the
                          previous file is put back (the badge keeps running the previous script)
                          and the answer is 422 with the badge's error.
    POST /api/script-msg  {"helmet": "main", "node": "left-badge", "data": {...}}  to on("message")
    GET  /api/scripts     the files, what each online badge runs, and recent script events

Jarvis writes scripts too (program(), the badge_program tool): the wearer asks for a behaviour,
the local LLM writes the Lua with the API reference below, the badge checks it by loading it, and
an error goes back to the LLM to fix (twice at most). Only a script the badge took is saved; the
one before it is kept in <dir>/<helmet>/.history/.
"""
import asyncio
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
MAX_FRAME = 60000               # the whole script message as sent: the badge takes frames up to 64 KB (RX_CAP)
MAX_MSG = 4096                  # what the badge's send() allows, used for script_msg too
STATUS_WAIT = 6.0               # the badge answers within its own 5 s load timeout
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
        return path_for(ctx, helmet, node).read_text(encoding="utf-8-sig")    # an editor's BOM is not Lua
    except (OSError, ValueError, UnicodeDecodeError):
        return ""


def check(code):
    """Why the badge could not take `code` at all, or None."""
    if len(code.encode()) > MAX_CODE:
        return f"the script is {len(code.encode())} bytes, the badge takes at most {MAX_CODE}"
    frame = json.dumps({"v": P.VERSION, "type": P.SCRIPT, "name": "x" * 31, "code": code, "sig": "0" * 64},
                       ensure_ascii=False)
    if len(frame.encode()) > MAX_FRAME:
        return f"the script is {len(frame.encode())} bytes once escaped for sending, at most {MAX_FRAME}"
    return None


def sha(code):
    return hashlib.sha256(code.encode()).hexdigest() if code else ""


def _write(ctx, helmet, node, code, history=False):
    p = path_for(ctx, helmet, node)
    old = p.read_text(encoding="utf-8") if p.is_file() else None
    if history and old and old != code:
        h = p.parent / ".history"
        h.mkdir(parents=True, exist_ok=True)
        (h / f"{node}-{time.strftime('%Y%m%d-%H%M%S')}.lua").write_text(old, encoding="utf-8")
        for stale in sorted(h.glob(f"{node}-*.lua"))[:-20]:             # the last 20
            stale.unlink(missing_ok=True)
    if code:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(code, encoding="utf-8")
    else:
        p.unlink(missing_ok=True)
    return old


async def try_on(sess, ctx, code, settle=0.0):
    """Send `code` to this badge and wait for its answer: None when it runs it, else the error.
    settle: then watch that long for a script_error (an error in its first events or timers)."""
    loop = asyncio.get_running_loop()
    sess.script_waiter = loop.create_future()
    since = time.monotonic()
    if not await push(sess, ctx, code):
        return sess.script_error or "this badge does not run scripts"
    try:
        answer = await asyncio.wait_for(sess.script_waiter, STATUS_WAIT)
    except asyncio.TimeoutError:
        return "the badge did not answer"
    if not answer.get("ok"):
        return answer.get("error") or "refused"
    if settle and code:
        await asyncio.sleep(settle)                     # (an error may already be in: since, not None)
        if sess.script_failed and sess.script_failed[0] >= since:
            return sess.script_failed[1]
    return None


def _events(ctx):
    if "script_events" not in ctx:
        ctx["script_events"] = collections.deque(maxlen=100)
    return ctx["script_events"]


async def push(sess, ctx, code):
    """Send `code` to this badge (it answers script_status). False if it cannot take scripts."""
    if getattr(sess, "script_hash", None) is None:
        return False
    why = check(code)
    if why:
        sess.script_error = why
        log.warning("%s/%s: script not sent: %s", sess.helmet, sess.node, why)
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
    note = getattr(sess, "script_note", None)
    if note:            # e.g. it stopped its script after a crash: only an explicit /api/script sends one
        sess.script_error = note
        log.warning("%s/%s: no script: %s (POST /api/script to send it again)", sess.helmet, sess.node, note)
        _events(ctx).appendleft({"name": "script_note", "data": note, "t": time.strftime("%H:%M:%S"),
                                 "helmet": sess.helmet, "node": sess.node})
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
        sess.script_note = None
        w = getattr(sess, "script_waiter", None)
        if w is not None and not w.done():
            w.set_result(ev["data"])
    else:
        ev = {"name": str(m.get("name") or "?")[:47], "data": m.get("data")}
        if ev["name"] == "script_error":
            sess.script_error = str(ev["data"])[:500]
            sess.script_failed = (time.monotonic(), sess.script_error)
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
        why = check(code)
        if why:
            return web.json_response({"ok": False, "error": why}, status=400)
        p = path_for(ctx, helmet, node)
        old = p.read_text(encoding="utf-8") if p.is_file() else None
        if code:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(code, encoding="utf-8")
        else:
            p.unlink(missing_ok=True)
        # Send it to the badge if it is online and wait for its answer: when it refuses the script
        # (a syntax error, an error at its top level) the badge keeps running the old one, and so
        # does the file, so the next connection does not send the broken one again.
        loop = asyncio.get_running_loop()
        waits = {}
        for s in _sessions(ctx, helmet, node):
            s.script_waiter = loop.create_future()
            if await push(s, ctx, code):
                waits[s.id] = s.script_waiter
        answers = {}
        for sid, fut in waits.items():
            try:
                answers[sid] = await asyncio.wait_for(fut, STATUS_WAIT)
            except asyncio.TimeoutError:
                answers[sid] = {"ok": False, "error": "the badge did not answer"}
        refused = [a["error"] for a in answers.values() if not a.get("ok")]
        if refused:
            if old is None:
                p.unlink(missing_ok=True)
            else:
                p.write_text(old, encoding="utf-8")
            return web.json_response({"ok": False, "error": refused[0], "kept": "the previous script",
                                      "sent": list(answers)}, status=422)
        return web.json_response({"ok": True, "hash": sha(code), "sent": list(answers)})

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


# ---------------------------------------------------------------- written by Jarvis's LLM
GEN_MARK = "You write Lua programs for an ear badge"        # (tests/fake_services.py knows this line)
MOODS = "neutral, happy, sad, angry, surprised, sleepy, thinking, love"
GEN_SYSTEM = GEN_MARK + """ on a helmet: an ESP32 with a round screen that shows a face, and side
lighting (reactor art on both ears). Reply with one ```lua code block holding the whole program,
and nothing else. Its first line is a comment saying in a few words what it does, in the language
of the request.

The program runs in a sandbox (Lua 5.4). These are the only things it can use:
  print(...)                   to the badge's log
  now()                        milliseconds since the badge started
  after(ms, fn) -> id          call fn once, ms from now
  every(ms, fn) -> id          call fn every ms (at least 20; use 40 or more for animation)
  cancel(id)                   stop a timer
  on(event, fn)                one handler per event (fn = nil removes it). Events and arguments:
      "start"   ()                       once, when the program has loaded
      "phase"   (p)                      Jarvis: "listening", "thinking", "speaking" or "idle"
      "link"    (state, detail)          "finding", "pairing", "connecting", "online", "offline"
      "text"    (kind, text)             kind "transcript" (what the wearer said) or "reply" (Jarvis)
      "visor"   (v)                      v.online, v.open, v.moving (booleans)
      "message" (data)                   data sent to the program by Jarvis
  face(mood)                   hold a face: """ + MOODS + """; face(nil) gives it back
  light(style, glow)           hold the side lighting on both ears: style "core", "ring" or "arcs",
                               glow 0 (dark) .. 255 (bright); light(nil) gives it back to the visor
  send(name, data)             tell Jarvis something (shows in its log)
  string, table, math, utf8, coroutine and the safe base functions. There is no io, os,
  require, load, dofile or debug, and no sound, motors or network.

Who is who: "Jarvis" is the assistant; Jarvis speaking is phase "speaking", Jarvis thinking is
phase "thinking". "The wearer" is the person wearing the helmet; the wearer talking is phase
"listening" (and their words then arrive as text "transcript"). In a request written by the wearer,
"you" means Jarvis and "I" / "me" means the wearer.

How the badge behaves: the face shows while Jarvis is idle and the side lighting is dark (the
visor open); otherwise the screen shows the side lighting, which the visor drives (bright when it
is closed) unless a program holds light(). After start, the program gets the current link, phase
and visor events. Limits: 200000 instructions per call (no busy loops: use timers), 256 KB of
memory, 16 timers. An error stops only that call.

Rules: keep it short (under 60 lines). To restart a timer, cancel(t) first, then t = after(...). When an effect ends, give things back (light(nil),
face(nil)) unless the request wants it to stay. Keep what the current program does unless the
request changes it.

Example, "pulse the side lights while you think":
```lua
-- side lights breathe while Jarvis thinks
local t
on("phase", function(p)
  if p == "thinking" then
    local t0 = now()
    t = t or every(40, function()
      local x = ((now() - t0) % 1600) / 1600
      light("arcs", math.floor(40 + 215 * (0.5 - 0.5 * math.cos(2 * math.pi * x))))
    end)
  else
    if t then cancel(t); t = nil end
    light(nil)
  end
end)
```
"""
_LUA = re.compile(r"```(?:lua)?\s*\n(.*?)```", re.S)
# A request that is only "reset" (the LLM normally passes reset=true instead).
RESET = re.compile(r"\s*(reset|back to normal|normal|default|恢复(默认|正常|原样)?|还原|默认)[\s.!。！]*", re.I)
GEN_TRIES = 3


def _code_of(text):
    m = _LUA.search(text or "")
    code = (m.group(1) if m else (text or "")).strip()
    return code + "\n" if code else ""


def _what(code):
    first = (code.lstrip().splitlines() or [""])[0]
    return first[2:].strip(" -") if first.startswith("--") else ""


def _target(hv):
    """The node that runs scripts: the speaking one if it does, else the newest that does."""
    return next((s for s in hv.nodes() if getattr(s, "script_hash", None) is not None), None)


async def program(hv, request, reset=False):
    """badge_program: have the LLM write the badge's script for `request` and put it on the badge.
    Returns the tool result for the LLM."""
    ctx = hv.ctx
    sess = _target(hv)
    if sess is None:
        return {"ok": False, "error": "no badge that runs programs is online"}
    helmet, node = sess.helmet, sess.node
    current = wanted(ctx, helmet, node)
    if reset or RESET.fullmatch(request or ""):
        err = await try_on(sess, ctx, "")
        if err:
            return {"ok": False, "error": err}
        _write(ctx, helmet, node, "", history=True)
        return {"ok": True, "done": "the badge is back to its normal behaviour"}
    llm = ctx["llm"]
    messages = [{"role": "system", "content": GEN_SYSTEM + "\nThe badge runs this program now:\n```lua\n"
                 + (current.strip() or "-- (none)") + "\n```"},
                {"role": "user", "content": str(request)[:1000]}]
    t0 = time.monotonic()
    last_err = None
    for attempt in range(GEN_TRIES):
        try:
            text, _ = await llm.stream(messages, None, lambda s: None,
                                       overrides={"temperature": 0.2, "max_tokens": 3000})
        except Exception as e:                                        # noqa: BLE001
            return {"ok": False, "error": f"could not write it: {e}"}
        code = _code_of(text)
        last_err = check(code) if code else "the answer had no program in it"
        if not last_err:
            last_err = await try_on(sess, ctx, code, settle=1.2)
        log.info("%s/%s: program attempt %d for %r: %s", helmet, node, attempt + 1, request[:80], last_err or "running")
        _events(ctx).appendleft({"name": "program", "data": {"request": request[:200], "attempt": attempt + 1,
                                 "error": last_err, "bytes": len(code)},
                                 "t": time.strftime("%H:%M:%S"), "helmet": helmet, "node": node})
        if not last_err:
            _write(ctx, helmet, node, code, history=True)
            return {"ok": True, "done": _what(code) or "the badge runs the new program",
                    "seconds": round(time.monotonic() - t0, 1)}
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {last_err}\n"
                                                 "Fix it and answer with the whole program again."}]
    # Nothing worked: the badge goes back to what it ran before (it may run the last attempt).
    if wanted(ctx, helmet, node) == current:
        await try_on(sess, ctx, current)
    return {"ok": False, "error": f"the program did not work: {last_err}"}
