"""Tools Jarvis can call. Only tools whose capability (cap) the helmet reported are offered.
The node that carries out a command (badge, turret) checks it again (interlocks, limits); this validation is only
the first line. There is deliberately no laser tool."""
import datetime
import json
import math

from . import grants, standing

PERMS = ["camera", "move", "internet", "speak", "converse", "commands"]     # grants.PERMS
MOODS = ["neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking", "love"]

SPECS = {
    "visor_set": {
        "cap": "visor",
        "description": "Open or close the visor (the faceplate). It only opens fully or closes fully.",
        "parameters": {"type": "object", "properties": {
            "open": {"type": "boolean", "description": "true = open, false = close"}},
            "required": ["open"]},
    },
    "badge_face": {
        "cap": "face",
        "description": "Change the face shown on the ear badge displays, so people nearby can see Jarvis's mood.",
        "parameters": {"type": "object", "properties": {
            "mood": {"type": "string", "enum": MOODS}}, "required": ["mood"]},
    },
    "badge_face_style": {
        "cap": "script",
        "description": "Change how the face on the ear badge's screen looks (its style, in every mood and "
                       "while listening, thinking and speaking); badge_face only picks the mood. make: design "
                       "a new style from the wearer's description (e.g. 'Matrix style: green code rain', "
                       "'TiDB-themed', 'pixel cat eyes') and show it; whenever the wearer describes a look or asks to "
                       "change, fix or redo one, it is make (a kept style's exact name changes that style, a new "
                       "name keeps the others); it takes several seconds. use: only to switch, without changes, "
                       "to a kept style by name, or 'normal' for the built-in face. list: the kept styles. "
                       "remove: delete one.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["make", "use", "list", "remove"]},
            "name": {"type": "string", "description": "a short name for the style as the wearer would say it, "
                                                      "with names spelt their way (e.g. Matrix, TiDB Hex); use: a "
                                                      "kept name, or normal"},
            "request": {"type": "string", "description": "make: the look the wearer wants, with every detail "
                                                         "they gave (colours, motifs, feel)"}},
            "required": ["action"]},
    },
    "turret_aim": {
        "cap": "turret",
        "description": "Point the crown turret in a direction, relative to where the wearer faces; its camera "
                       "looks there (the laser stays off). The camera sees about 55 degrees wide and 42 high: "
                       "for something on the wearer's left or right, 30 to 45 degrees is usually enough; "
                       "things on a table nearby are about 20 degrees down.",
        "parameters": {"type": "object", "properties": {
            "yaw": {"type": "number", "minimum": -180, "maximum": 180, "description": "degrees, positive = right"},
            "pitch": {"type": "number", "minimum": -35, "maximum": 60, "description": "degrees, positive = up"}},
            "required": ["yaw", "pitch"]},
    },
    "turret_home": {
        "cap": "turret",
        "description": "Return the turret to straight ahead.",
        "parameters": {"type": "object", "properties": {}},
    },
    "look": {
        "cap": "camera",
        "description": "Look through the camera and answer a question about what it sees. "
                       "Use it for anything that needs eyes: what is in front of you, what the user is "
                       "holding or wearing, reading text, colours, counting things.",
        "parameters": {"type": "object", "properties": {
            "question": {"type": "string", "description": "what to find out from the picture, in the user's words"}},
            "required": ["question"]},
    },
    "badge_program": {
        "cap": "script",
        "description": "Give the ear badge a new ability by writing a small program for it. It can: show "
                       "faces, text and its own drawings and animations on its round screen; drive the side "
                       "lighting; play beeps and melodies; react to taps on the screen, to you listening, "
                       "thinking or speaking, to the visor, to timers; and ask you for things: say something "
                       "aloud, answer a question with your language model, look through the camera, move the "
                       "visor or turret, tell the time, remember values, fetch public web pages and APIs "
                       "through the Mac, start a conversation turn, and teach you new commands that you can "
                       "then call as tools. Use it whenever the wearer asks the badge (or the helmet, or "
                       "you) to do something new, automatic or repeated, e.g. 'pulse the side lights while "
                       "you think', 'show a clock on the badge', 'when I double-tap, open the visor', 'a "
                       "focus timer I can start by voice', 'a game on the badge'. For things Jarvis should do "
                       "at a time or when something happens (reminders, briefings), use standing_add "
                       "instead; to just show a timer, a number, a note or a list, badge_show (at once). reset = back to normal. It takes several seconds.",
        "parameters": {"type": "object", "properties": {
            "request": {"type": "string", "description": "the behaviour wanted, with every detail the wearer "
                                                         "gave; say 'Jarvis' for yourself and 'the wearer' "
                                                         "for the user, never 'you' or 'I'"},
            "reset": {"type": "boolean", "description": "true = remove the program, back to normal"},
            "allow": {"type": "array", "items": {"type": "string", "enum": PERMS},
                      "description": "what the program may use through Jarvis, only what the wearer's request "
                                     "needs: camera (look, pictures), move (visor, turret), internet (web pages "
                                     "and APIs), speak (Jarvis says its words), converse (it starts a "
                                     "conversation), commands (new voice commands). Screen, lights, sound, "
                                     "touch, head motion, timers, memory and questions to your language "
                                     "model need none"}},
            "required": ["request"]},
    },
    "badge_app": {
        "cap": "script",
        "description": "Run an app on the ear badge: a game or a bigger program with pictures, from the "
                       "Mac's app folder. action list: the apps there and which are on the badge; run: put "
                       "it on the badge (the first time takes a while; an update sends only what changed) "
                       "and start it; if it answers needs_permission, ask the wearer whether the app may "
                       "use those, and after their yes run it again; remove: delete it from the badge. To "
                       "stop an app, badge_program with reset.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "run", "remove"]},
            "name": {"type": "string", "description": "the app's name, as list gives it"}},
            "required": ["action"]},
    },
    "badge_permissions": {
        "cap": "script",
        "description": "What the ear badge's program or an app may do through Jarvis (camera, move, internet, "
                       "speak, converse, commands): list it, revoke some when the wearer says so, or grant some "
                       "when the wearer asks to (then ask them to confirm: their yes grants it).",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "grant", "revoke"]},
            "permissions": {"type": "array", "items": {"type": "string", "enum": PERMS}},
            "app": {"type": "string", "description": "an app's name; empty = the program the badge runs"}},
            "required": ["action"]},
    },
    "badge_show": {
        "cap": "script",
        "description": "Put something on the ear badge's round screen at once (no program needed): a card "
                       "(title and text), a countdown (it rings at the end, and can have Jarvis say something "
                       "then), a counter, a list, or a progress bar; kind clear takes it away. One at a time; a "
                       "tap on the screen closes it. Use it to show a timer, a number, a short note or a "
                       "checklist the wearer asks to see. The screen draws English and the 3500 common "
                       "Chinese characters: keep title, text and items short and common (a rare character "
                       "is refused: then say it with other words).",
        "parameters": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["card", "countdown", "counter", "list", "progress", "clear"]},
            "title": {"type": "string", "description": "a few words"},
            "text": {"type": "string", "description": "card: the text (short)"},
            "items": {"type": "array", "items": {"type": "string"}, "description": "list: up to 6 short lines"},
            "seconds": {"type": "number", "description": "countdown: how long"},
            "say_at_end": {"type": "string", "description": "countdown: what Jarvis says when it ends, in the "
                                                            "wearer's language (optional)"},
            "value": {"type": "number", "description": "counter / progress: the number"},
            "max": {"type": "number", "description": "progress: the whole (100 if not given)"},
            "color": {"type": "string", "enum": ["white", "red", "green", "blue", "yellow", "orange", "cyan",
                                                 "magenta", "purple", "pink", "gray"]},
            "for_seconds": {"type": "number", "description": "close it by itself after this long (optional)"}},
            "required": ["kind"]},
    },
    "badge_ask": {
        "cap": "script",
        "description": "Ask the wearer on the ear badge's screen and wait for the answers, then go on with "
                       "them: 1 to 4 questions, shown one at a time, each with 2 to 4 short options the wearer "
                       "taps (or several, with multi_select); they may also say a different answer instead. "
                       "Use it when you need the wearer's choice before you can go on (which one, how many, "
                       "what next). First say one short line such as 'Have a look at the badge' (do not read "
                       "the options out). It waits up to 3 minutes; the result has each answer ('picked' "
                       "options, or what they 'said'). Never use it for a permission: only a spoken yes grants "
                       "one. Same characters as badge_show; keep questions and options short.",
        "parameters": {"type": "object", "properties": {
            "questions": {"type": "array", "description": "1 to 4", "items": {"type": "object", "properties": {
                "question": {"type": "string", "description": "short, ends with a question mark"},
                "options": {"type": "array", "items": {"type": "string"}, "description": "2 to 4, a few words each"},
                "recommended": {"type": "string", "description": "the option you suggest (optional)"},
                "multi_select": {"type": "boolean", "description": "the wearer may pick several"}},
                "required": ["question", "options"]}}},
            "required": ["questions"]},
    },
    "status_get": {
        "cap": None, "local": True,
        "description": "Read the helmet status: battery, visor, which parts are online.",
        "parameters": {"type": "object", "properties": {}},
    },
    "time_now": {
        "cap": None, "local": True,
        "description": "Read the current date and time.",
        "parameters": {"type": "object", "properties": {}},
    },
    **standing.SPECS,               # standing_add / standing_list / standing_remove (standing.py)
}


