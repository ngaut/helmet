"""What badge programs may do through Jarvis: permissions, granted by the wearer.

A program (one Jarvis wrote, one sent through the admin API, or an app from badge_apps/) gets
nothing that reaches beyond the badge unless it was granted. Six permissions:

    camera      picture("camera"), jarvis("look")
    move        jarvis("visor_set" / "turret_aim" / "turret_home")
    internet    fetch(), picture(<url>)
    speak       say(): Jarvis's voice says the program's words
    converse    tell(): a conversation turn, which may use only the tools the program's own
                permissions allow (never programs, apps, permissions or standing instructions)
    commands    command(): new voice commands for Jarvis

Free: what stays on the badge (screen, lights, sound, touch, IMU, timers), ask() (the local model,
no tools), send(), status(), clock(), and remember() / recall(), which each program keeps apart.

Who grants:
    - a program Jarvis writes: what the wearer asked for (badge_program's allow, taken only in a
      turn the wearer started, not one a program or a standing instruction started), on top of what
      the program it replaces had (not what an app it replaces had);
    - an app: what its app.json declares ("permissions": [...]), when the wearer says yes: badge_app
      run answers needs_permission, Jarvis asks, and the wearer's next words grant it only if they
      are a plain yes (confirm(); decided here, not by the model). An update that declares more
      asks again; it never gets more than it declares; removing the app drops its grants;
    - more for the running program (badge_permissions grant): the same spoken yes;
    - the admin API (local only): everything, unless the request names less;
    - a program file edited by hand on the Mac (badge_scripts/<helmet>/<node>.lua, a program
      Jarvis has no record of): everything, as the Mac is the owner's. This also covers programs
      from before permissions existed.
The wearer can take any of it back (badge_permissions).

Stored in server.grants_file (grants.json): programs by the SHA-256 of their code (a new program
starts from its own grant), apps by name. Enforced here on the Mac (scripts._do, tools.execute,
turn.run_turn): everything a program can reach beyond the badge goes through Jarvis.
"""
import contextvars
import hashlib
import json
import logging
import re
import time
from pathlib import Path

log = logging.getLogger("jarvis.grants")

PERMS = ("camera", "move", "internet", "speak", "converse", "commands")
PERM_TOOLS = {"camera": {"look"}, "move": {"visor_set", "turret_aim", "turret_home"}}
FREE_TOOLS = {"badge_face", "status_get", "time_now", "badge_show", "badge_ask", "standing_list"}
# Never in a turn a program started: they change what runs, or what may.
ADMIN_TOOLS = {"badge_program", "badge_face_style", "badge_app", "badge_permissions", "standing_add", "standing_remove"}
KEEP_PROGRAMS = 64

# Who started the turn (or the program call) running now: ("wearer" | "standing" | "program", allowed).
origin = contextvars.ContextVar("jarvis_origin", default=("wearer", frozenset(PERMS)))


def _path(ctx):
    return Path(ctx["cfg"]["server"].get("grants_file") or "grants.json")


def _load(ctx):
    if "grants" in ctx:
        return ctx["grants"]
    p = _path(ctx)
    try:
        g = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(g, dict):
            raise ValueError
    except FileNotFoundError:
        g = None
    except (OSError, ValueError):
        log.warning("%s is not readable: no program has any permission until it is fixed or removed", p)
        g = {"programs": {}, "apps": {}, "broken": True}
    if g is None:
        g = {"programs": {}, "apps": {}}
    g.setdefault("programs", {})
    g.setdefault("apps", {})
    ctx["grants"] = g
    return g


