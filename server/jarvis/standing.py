"""Standing instructions: the wearer's everyday agents, kept as data, not code.

A standing instruction is a trigger and a sentence: "every day at 08:00: tell me today's weather
and my first appointment, briefly", "in 25 minutes: tell me the focus time is over", "when the
visor closes: say the battery level". When it is due, the sentence goes to Jarvis as a turn of its
own (marked as a standing instruction), so it can use every tool it has: speak, look, move the
visor, put something on the badge. Nothing new runs on the Mac and no program is written.

Triggers (exactly one):
    {"at": <unix time>}                  once (from in_minutes, or a date and time); then removed
    {"daily": "HH:MM", "days": [0..6]}   every day at a time (days: Monday = 0; absent = every day)
    {"every": <minutes>}                 every N minutes (at least MIN_EVERY)
    {"on": <event>}                      when something happens on the helmet: see EVENTS

Kept in server.standing_file (local data, like devices.json). The tools standing_add,
standing_list and standing_remove are how Jarvis manages them; /api/standing lists them.

Limits: a time trigger that comes while the wearer or Jarvis is talking waits for the turn to end;
one that finds the helmet offline (or in the quiet hours) runs when it can, within GRACE seconds,
else it is skipped (a missed reminder an hour late helps nobody). An event trigger runs at most
once a minute (an hour for "online", so a flaky Wi-Fi does not repeat the morning briefing), and a
helmet runs at most PER_HOUR instructions an hour.
"""
import asyncio
import collections
import json
import logging
import re
import time
from pathlib import Path

from aiohttp import web

log = logging.getLogger("jarvis.standing")

EVENTS = {
    "online": "the helmet connects to Jarvis (e.g. it was switched on)",
    "visor_open": "the visor has opened",
    "visor_closed": "the visor has closed",
    "nod": "the wearer nods",
    "shake": "the wearer shakes their head",
}
BADGE_EVENT = re.compile(r"^badge:[A-Za-z0-9_]{1,40}$")    # the badge's program called send("<name>", ...)
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
MIN_EVERY = 5               # minutes
MAX_ITEMS = 50              # per helmet
GRACE = 30 * 60             # seconds a due time trigger may wait (offline, busy, quiet hours)
EVENT_GAP = {"online": 3600}
DEFAULT_GAP = 60
PER_HOUR = 20
TICK = 1.0
PREFIX = ("(A standing instruction the wearer gave earlier is due now. Carry it out without asking "
          "back, briefly; the wearer may be doing something else.) ")


# ---------------------------------------------------------------- time
def _now():
    return time.time()


def _hhmm(text):
    m = re.fullmatch(r"\s*(\d{1,2})[:：.](\d{2})\s*", str(text))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise ValueError(f"a time is HH:MM, not {text!r}")
    return int(m.group(1)), int(m.group(2))


def _at(text, now):
    """'YYYY-MM-DD HH:MM' or 'HH:MM' (the next one) as a unix time."""
    text = str(text).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})[ T](\d{1,2}:\d{2})", text)
    if m:
        h, mi = _hhmm(m.group(4))
        t = time.mktime((int(m.group(1)), int(m.group(2)), int(m.group(3)), h, mi, 0, 0, 0, -1))
        if t <= now:
            raise ValueError(f"{text} has passed")
        return t
    h, mi = _hhmm(text)
    lt = time.localtime(now)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, mi, 0, 0, 0, -1))
    return t if t > now else time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + 1, h, mi, 0, 0, 0, -1))


def next_due(trig, after):
    """The first time after `after` that `trig` fires (None for an event trigger, or a one-shot
    already past)."""
    if "at" in trig:
        return trig["at"] if trig["at"] > after else None
    if "every" in trig:
        return after + trig["every"] * 60
    if "daily" in trig:
        h, mi = _hhmm(trig["daily"])
        days = trig.get("days") or list(range(7))
        lt = time.localtime(after)
        for d in range(8):                                  # (mktime normalises day overflow)
            t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + d, h, mi, 0, 0, 0, -1))
            if t > after and time.localtime(t).tm_wday in days:
                return t
    return None