def schemas(caps):
    out = []
    for name, s in SPECS.items():
        if s["cap"] and s["cap"] not in caps:
            continue
        out.append({"type": "function", "function": {
            "name": name, "description": s["description"], "parameters": s["parameters"]}})
    return out


def _check(name, args):
    props = SPECS[name]["parameters"]["properties"]
    for k in SPECS[name]["parameters"].get("required", []):
        if k not in args:
            raise ValueError(f"missing argument {k}")
    clean = {}
    for k, v in args.items():
        p = props.get(k)
        if p is None:
            continue
        if p["type"] == "boolean":
            if isinstance(v, str) and v.lower() in ("true", "false"):
                v = v.lower() == "true"
            if not isinstance(v, bool):
                raise ValueError(f"{k} must be true or false")
        if p["type"] == "number":
            v = float(v)
            if not math.isfinite(v):
                raise ValueError(f"{k} must be a finite number")
            if ("minimum" in p and v < p["minimum"]) or ("maximum" in p and v > p["maximum"]):
                raise ValueError(f"{k}={v} is outside {p.get('minimum')}..{p.get('maximum')}")
        if p["type"] == "array" and p.get("items", {}).get("type") == "object":
            if not isinstance(v, list):                # (its items: the tool checks them)
                raise ValueError(f"{k} must be a list")
        elif p["type"] == "array":
            if isinstance(v, str):                     # (models sometimes send one word for a list)
                v = [x.strip() for x in v.split(",") if x.strip()]
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise ValueError(f"{k} must be a list of words")
            bad = [x for x in v if "enum" in p.get("items", {}) and x not in p["items"]["enum"]]
            if bad:
                raise ValueError(f"{k}: {bad} are not among {p['items']['enum']}")
        if "enum" in p and v not in p["enum"]:
            raise ValueError(f"{k}={v} is not one of {p['enum']}")
        clean[k] = v
    return clean