def _save(ctx):
    g = ctx["grants"]
    if g.get("broken"):
        return                                       # (never over a file we could not read)
    progs = g["programs"]
    from . import scripts
    root = scripts._dir(ctx)                         # never the record of a program a badge has now
    current = {_sha(f.read_text(encoding="utf-8-sig", errors="replace")) for f in root.glob("*/*.lua")} \
        if root.is_dir() else set()
    for k in [k for k in sorted(progs, key=lambda k: progs[k].get("t", 0)) if k not in current][:-KEEP_PROGRAMS]:
        progs.pop(k)
    p = _path(ctx)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(g, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(p)


def _sha(code):
    return hashlib.sha256((code or "").encode()).hexdigest()


def clean(perms):
    """Known permissions only, in order."""
    want = set(perms or [])
    return [p for p in PERMS if p in want]


# ---------------------------------------------------------------- what a program may do
def launched_app(code):
    """The app a program only launches (`app "name"`, maybe with comments), else None."""
    from . import apps
    names = apps.uses(code)
    if len(names) != 1:
        return None
    toks = [t for t in apps.lua_tokens(code) if not t.startswith("--")]
    return names[0] if toks in (["app", f'"{names[0]}"'], ["app", f"'{names[0]}'"],
                                ["app", "(", f'"{names[0]}"', ")"], ["app", "(", f"'{names[0]}'", ")"]) else None


def app_declared(ctx, name):
    from . import apps
    return apps.declared(ctx, name)


def app_allowed(ctx, name):
    """What the app may do: what it declares and the wearer granted."""
    return app_declared(ctx, name) & set(_load(ctx)["apps"].get(name, []))


def recorded(ctx, code, apps=True):
    """What the program `code` was granted: its record, or (apps) the app it launches; None if
    neither."""
    if not code:
        return set()
    rec = _load(ctx)["programs"].get(_sha(code))
    if rec is not None:
        return set(rec.get("allow", []))
    name = launched_app(code) if apps else None
    return app_allowed(ctx, name) if name else None


def of_code(ctx, code, owner_file=None):
    """What the program `code` may do. owner_file: the badge's program file on the Mac; that file,
    with no record, is the owner's own: everything (not while grants.json is unreadable: then its
    records are unknown, and a restricted program would get everything)."""
    got = recorded(ctx, code)
    if got is not None:
        return got
    owners = owner_file is not None and code == owner_file and not _load(ctx).get("broken")
    return set(PERMS) if owners else set()


def running(ctx, sess):
    """What the program the badge runs now may do: nothing when Jarvis does not know it."""
    code = (getattr(sess, "programs", None) or {}).get(getattr(sess, "script_hash", None))
    if code is None:
        return set()
    from . import scripts
    return of_code(ctx, code, scripts.wanted(ctx, sess.helmet, sess.node))


def identity(ctx, sess):
    """Whose remember() / recall() this is: the app's when the program is one, else the badge's
    programs'."""
    code = (getattr(sess, "programs", None) or {}).get(getattr(sess, "script_hash", None))
    return launched_app(code or "")


# ---------------------------------------------------------------- granting
def wearer_turn():
    return origin.get()[0] == "wearer"


def set_program(ctx, code, allow, node=""):
    g = _load(ctx)
    g["programs"][_sha(code)] = {"allow": clean(allow), "node": node, "t": time.time()}
    _save(ctx)


def grant_app(ctx, name, perms):
    g = _load(ctx)
    g["apps"][name] = clean(set(g["apps"].get(name, [])) | set(perms))
    _save(ctx)


def drop_app(ctx, name):
    """The app is gone: so are its grants (another app may come under its name)."""
    g = _load(ctx)
    if g["apps"].pop(name, None) is not None:
        _save(ctx)


# A grant the wearer is asked to confirm: Jarvis says what the app (or the program) wants, and only
# the wearer's next words, if they are a plain yes, grant it. Decided here, not by the model, so
# text a program passed on cannot talk Jarvis into granting.
_YES_WORD = (r"(yes|yeah|yep|sure|ok|okay|go ahead|do it|allow it|allow|fine|是|是的|对|好|好的|好吧|可以|行|同意|"
             r"允许|没问题|嗯|给它|给吧)")
YES = re.compile(rf"\s*{_YES_WORD}([\s,.!。！，~]*{_YES_WORD})?[\s,.!。！，~]*(please|jarvis|贾维斯|吧|呀|的)?[\s.!。！]*", re.I)
CONFIRM_S = 120


def ask(ctx, helmet, app, code, perms):
    """Ask the wearer for perms for the app `app` (or the program `code`): until their next words."""
    ctx.setdefault("pending_grants", {})[helmet] = {"app": app, "code": code, "perms": clean(perms), "t": time.time()}


def confirm(ctx, helmet, text):
    """At the start of the wearer's turn: grant what was asked if their words are a yes. A line for
    the model about it, or None when nothing was pending."""
    p = ctx.get("pending_grants", {}).pop(helmet, None)
    if not p or time.time() - p["t"] > CONFIRM_S:
        return None
    who = f"the app {p['app']}" if p["app"] else "the badge's program"
    if not YES.fullmatch(text or ""):
        return f"The wearer did not grant {who} {', '.join(p['perms'])} (no plain yes): nothing was granted."
    if p["app"]:
        grant_app(ctx, p["app"], set(p["perms"]) & app_declared(ctx, p["app"]))
    else:
        set_program(ctx, p["code"], of_code(ctx, p["code"], p["code"]) | set(p["perms"]))
    log.info("%s: the wearer granted %s %s", helmet, who, ", ".join(p["perms"]))
    return (f"The wearer just said yes: {who} may now use {', '.join(p['perms'])}"
            + (f" (call badge_app run for {p['app']} again if that is what they asked for)." if p["app"] else "."))


def revoke(ctx, code, app, perms):
    """Take perms back from the app `app`, or (app None) from the program `code` (the badge's file).
    Returns what it may still do."""
    g = _load(ctx)
    if app:
        g["apps"][app] = clean(set(g["apps"].get(app, [])) - set(perms))
        _save(ctx)
        return app_allowed(ctx, app)
    left = clean(of_code(ctx, code, code) - set(perms))
    set_program(ctx, code, left)
    return set(left)


def tools_for(allowed):
    """The tools a turn a program started may use (its commands aside: tool_ok)."""
    out = set(FREE_TOOLS)
    for p in allowed:
        out |= PERM_TOOLS.get(p, set())
    return out - ADMIN_TOOLS


def tool_ok(name, allowed):
    """May a turn a program with `allowed` started use the tool `name`?"""
    if name.startswith("cmd_"):
        return "commands" in allowed
    return name in tools_for(allowed)


def needed(op, args):
    """The permission a program's call (script_call op, args) needs, or None."""
    if op == "tool":
        name = str(args.get("name", ""))
        return next((p for p, t in PERM_TOOLS.items() if name in t), None)
    if op == "picture":
        return "camera" if str(args.get("source", "")) == "camera" else "internet"
    if op == "commands" and not args.get("list"):
        return None                                  # (none: every program says so when it comes online)
    return {"say": "speak", "turn": "converse", "fetch": "internet", "commands": "commands"}.get(op)
