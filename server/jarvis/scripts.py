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

Programs are written by people (the admin API, the apps in badge_apps/) or are ours (the home
library, face styles): they are trusted, and what they ask of Jarvis stays small (say, ask,
clock, remember / recall, status). A script replaced by the API is kept in <dir>/<helmet>/.history/.
"""
import asyncio
import contextlib
import collections
import hashlib
import json
import logging
import re
import time
from pathlib import Path

from aiohttp import web

from . import apps
from . import auth
from . import protocol as P

log = logging.getLogger("jarvis.scripts")
MAX_CODE = 32 * 1024            # BADGE_SCRIPT_MAX_CODE in badge_script.h
MAX_FRAME = 60000               # the whole script message as sent: the badge takes frames up to 64 KB (RX_CAP)
MAX_MSG = 16384                 # what the badge's send() allows (MAX_JSON), used for script_msg too
STATUS_WAIT = 6.0               # the badge answers within its own 5 s load timeout
_NAME = re.compile(r"^[A-Za-z0-9_-]{1,31}$")


def _dir(ctx):
    return Path(ctx["cfg"]["server"].get("scripts_dir") or "badge_scripts")


def path_for(ctx, helmet, node):
    if not (_NAME.match(str(helmet)) and _NAME.match(str(node))) or helmet in ("lib", "examples"):
        raise ValueError("helmet and node are letters, digits, - and _ (at most 31)")
    return _dir(ctx) / helmet / f"{node}.lua"


# ---------------------------------------------------------------- files kept on the badge
# The Lua libraries (badge_scripts/lib/<name>.lua, in git): the badge keeps them in flash and a
# program loads one with use("<name>"). hello names what it keeps ({name: SHA-256}); sync_files
# sends what differs and removes what is gone, each signed like a script (auth.file_sig).
_FILE = apps.NAME                # a file is named like an app (badge_script_name_ok)
MAX_FILES = 16
HOME = 'use "home"; '           # put before a program's first line (same line: its line numbers stay)


def compact(src: bytes) -> bytes:
    """A library as the badge keeps it: comment lines blanked and indentation dropped, line for line
    (so an error's line number still points at the source), outside long strings. Saves a tenth or
    more of the badge's 32 KB a file."""
    out, in_long = [], False
    for line in src.decode("utf-8").split("\n"):
        if in_long:
            out.append(line)
            in_long = "]]" not in line
            continue
        s = line.lstrip(" \t")
        if s.startswith("--") and not s.startswith("--["):
            out.append("")
            continue
        out.append(s)
        i = s.find("[[")
        if i >= 0 and "]]" not in s[i:]:
            in_long = True
    return "\n".join(out).encode("utf-8")


def libs(ctx):
    """{name: bytes} of the libraries to keep on the badges: badge_scripts/lib, and "face", the
    face style in use (faces.py) if any."""
    from . import faces
    d = _dir(ctx) / "lib"
    out = {}
    for p in sorted(d.glob("*.lua")) if d.is_dir() else []:
        if _FILE.match(p.stem) and p.stem != "face" and len(out) < MAX_FILES - 1:
            data = compact(p.read_bytes())
            if len(data) <= MAX_CODE:
                out[p.stem] = data
            else:
                log.warning("library %s is %d bytes, over the badge's %d: not sent", p.stem, len(data), MAX_CODE)
    style = faces.code(ctx)
    if style:
        out["face"] = style
    return out


async def sync_files(sess, ctx):
    """Make the badge keep exactly libs(ctx). None when it does, else what went wrong."""
    if sess.files is None:
        return "this badge keeps no files"
    async with sess.files_lock:
        want = libs(ctx)
        todo = [(n, d) for n, d in want.items() if sess.files.get(n) != hashlib.sha256(d).hexdigest()]
        todo += [(n, b"") for n in list(sess.files) if n not in want]
        if not todo:
            return None
        key = ctx["devices"].key_for(sess.device)
        cnonce, snonce = sess.nonces
        loop = asyncio.get_running_loop()
        for name, data in todo:
            fut = sess.file_waiters[name] = loop.create_future()
            try:
                text = data.decode("utf-8")
                body = {"data": text}
            except UnicodeDecodeError:
                import base64
                body = {"b64": base64.b64encode(data).decode()}
            await sess.send(P.FILE, name=name, sig=auth.file_sig(key, snonce, cnonce, name, data), **body)
            try:
                answer = await asyncio.wait_for(fut, STATUS_WAIT)
            except asyncio.TimeoutError:
                return f"the badge did not answer for the file {name}"
            finally:
                sess.file_waiters.pop(name, None)
            if not answer.get("ok"):
                log.warning("%s/%s: file %s refused: %s", sess.helmet, sess.node, name, answer.get("error"))
                return f"the badge refused the file {name}: {answer.get('error')}"
        log.info("%s/%s: files kept: %s", sess.helmet, sess.node, ", ".join(sorted(sess.files)) or "none")
        return None


def compose(ctx, sess, code):
    """What the badge runs for the program `code`: on the home library, when the badge keeps the
    libraries and home is on; else the program as it is."""
    if sess.files is not None and "home" in libs(ctx):
        return HOME + code
    return code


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


def _known(sess, runs, code):
    """The badge runs (or is about to run) `runs`, which is the program `code` (whose memory: _memory_path)."""
    sess.programs[sha(runs)] = code
    while len(sess.programs) > 8:
        sess.programs.pop(next(iter(sess.programs)))


async def push(sess, ctx, code):
    """Send the program `code` to this badge, on home (compose; the libraries first), and it answers
    script_status. False if it cannot take scripts."""
    if getattr(sess, "script_hash", None) is None:
        return False
    raw, code = code, compose(ctx, sess, code)
    if code.startswith(HOME):
        why = await sync_files(sess, ctx)
        if why:
            sess.script_error = why
            return False
    for name in apps.uses(code):                         # an app it runs: on the badge first
        why = await apps.install(sess, ctx, name)
        if why:
            sess.script_error = why
            log.warning("%s/%s: script not sent: %s", sess.helmet, sess.node, why)
            return False
    sess.script_home = code.startswith(HOME)
    why = check(code)
    if why:
        sess.script_error = why
        log.warning("%s/%s: script not sent: %s", sess.helmet, sess.node, why)
        return False
    # The old program's status line goes with it (the program the badge then runs, new or kept,
    # sends its own when it starts: script.c replays "online").
    sess.script_status = None
    _known(sess, code, raw)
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
    if have and sha(compose(ctx, sess, code)) == have:   # what it runs now, before any wait: its calls
        _known(sess, compose(ctx, sess, code), code)     # during the sync need its permissions
    before = dict(sess.files) if sess.files is not None else None
    updated = await apps.sync(sess, ctx)                 # apps whose folders changed, or are gone
    if sess.files is not None:
        why = await sync_files(sess, ctx)
        if why:
            log.warning("%s/%s: %s", sess.helmet, sess.node, why)
    note = getattr(sess, "script_note", None)
    if note:            # e.g. it stopped its script after a crash: only an explicit /api/script sends one
        sess.script_error = note
        log.warning("%s/%s: no script: %s (POST /api/script to send it again)", sess.helmet, sess.node, note)
        _events(ctx).appendleft({"name": "script_note", "data": note, "t": time.strftime("%H:%M:%S"),
                                 "helmet": sess.helmet, "node": sess.node})
        return
    code = wanted(ctx, sess.helmet, sess.node)
    runs = compose(ctx, sess, code)
    if sha(runs) != have or (runs.startswith(HOME) and sess.files != before) or set(apps.uses(code)) & updated:
        # (new libraries, or a new version of its app: load it again)
        await push(sess, ctx, code)
    else:
        sess.script_home = runs.startswith(HOME)            # it runs it already
        _known(sess, runs, code)


def handle(sess, ctx, m):
    t = m.get("type")
    if t == P.FILE_STATUS:
        name = str(m.get("name") or "")
        if m.get("ok") and sess.files is not None and _FILE.match(name):
            if m.get("hash"):
                sess.files[name] = str(m["hash"])
            else:
                sess.files.pop(name, None)
        w = sess.file_waiters.get(name)
        if w is not None and not w.done():
            w.set_result({"ok": bool(m.get("ok")), "error": m.get("error")})
        return
    if t == P.SCRIPT_CALL:
        task = asyncio.create_task(answer_call(sess, ctx, m))
        ctx.setdefault("script_tasks", set()).add(task)
        task.add_done_callback(ctx["script_tasks"].discard)
        return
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
        if m.get("ok") and m.get("hash"):
            reshow(sess)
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
            d = ev["data"] if isinstance(ev["data"], dict) else {}
            if ev["name"] in ("face_error", "face_ok"):                   # home: the face style's trial
                from . import faces
                faces.failed(sess, ev["data"]) if ev["name"] == "face_error" else faces.passed(sess)
            if ev["name"] == "ask_answer" and sess.asking:                # home: a tap on badge_ask's options
                sess.asking.tapped(d)
            if sess.widget and d.get("id") == sess.widget.get("id"):     # home: the widget's end
                if ev["name"] == "widget_closed":
                    sess.widget = None
                elif ev["name"] == "widget_done":
                    sess.widget["done"] = True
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
        if len(json.dumps(data)) > MAX_MSG or _depth(data) > JSON_DEPTH:
            return web.json_response({"ok": False, "error": f"data is at most {MAX_MSG} bytes of JSON, "
                                      f"{JSON_DEPTH} levels deep"}, status=400)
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
                   "current": getattr(s, "script_hash", None) == sha(compose(ctx, s, wanted(ctx, s.helmet, s.node))),
                   "files": getattr(s, "files", None), "home": getattr(s, "script_home", False)}
                  for s in ctx["sessions"].values() if getattr(s, "script_hash", None) is not None]
        return web.json_response({"dir": str(root), "files": files, "online": online, "events": list(_events(ctx))})

    async def api_apps(request):
        ctx = request.app[ctx_key]
        info = await asyncio.get_running_loop().run_in_executor(None, apps.describe, ctx,
                                                                list(ctx["sessions"].values()))
        return web.json_response({"dir": str(apps.apps_dir(ctx)), **info})

    async def api_app(request):
        """{"helmet", "node", "name", "action": "install" | "remove" | "run"}: run = install it and make
        it the badge's program (the file becomes `app "<name>"`)."""
        ctx = request.app[ctx_key]
        b, helmet, node = await body_of(request)
        name, action = str(b.get("name") or ""), b.get("action")
        if not apps.NAME.match(name) or action not in ("install", "remove", "run"):
            return web.json_response({"ok": False, "error": "name: an app name; action: install, remove or run"},
                                     status=400)
        targets = [s for s in _sessions(ctx, helmet, node) if getattr(s, "apps", None) is not None]
        if not targets:
            return web.json_response({"ok": False, "error": "that badge is not online, or takes no apps"}, status=409)
        from .badge_tools import app_action
        r = await app_action(ctx, targets[0], name, action)
        return web.json_response(r, status=200 if r.get("ok") else 422)

    app.router.add_get("/api/apps", api_apps)
    app.router.add_post("/api/app", api_app)
    app.router.add_post("/api/script", api_script)
    app.router.add_post("/api/script-msg", api_script_msg)
    app.router.add_get("/api/scripts", api_scripts)