def _parse(arguments):
    args = json.loads(arguments) if isinstance(arguments, str) and arguments.strip() else (arguments or {})
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    return args


async def _jarvis_side(session, name, args):
    """The tools Jarvis carries out itself (on the Mac), or None for one a helmet node does."""
    from . import badge_tools, scripts             # (they import tools' users: imported here, not at the top)
    if name in standing.SPECS:
        return standing.tool(session, name, args)
    if name == "badge_show":
        return await scripts.show(session, args)
    if name == "badge_ask":
        return await scripts.ask(session, args)
    if name == "badge_app":
        return await badge_tools.app_tool(session, args)
    if name == "badge_permissions":
        return await badge_tools.permissions_tool(session, args)
    if name == "badge_face_style":
        from . import faces
        return await faces.tool(session, args)
    if name == "badge_program":
        return await scripts.program(session, str(args["request"]), bool(args.get("reset")), args.get("allow") or ())
    return None


JARVIS_SIDE = {"badge_show", "badge_ask", "badge_app", "badge_permissions", "badge_program", "badge_face_style",
               *standing.SPECS}


async def execute(session, name, arguments):
    """Return the result handed back to the LLM (a dict). Errors are dicts too, so Jarvis can say them."""
    who, allowed = grants.origin.get()
    if who == "program" and not grants.tool_ok(name, allowed):
        return {"ok": False, "error": f"a conversation the badge program started may not use {name}"}
    if name.startswith("cmd_") and hasattr(session, "ctx"):        # a command of a badge's script
        from . import scripts
        try:
            args = _parse(arguments)
        except (ValueError, json.JSONDecodeError):
            args = {}
        return await scripts.invoke(session, name, args)
    if name not in SPECS:
        return {"ok": False, "error": f"no such tool: {name}"}
    spec = SPECS[name]
    if spec["cap"] and spec["cap"] not in session.caps:
        return {"ok": False, "error": "this part is not installed on the helmet"}
    try:
        args = _check(name, _parse(arguments))
    except (ValueError, TypeError, json.JSONDecodeError) as e:
        return {"ok": False, "error": str(e)}
    if name == "status_get":
        return {"ok": True, **session.state, "parts_online": sorted(session.caps)}
    if name == "time_now":
        return {"ok": True, "now": datetime.datetime.now().strftime("%Y-%m-%d %H:%M %A")}
    if name in JARVIS_SIDE:
        if not hasattr(session, "ctx"):
            return {"ok": False, "error": "not available here"}
        return await _jarvis_side(session, name, args)
    return await session.call(name, args)