def describe(trig):
    if "at" in trig:
        return "once at " + time.strftime("%Y-%m-%d %H:%M", time.localtime(trig["at"]))
    if "every" in trig:
        return f"every {trig['every']} minutes"
    if "daily" in trig:
        days = trig.get("days")
        return f"at {trig['daily']} " + ("every day" if not days else "on " + ", ".join(DAYS[d] for d in days))
    return f"when {EVENTS.get(trig['on'], trig['on'])}" if not trig["on"].startswith("badge:") else \
        f"when the badge's program sends {trig['on'][6:]!r}"


def _quiet(cfg, t):
    """Is t in the quiet hours ("23:00-07:00"; "" = none)?"""
    q = str(cfg.get("quiet") or "").strip()
    if not q:
        return False
    a, b = (_hhmm(x) for x in q.split("-", 1))
    lt = time.localtime(t)
    now, start, end = lt.tm_hour * 60 + lt.tm_min, a[0] * 60 + a[1], b[0] * 60 + b[1]
    return start <= now < end if start <= end else now >= start or now < end


# ---------------------------------------------------------------- the store
class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.items, self.next_id = [], 1
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            self.items, self.next_id = list(d.get("items") or []), int(d.get("next_id") or 1)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("standing instructions: cannot read %s: %s (starting empty)", self.path, e)
        now = _now()
        for it in self.items:                               # missed while the server was down
            if it.get("due") and it["due"] < now - GRACE:
                it["due"] = next_due(it["trigger"], now)
        self.items = [it for it in self.items if "on" in it["trigger"] or it.get("due")]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"next_id": self.next_id, "items": self.items}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    def of(self, helmet):
        return [it for it in self.items if it["helmet"] == helmet]


def store(ctx):
    if "standing" not in ctx:
        ctx["standing"] = Store(ctx["cfg"]["server"].get("standing_file") or "standing.json")
    return ctx["standing"]


def _view(it):
    out = {"id": it["id"], "instruction": it["text"], "when": describe(it["trigger"])}
    if it.get("due"):
        out["next"] = time.strftime("%Y-%m-%d %H:%M", time.localtime(it["due"]))
    return out


def trigger_from(args, now):
    """The trigger the tool's arguments describe (exactly one of in_minutes, at, daily,
    every_minutes, on)."""
    given = [k for k in ("in_minutes", "at", "daily", "every_minutes", "on") if args.get(k) not in (None, "", [])]
    if len(given) != 1:
        raise ValueError("give exactly one of in_minutes, at, daily, every_minutes, on"
                         + (f" (got {', '.join(given)})" if given else ""))
    k = given[0]
    if k == "in_minutes":
        m = float(args[k])
        if not 0 < m <= 7 * 24 * 60:
            raise ValueError("in_minutes: more than 0, at most a week")
        return {"at": now + m * 60}
    if k == "at":
        return {"at": _at(args[k], now)}
    if k == "daily":
        _hhmm(args[k])
        trig = {"daily": "%02d:%02d" % _hhmm(args[k])}
        days = args.get("weekdays")
        if days:
            if isinstance(days, str):
                days = re.split(r"[\s,]+", days.strip())
            try:
                trig["days"] = sorted({DAYS.index(str(d).lower()[:3]) for d in days})
            except ValueError:
                raise ValueError(f"weekdays are {', '.join(DAYS)}")
        return trig
    if k == "every_minutes":
        m = int(float(args[k]))
        if m < MIN_EVERY:
            raise ValueError(f"every_minutes: at least {MIN_EVERY}")
        return {"every": m}
    ev = str(args[k]).strip()
    if ev not in EVENTS and not BADGE_EVENT.match(ev):
        raise ValueError(f"on: one of {', '.join(EVENTS)}, or badge:<name>")
    return {"on": ev}