# ---------------------------------------------------------------- apps (apps.py)
async def settled(sess, wait=120.0):
    """After the connection's own sync (libraries, apps, its program): a program sent before it
    ends would be replaced by the one the sync sends."""
    task = getattr(sess, "sync_task", None)
    if task is not None and not task.done() and task is not asyncio.current_task():
        try:
            await asyncio.wait_for(asyncio.shield(task), wait)
        except asyncio.CancelledError:
            if not task.cancelled():                     # we were cancelled, not the sync
                raise
        except Exception:                                # noqa: BLE001 (a timeout; the sync logs its own errors)
            pass


def _target(hv):
    """The node that runs scripts: the speaking one if it does, else the newest that does."""
    return next((s for s in hv.nodes() if getattr(s, "script_hash", None) is not None), None)


# ---------------------------------------------------------------- what scripts ask of Jarvis
# A script's say / ask / clock / remember / recall / status (badge_script.h) arrive as script_call
# {id, op, args} and get script_reply {id, ok, result | error}. Rates are per badge, a minute.
RATES = {"say": 6, "ask": 6, "remember": 60}      # a minute (each remember() rewrites the file)
JSON_DEPTH = 8                      # the badge turns deeper JSON into nil (MAX_DEPTH), and cJSON on its 8 KB
                                    # network task recurses ~64 bytes a level: never send it deeper
ASK_SYSTEM = ("A small program on the helmet's ear badge asks you something. Answer in plain text, in the "
              "language of the question, as long as the question needs (briefly unless it asks for more); "
              "no Markdown.")
ASK_PROMPT, ASK_ANSWER = 64000, 16000      # characters in; bytes back (the badge's frames are 64 KB)


def _depth(v):
    """How deeply `v` (parsed JSON) nests: 0 for a scalar."""
    deepest, todo = 0, [(v, 1)]
    while todo:
        x, d = todo.pop()
        if isinstance(x, (dict, list)):
            deepest = max(deepest, d)
            todo.extend((y, d + 1) for y in (x.values() if isinstance(x, dict) else x))
    return deepest


def _brief(v, n=300):
    """v for the event log: big prompts and answers would make /api/scripts megabytes."""
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return v if len(text) <= n else text[:n] + "…"


def _cut(text, nbytes):
    """text, at most nbytes of UTF-8 (whole characters)."""
    b = text.encode()
    return text if len(b) <= nbytes else b[:nbytes].decode("utf-8", "ignore")
MEMORY_KEYS, MEMORY_BYTES = 64, 16384


def _rate_ok(sess, kind):
    now = time.monotonic()
    hits = sess.__dict__.setdefault("script_rates", {}).setdefault(kind, collections.deque())
    while hits and now - hits[0] > 60:
        hits.popleft()
    if len(hits) >= RATES[kind]:
        return False
    hits.append(now)
    return True