# ---------------------------------------------------------------- tools
SPECS = {
    "standing_add": {
        "cap": None, "local": True,
        "description": "Keep an instruction to carry out later or repeatedly, by yourself: once after some "
                       "minutes or at a time, every day at a time, every N minutes, or when something "
                       "happens on the helmet. When it is due you get it like a request from the wearer "
                       "and can use all your tools (speak, look, move the visor, show things on the badge). "
                       "Use it for reminders, timers that end with something said, briefings, routines and "
                       "checks: 'remind me in 20 minutes to stretch', 'every morning at 8 tell me the "
                       "weather', 'when I close the visor, say the battery'. Give exactly one of in_minutes, "
                       "at, daily (with weekdays if not every day), every_minutes, on. Not for instant "
                       "reactions or animations on the badge itself (badge_program does those).",
        "parameters": {"type": "object", "properties": {
            "instruction": {"type": "string", "description": "what to do when it is due, written as a request "
                                                             "to Jarvis, with every detail the wearer gave"},
            "in_minutes": {"type": "number", "description": "once, this many minutes from now"},
            "at": {"type": "string", "description": "once, at 'HH:MM' (the next one) or 'YYYY-MM-DD HH:MM'"},
            "daily": {"type": "string", "description": "every day at 'HH:MM'"},
            "weekdays": {"type": "array", "items": {"type": "string", "enum": DAYS},
                         "description": "with daily: only these days"},
            "every_minutes": {"type": "number", "description": f"repeatedly, every N minutes (at least {MIN_EVERY})"},
            "on": {"type": "string", "description": "when an event happens: " + "; ".join(
                f"{k} = {v}" for k, v in EVENTS.items()) + "; badge:<name> = the badge's program sends <name>"}},
            "required": ["instruction"]},
    },
    "standing_list": {
        "cap": None, "local": True,
        "description": "List the standing instructions (reminders, routines) with their ids.",
        "parameters": {"type": "object", "properties": {}},
    },
    "standing_remove": {
        "cap": None, "local": True,
        "description": "Remove a standing instruction by its id (the status note and standing_list show them).",
        "parameters": {"type": "object", "properties": {
            "id": {"type": "number", "description": "the instruction's id"}}, "required": ["id"]},
    },
}