def _memory_path(ctx, sess):
    """An app keeps its own; the other programs for a badge share the badge's."""
    p = path_for(ctx, sess.helmet, sess.node)
    app = apps.launched((sess.programs or {}).get(sess.script_hash) or "")
    return p.with_name(f"{sess.node}.app-{app}.memory.json") if app else p.with_suffix(".memory.json")


def _memory(ctx, sess):
    try:
        d = json.loads(_memory_path(ctx, sess).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


async def speak(sess, ctx, text):
    """Jarvis says `text` on this badge (a script's say), as a turn of its own: the badge is in phase
    "speaking" (a script's melody stops, its on("phase") sees it), another say or a turn cannot talk
    over it, and the wearer starting to talk interrupts it (cancel_turn) like any reply."""
    try:
        await sess.set_phase("speaking")
        await sess.send(P.REPLY, text=text)
        async for chunk in ctx["tts"].synth(text):
            await sess.send_audio(chunk)
        await sess.send(P.AUDIO_END)
        left = sess.audio_left()
        if left:
            await asyncio.sleep(left)
        await sess.set_phase("idle")
    except asyncio.CancelledError:
        await sess.flush_audio()
        raise


async def _do(sess, ctx, op, args):
    """The result of one call; raises ValueError with what to tell the script."""
    if op == "clock":
        t = time.localtime()
        return {"year": t.tm_year, "month": t.tm_mon, "day": t.tm_mday, "hour": t.tm_hour, "min": t.tm_min,
                "sec": t.tm_sec, "wday": (t.tm_wday + 1) % 7 + 1, "yday": t.tm_yday}      # wday 1 = Sunday, like Lua
    if op == "remember":
        key, value = str(args.get("key", ""))[:64], args.get("value")
        if not key:
            raise ValueError("a key is needed")
        if not _rate_ok(sess, "remember"):
            raise ValueError("too many remember() a minute")
        mem = _memory(ctx, sess)
        if value is None:
            mem.pop(key, None)
        else:
            mem[key] = value
        text = json.dumps(mem, ensure_ascii=False)
        if len(mem) > MEMORY_KEYS or len(text.encode()) > MEMORY_BYTES:
            raise ValueError(f"memory full ({MEMORY_KEYS} keys, {MEMORY_BYTES // 1024} KB)")
        p = _memory_path(ctx, sess)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return True
    if op == "recall":
        return _memory(ctx, sess).get(str(args.get("key", ""))[:64])
    if op == "say":
        text = str(args.get("text", "")).strip()[:300]
        if not text:
            raise ValueError("nothing to say")
        if sess.listening or (sess.turn_task and not sess.turn_task.done()):
            raise ValueError("Jarvis is talking")
        if not _rate_ok(sess, "say"):
            raise ValueError("too many say() a minute")
        task = sess.turn_task = asyncio.create_task(speak(sess, ctx, text))
        try:
            await task
        except asyncio.CancelledError:
            me = asyncio.current_task()
            if me is not None and me.cancelling():
                raise
            raise ValueError("interrupted")
        return {"said": text}
    if op == "ask":
        prompt = str(args.get("prompt", "")).strip()[:ASK_PROMPT]
        if not prompt:
            raise ValueError("nothing to ask")
        if not _rate_ok(sess, "ask"):
            raise ValueError("too many ask() a minute")
        # One program question at a time on the LLM: a long prompt takes a while to prefill, and the
        # wearer's turns share the server.
        async with ctx.setdefault("script_ask_lock", asyncio.Lock()):
            text, _ = await ctx["llm"].stream([{"role": "system", "content": ASK_SYSTEM},
                                               {"role": "user", "content": prompt}],
                                              None, lambda s: None, overrides={"temperature": 0.3})
        return _cut((text or "").strip(), ASK_ANSWER)
    if op == "status":
        text = args.get("text")
        sess.script_status = (str(text).strip()[:200] or None) if text is not None else None
        return True
    raise ValueError(f"unknown request: {op}")


async def answer_call(sess, ctx, m):
    cid, op = m.get("id"), str(m.get("op") or "")
    args = m.get("args") if isinstance(m.get("args"), dict) else {}
    try:
        result = await _do(sess, ctx, op, args)
        if _depth(result) > JSON_DEPTH:
            raise ValueError(f"the answer nests deeper than {JSON_DEPTH} levels")
        reply = {"ok": True, "result": result}
    except ValueError as e:
        reply = {"ok": False, "error": str(e)}
    except Exception as e:                                            # noqa: BLE001
        log.warning("%s/%s: script %s failed: %s", sess.helmet, sess.node, op, e)
        reply = {"ok": False, "error": f"{op} failed: {e}"}
    log.info("%s/%s: script %s -> %s", sess.helmet, sess.node, op, "ok" if reply["ok"] else reply["error"])
    _events(ctx).appendleft({"name": f"call:{op}", "data": {"args": _brief(args), "ok": reply["ok"],
                                                             "result": _brief(reply.get("result")),
                                                             "error": reply.get("error")},
                             "t": time.strftime("%H:%M:%S"), "helmet": sess.helmet, "node": sess.node})
    if isinstance(cid, int):
        await sess.send(P.SCRIPT_REPLY, id=cid, **reply)


# ---------------------------------------------------------------- badge_show: widgets on the home screen
# Jarvis puts something on the badge at once, without writing a program: home.lua draws it (ui.lua).
WIDGETS = ("card", "countdown", "counter", "list", "progress", "clear")
COLORS = ("white", "red", "green", "blue", "yellow", "orange", "cyan", "magenta", "purple", "pink", "gray")
# What the badge's fonts draw besides printable ASCII: the platform font's ~180 characters and the
# badge's Chinese font, the 3500 common characters of the General Standard Chinese Characters table
# and some more (data/badge_builtin16.txt, written by firmware/ear-voice/tools/gen_zh16.py with the
# font; tests check it). Anything else would show as boxes, so it is refused and the model
# writes it again with other words.
BADGE_ZH = frozenset((Path(__file__).with_name("data") / "badge_builtin16.txt").read_text(encoding="utf-8").strip())
_widget_ids = __import__("itertools").count(1)


def undrawable(text):
    return sorted({c for c in text if not (" " <= c <= "~") and c not in BADGE_ZH})


def _num(args, key, lo, hi, default=None):
    v = args.get(key, default)
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} must be a number")
    if not lo <= v <= hi:
        raise ValueError(f"{key} must be {lo}..{hi}")
    return int(v) if v == int(v) else v


def widget_of(args):
    """The widget badge_show's arguments describe (raises ValueError)."""
    kind = args.get("kind")
    if kind not in WIDGETS:
        raise ValueError(f"kind is one of {', '.join(WIDGETS)}")
    w = {"kind": kind}
    if kind == "clear":
        return w
    title = str(args.get("title") or "").strip()[:40]
    text = str(args.get("text") or "").strip()[:300]
    items = args.get("items") or []
    if isinstance(items, str):
        items = [i for i in re.split(r"[\n;]+", items) if i.strip()]
    items = [str(i).strip()[:40] for i in items][:8]
    bad = undrawable(title + text + "".join(items))
    if bad:
        raise ValueError(f"the badge's screen cannot draw {''.join(bad[:12])} (it has the 3500 common Chinese "
                         "characters): say it with other words, or in English")
    for k, v in (("title", title), ("text", text)):
        if v:
            w[k] = v
    if items:
        w["items"] = items
    color = args.get("color")
    if color:
        if color not in COLORS:
            raise ValueError(f"color is one of {', '.join(COLORS)}")
        w["color"] = color
    if kind == "countdown":
        w["seconds"] = _num(args, "seconds", 1, 86400)
        if w["seconds"] is None:
            raise ValueError("a countdown needs seconds")
        say = str(args.get("say_at_end") or "").strip()[:200]
        if say:
            w["say"] = say
    if kind in ("counter", "progress"):
        w["value"] = _num(args, "value", -1e9, 1e9, 0)
    if kind == "progress":
        w["max"] = _num(args, "max", 1e-9, 1e9, 100)
    if kind == "card" and not (title or text):
        raise ValueError("a card needs a title or text")
    if kind == "list" and not items:
        raise ValueError("a list needs items")
    secs = _num(args, "for_seconds", 1, 86400)
    if secs:
        w["for_seconds"] = secs
    return w