def tool(hv, name, args):
    """Run standing_add / standing_list / standing_remove for the helmet `hv`; the result for the LLM."""
    ctx, helmet = hv.ctx, hv.sess.helmet
    st = store(ctx)
    if name == "standing_list":
        return {"ok": True, "instructions": [_view(it) for it in st.of(helmet)]}
    if name == "standing_remove":
        try:
            iid = int(args.get("id"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "id must be a number"}
        it = next((x for x in st.of(helmet) if x["id"] == iid), None)
        if it is None:
            return {"ok": False, "error": f"no standing instruction {iid}"}
        st.items.remove(it)
        st.save()
        log.info("standing #%d removed (%s)", iid, it["text"][:60])
        return {"ok": True, "removed": _view(it)}
    text = str(args.get("instruction") or "").strip()[:1000]
    if not text:
        return {"ok": False, "error": "instruction is empty"}
    if len(st.of(helmet)) >= MAX_ITEMS:
        return {"ok": False, "error": f"{MAX_ITEMS} standing instructions at most; remove some first"}
    now = _now()
    try:
        trig = trigger_from(args, now)
    except (ValueError, TypeError) as e:
        return {"ok": False, "error": str(e)}
    it = {"id": st.next_id, "helmet": helmet, "text": text, "trigger": trig,
          "due": next_due(trig, now), "created": time.strftime("%Y-%m-%d %H:%M"), "runs": 0, "last": None}
    st.next_id += 1
    st.items.append(it)
    st.save()
    log.info("standing #%d added: %s: %s", it["id"], describe(trig), text[:80])
    return {"ok": True, "added": _view(it)}


def status_line(hv):
    """For Jarvis's live status note: the standing instructions, short."""
    items = store(hv.ctx).of(hv.sess.helmet)
    if not items:
        return ""
    shown = "; ".join(f"#{it['id']} {describe(it['trigger'])}: {it['text'][:60]}" for it in items[:8])
    return f"standing instructions: {shown}" + (f" (+{len(items) - 8} more)" if len(items) > 8 else "")


# ---------------------------------------------------------------- running them
def _voice_node(ctx, helmet):
    """The node of `helmet` that talks with the wearer (not the turret), newest first."""
    nodes = [s for s in ctx["sessions"].values()
             if s.helmet == helmet and not s.ws.closed and s.node != "turret" and "turret" not in s.caps]
    return max(nodes, key=lambda s: s.connected_at, default=None)


def _busy(sess):
    return sess.listening or (sess.turn_task is not None and not sess.turn_task.done())


def _hour_ok(ctx, helmet):
    runs = ctx.setdefault("standing_runs", {}).setdefault(helmet, collections.deque())
    now = _now()
    while runs and now - runs[0] > 3600:
        runs.popleft()
    return len(runs) < PER_HOUR


async def _run(ctx, it, why):
    """Start the turn for `it`. True when it started."""
    sess = _voice_node(ctx, it["helmet"])
    if sess is None or _busy(sess) or not _hour_ok(ctx, it["helmet"]):
        return False
    from .gateway import start_turn
    ctx["standing_runs"][it["helmet"]].append(_now())
    it["runs"] = it.get("runs", 0) + 1
    it["last"] = _now()
    log.info("standing #%d (%s): %s", it["id"], why, it["text"][:80])
    ctx.setdefault("standing_events", collections.deque(maxlen=50)).appendleft(
        {"id": it["id"], "why": why, "t": time.strftime("%H:%M:%S"), "session": sess.id})
    await start_turn(sess, ctx, text=PREFIX + it["text"], origin="standing")
    return True


async def tick(ctx):
    """Run what is due. Called every TICK seconds by the loop (and directly by tests)."""
    st, cfg, now = store(ctx), ctx["cfg"].get("standing") or {}, _now()
    changed = False
    for it in list(st.items):
        due = it.get("due")
        if not due or due > now:
            continue
        if now - due > GRACE:                               # waited too long: skip this one
            log.info("standing #%d skipped: due %s, the helmet was not free", it["id"],
                     time.strftime("%H:%M", time.localtime(due)))
            it["due"] = next_due(it["trigger"], now)
        elif _quiet(cfg, now) or not await _run(ctx, it, "time"):
            continue                                        # try again next tick
        else:
            it["due"] = next_due(it["trigger"], now)
        if it["due"] is None and "on" not in it["trigger"]:
            st.items.remove(it)                             # a one-shot, done
        changed = True
    if changed:
        st.save()


def event(ctx, helmet, name):
    """Something happened on `helmet` (gateway.py, scripts.py): run the instructions waiting for it."""
    if "standing" not in ctx and not Path(ctx["cfg"]["server"].get("standing_file") or "standing.json").exists():
        return
    st = store(ctx)
    for it in st.of(helmet):
        if it["trigger"].get("on") != name:
            continue
        gap = EVENT_GAP.get(name, DEFAULT_GAP)
        if it.get("last") and _now() - it["last"] < gap:
            continue
        task = asyncio.create_task(_event_run(ctx, it, name))
        ctx.setdefault("standing_tasks", set()).add(task)
        task.add_done_callback(ctx["standing_tasks"].discard)


async def _event_run(ctx, it, name):
    # The event may come just before the turn that caused it ends (the visor closes while Jarvis says
    # "closing it"): wait up to 20 s for the helmet to be free.
    for _ in range(40):
        if it not in store(ctx).items:
            return
        if await _run(ctx, it, name):
            store(ctx).save()
            return
        await asyncio.sleep(0.5)


async def loop(ctx):
    while True:
        try:
            await tick(ctx)
        except Exception:                                   # noqa: BLE001  (never let the loop die)
            log.exception("standing instructions: tick failed")
        await asyncio.sleep(TICK)


def setup(app, ctx_key):
    async def start(app):
        ctx = app[ctx_key]
        store(ctx)
        ctx["standing_loop"] = asyncio.create_task(loop(ctx))

    async def stop(app):
        t = app[ctx_key].get("standing_loop")
        if t:
            t.cancel()

    async def api_standing(request):
        ctx = request.app[ctx_key]
        return web.json_response({"instructions": [dict(_view(it), helmet=it["helmet"], runs=it.get("runs", 0))
                                                   for it in store(ctx).items],
                                  "recent": list(ctx.get("standing_events") or [])})

    app.on_startup.append(start)
    app.on_cleanup.append(stop)
    app.router.add_get("/api/standing", api_standing)