# ---------------------------------------------------------------- badge_ask: ask, wait for the answers
ASK_WAIT = 180                      # seconds for all the answers


def _units(s):
    """How wide text is on the badge: a letter 1 (8 px), a Chinese character 2 (16 px)."""
    return sum(1 if ord(c) < 128 else 2 for c in s)


def questions_of(args):
    """badge_ask's questions, checked (raises ValueError)."""
    qs = args.get("questions")
    if not isinstance(qs, list) or not 1 <= len(qs) <= 4:
        raise ValueError("questions: a list of 1 to 4")
    out = []
    for q in qs:
        if not isinstance(q, dict):
            raise ValueError("each question is {question, options, recommended, multi_select}")
        text = str(q.get("question") or "").strip()
        opts = q.get("options")
        if isinstance(opts, str):
            opts = re.split(r"[\n;/,]+", opts)
        opts = [str(o).strip() for o in (opts if isinstance(opts, list) else []) if str(o).strip()]
        if not text or _units(text) > 36:
            raise ValueError(f"a question is 1 to 18 Chinese characters or 36 letters: {text!r}")
        if not 2 <= len(opts) <= 4 or len(set(opts)) != len(opts):
            raise ValueError(f"{text!r} needs 2 to 4 different options")
        long = [o for o in opts if _units(o) > 18]
        if long:
            raise ValueError(f"options are at most 9 Chinese characters or 18 letters: {long}")
        bad = undrawable(text + "".join(opts))
        if bad:
            raise ValueError(f"the badge's screen cannot draw {''.join(bad[:12])}: say it with other words")
        multi = q.get("multi_select") in (True, "true", "True")
        rec = q.get("recommended")
        out.append({"question": text, "options": opts, "multi": multi,
                    "rec": opts.index(rec) + 1 if rec in opts else None})
    return out


class Asking:
    """The questions badge_ask is waiting on: one page each on the badge; a tap on an option (the
    badge's "ask_answer") or what the wearer says or types instead answers the page showing."""

    def __init__(self, questions):
        self.questions, self.answers, self.widget_id = questions, [], None
        self.came = asyncio.Queue()

    def tapped(self, d):
        """ask_answer from the badge: taken when it is for the page showing and names its options."""
        q = self.questions[len(self.answers)] if len(self.answers) < len(self.questions) else None
        picked = d.get("picked")
        picked = [] if picked == {} else picked          # (an empty Lua table is an object in JSON)
        if (q and d.get("id") == self.widget_id and isinstance(picked, list) and all(p in q["options"] for p in picked)
                and (len(picked) == 1 or q["multi"]) and len(set(picked)) == len(picked)):
            self.came.put_nowait({"picked": picked})
        else:
            log.warning("badge_ask: an answer that is not for this question: %s", json.dumps(d, ensure_ascii=False)[:200])

    def said(self, text):
        if text.strip():
            self.came.put_nowait({"said": text.strip()})


async def ask(hv, args):
    """badge_ask: show the questions one at a time on the badge and wait for their answers."""
    sess = _home_node(hv)
    if sess is None:
        return {"ok": False, "error": "the badge's home screen is not running"}
    try:
        qs = questions_of(args if isinstance(args, dict) else {})
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    zh = any(_units(c) == 2 for q in qs for c in q["question"])
    a = sess.asking = Asking(qs)
    end = time.monotonic() + ASK_WAIT
    try:
        while len(a.answers) < len(qs):
            q = qs[len(a.answers)]
            a.widget_id = next(_widget_ids)
            w = {"kind": "ask", "id": a.widget_id, "question": q["question"], "options": q["options"],
                 "multi": q["multi"], "hint": "按住说别的" if zh else "Hold to talk", "ok": "好" if zh else "OK"}
            if q["rec"]:
                w["rec"] = q["rec"]
            if len(qs) > 1:
                w["page"] = f"{len(a.answers) + 1}/{len(qs)}"
            await sess.send(P.SCRIPT_MSG, data={"widget": w})
            sess.widget = dict(w, shown_at=time.time())
            if hasattr(hv, "sess"):                   # waiting for the wearer (after a spoken answer, too)
                await hv.sess.set_phase("idle")
            try:
                got = await asyncio.wait_for(a.came.get(), max(0.1, end - time.monotonic()))
            except TimeoutError:
                return {"ok": True, "answers": a.answers, "timeout": True,
                        "unanswered": [q["question"] for q in qs[len(a.answers):]],
                        "note": f"no answer for {ASK_WAIT // 60} minutes"}
            a.answers.append({"question": q["question"], **got})
            log.info("%s/%s: badge_ask answer %s", sess.helmet, sess.node, json.dumps(a.answers[-1], ensure_ascii=False))
        return {"ok": True, "answers": a.answers}
    finally:
        sess.asking = None
        if sess.widget and sess.widget.get("kind") == "ask":
            sess.widget = None
            with contextlib.suppress(Exception):
                await sess.send(P.SCRIPT_MSG, data={"widget": {"kind": "clear", "id": next(_widget_ids)}})


def _home_node(hv):
    return next((s for s in hv.nodes() if getattr(s, "script_home", False)), None)


async def show(hv, args):
    """badge_show: put a widget on the badge's home screen (or clear it)."""
    sess = _home_node(hv)
    if sess is None:
        return {"ok": False, "error": "the badge's home screen is not running"}
    try:
        w = widget_of(args if isinstance(args, dict) else {})
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    w["id"] = next(_widget_ids)
    await sess.send(P.SCRIPT_MSG, data={"widget": w})
    sess.widget = None if w["kind"] == "clear" else dict(w, shown_at=time.time())
    log.info("%s/%s: badge_show %s", sess.helmet, sess.node, json.dumps(w, ensure_ascii=False)[:200])
    return {"ok": True, "shown": w["kind"]}


def widget_status(sess):
    """For the status note: what badge_show put on the screen, or ""."""
    w = sess.widget
    if not w or w["kind"] == "ask":                # (asked in the turn going on)
        return ""
    what = f"{w['kind']}" + (f" '{w['title']}'" if w.get("title") else "")
    if w["kind"] == "countdown":
        left = w["seconds"] - (time.time() - w["shown_at"])
        if w.get("done") or left <= 0:
            return f"the badge shows a finished {what}"
        return f"the badge shows a {what}, {int(left) // 60}:{int(left) % 60:02d} left"
    if w["kind"] in ("counter", "progress"):
        return f"the badge shows a {what} at {w['value']}" + (f" of {w['max']}" if w["kind"] == "progress" else "")
    return f"the badge shows a {what}"


def reshow(sess):
    """The program was loaded again (it starts with an empty screen): put the widget back."""
    w = sess.widget
    if not w or not sess.script_home:
        return
    again = {k: v for k, v in w.items() if k not in ("shown_at", "done")}
    if w["kind"] == "countdown":
        left = w["seconds"] - (time.time() - w["shown_at"])
        if left < 1 or w.get("done"):
            sess.widget = None
            return
        again.update(seconds=round(left), total=w["seconds"])
    task = asyncio.create_task(sess.send(P.SCRIPT_MSG, data={"widget": again}))
    sess.__dict__.setdefault("bg_tasks", set()).add(task)
    task.add_done_callback(sess.bg_tasks.discard)
