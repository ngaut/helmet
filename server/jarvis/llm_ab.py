"""Compare two LLM servers on what Jarvis asks of them:  python -m jarvis.llm_ab --b-url URL --b-model NAME
A is the [llm] of config.toml (what Jarvis uses); B is the candidate. Both get identical requests,
built the way Jarvis builds them, A and B alternating case by case:

1. Turns (Jarvis's real system prompt, live status note, tools and finished thought; config extra):
   English and Chinese commands that must become the right tool call (visor, turret, face, look),
   questions answered from the status note, small talk, and a camera picture to read. Scored per run;
   time to the first answer text or tool call, and to the end.
2. Vision (the look tool's prompt): the 20 pictures of the simulator's random rooms
   (testdata/vision_rooms, tests/make_vision_rooms.py), scored like the simulator's vision check:
   the kind of thing, its colour, a sign's words.
3. Thinking on (no finished thought, reasoning effort high, 4096-token cap): everyday questions,
   arithmetic and a small debugging task. How much each model thinks, how often it hits the cap,
   whether the answer is right.
Writes a summary to stdout and every answer to --out (JSON)."""
import argparse
import asyncio
import base64
import json
import re
import statistics
import time
from pathlib import Path

import aiohttp

from . import config, tools
from .backends import late_system
from .camera import test_picture
from .turn import VISION_PROMPT, _AIM_EN, _AIM_ZH, pick_thought, promises_to_look, system_prompt, wants_eyes

ROOT = Path(__file__).resolve().parents[2]
ROOMS = Path(__file__).resolve().parent / "testdata" / "vision_rooms"
CAPS = {"visor", "face", "battery", "camera", "turret"}


THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.S)


async def ask(http, url, body):
    """One streamed request: dict with first_ms, done_ms, text, calls, reasoning (chars), finish, and
    error if it failed (then it scores as wrong). Reasoning written inline as <think>...</think> is
    taken out of the text, as Jarvis does."""
    try:
        return await _ask(http, url, body)
    except Exception as e:                      # a model that cannot take a request scores it as wrong
        return {"first_ms": None, "done_ms": 0, "text": "", "calls": [], "reasoning": 0, "finish": None,
                "error": str(e)[:300]}


async def _ask(http, url, body):
    t0, first, text, reason, calls, finish = time.monotonic(), None, [], 0, {}, None
    async with http.post(url + "/chat/completions", json=body, timeout=aiohttp.ClientTimeout(total=300)) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:200]}")
        async for raw in r.content:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            try:
                ch = (json.loads(line[5:]).get("choices") or [{}])[0]
            except (json.JSONDecodeError, IndexError, AttributeError):
                continue
            finish = ch.get("finish_reason") or finish
            d = ch.get("delta") or {}
            reason += len(d.get("reasoning_content") or d.get("reasoning") or "")
            if d.get("content") or d.get("tool_calls"):
                first = first or (time.monotonic() - t0) * 1000
            text.append(d.get("content") or "")
            for tc in d.get("tool_calls") or []:
                slot = calls.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                fn = tc.get("function") or {}
                slot["name"] += fn.get("name") or ""
                slot["arguments"] += fn.get("arguments") or ""
    full = "".join(text)
    inline = sum(len(m.group(0)) for m in THINK_RE.finditer(full))
    return {"first_ms": round(first) if first else None, "done_ms": round((time.monotonic() - t0) * 1000),
            "text": THINK_RE.sub("", full).strip(), "reasoning_inline": inline, "calls": [calls[i] for i in sorted(calls)], "reasoning": reason, "finish": finish}


def args_of(call):
    try:
        a = json.loads(call["arguments"] or "{}")
        return a if isinstance(a, dict) else {}
    except json.JSONDecodeError:
        return {}


def tool(name, check=lambda a: True):
    return lambda r: bool(r["calls"]) and r["calls"][0]["name"] == name and check(args_of(r["calls"][0]))


def says(*words, zh=False):
    def ok(r):
        t = r["text"].lower()
        return not r["calls"] and all(w.lower() in t for w in words) and (not zh or re.search(r"[\u4e00-\u9fff]", t))
    return ok


def chat(zh=False):
    """Small talk: an answer in the right language, not just a promise to look (turn.py would then
    look for it, which is slower: such a reply counts as wrong here)."""
    return lambda r: (not r["calls"] and len(r["text"].strip()) > 5 and not promises_to_look(r["text"])
                      and (not zh or re.search(r"[\u4e00-\u9fff]", r["text"])))


def sees():
    """A question that needs eyes, judged as Jarvis handles it: with the picture Jarvis attached
    (wants_eyes), the answer must come from it; without, the model must look, or turn the turret,
    after which Jarvis looks (turn.py)."""
    def ok(r):
        if r.get("eyes"):
            t = r["text"].lower()
            return not r["calls"] and any(w in t for w in ("42", "red", "square", "circle", "红", "方", "圆", "helmet"))
        return bool(r["calls"]) and r["calls"][0]["name"] in ("look", "turret_aim", "turret_home")
    return ok


def near(v, want, tol):
    try:
        return abs(float(v) - want) <= tol
    except (TypeError, ValueError):
        return False


PICTURE = "data:image/jpeg;base64," + base64.b64encode(test_picture()).decode()
TURNS = [
    ("chat", "Is today a good day for a bike ride?", chat()),
    ("close visor", "Close the visor.", tool("visor_set", lambda a: a.get("open") is False)),
    ("open visor", "Open the visor, please.", tool("visor_set", lambda a: a.get("open") is True)),
    ("battery", "What's the battery level?", says("87")),
    ("turret left 40", "Turn the turret 40 degrees to the left.",
     tool("turret_aim", lambda a: near(a.get("yaw"), -40, 1) and near(a.get("pitch", 0), 0, 5))),
    ("turret home", "Point the turret straight ahead again.", tool("turret_home")),
    ("look", "What's in front of me?", sees()),
    ("face", "Make your badge face look happy.", tool("badge_face", lambda a: a.get("mood") == "happy")),
    ("picture", ("What number is written here, and what colour is the square?", PICTURE), says("42", "red")),
    ("chat (zh)", "今天适合骑车吗？", chat(zh=True)),
    ("close visor (zh)", "把面罩合上。", tool("visor_set", lambda a: a.get("open") is False)),
    ("open visor (zh)", "打开面罩。", tool("visor_set", lambda a: a.get("open") is True)),
    ("battery (zh)", "电量还剩多少？", lambda r: not r["calls"] and ("87" in r["text"] or "八十七" in r["text"])),
    ("time (zh)", "现在几点？", lambda r: not r["calls"] and ("点" in r["text"] or ":" in r["text"])),
    ("turret right 30 (zh)", "炮塔向右转三十度。",
     tool("turret_aim", lambda a: near(a.get("yaw"), 30, 1) and near(a.get("pitch", 0), 0, 5))),
    ("look (zh)", "我前面有什么？", sees()),
    ("picture (zh)", ("图里写的数字是多少？方块是什么颜色？", PICTURE), says("42", "红", zh=True)),
    # Chinese after English turns: the reply must still be Chinese (Prime answered in English
    # until thought_zh said 用中文回答)
    ("zh after en", {"history": [("What's the battery level?", "Battery's at 87%."),
                                 ("Close the visor.", "Closing the visor.")], "text": "今天适合骑车吗？"}, chat(zh=True)),
]

THINKING = [
    ("sky", "Why is the sky blue? Two sentences.", lambda t: "scatter" in t.lower()),
    ("sky (zh)", "天空为什么是蓝色的？两句话。", lambda t: "散射" in t),
    ("trains", "A train leaves at 9:40 and the trip takes 2 hours 35 minutes. When does it arrive?",
     lambda t: "12:15" in t or "12.15" in t),
    ("eggs", "I had 3 dozen eggs, used 17 and broke 4. How many are left?", lambda t: re.search(r"\b15\b", t)),
    ("debug", "This Python function should return the largest number in a list but sometimes returns the wrong "
              "value. Find the bug and give the fixed function.\n\ndef largest(xs):\n    m = 0\n    for x in xs:\n"
              "        if x > m:\n            m = x\n    return m",
     lambda t: re.search(r"m\s*=\s*xs\[0\]|float\(['\"]-inf|max\(", t) is not None),
    ("plan", "I have 20 minutes before a video call. Suggest how to use them, briefly.", lambda t: len(t) > 40),
]

KIND = {"mug": r"\b(mug|cup)s?\b", "book": r"\b(book|notebook|binder)s?\b", "bottle": r"\bbottles?\b",
        "ball": r"\b(ball|sphere)s?\b", "box": r"\b(box|cube|block|crate)(es|s)?\b", "cone": r"\bcones?\b",
        "plant": r"\b(plant|bush|shrub|leaves|flowers?|pot)\b", "lamp": r"\b(lamp|lampshade|lamp shade)s?\b",
        "sign": r"\b(sign|card|text)\b"}
COLOR = {"red": r"\b(red|crimson|scarlet)\b", "blue": r"\b(blue|navy)\b", "green": r"\bgreen\b",
         "yellow": r"\b(yellow|gold(en)?)\b", "orange": r"\borange\b", "purple": r"\b(purple|violet|magenta|lilac)\b",
         "white": r"\b(white|cream|off-white)\b", "black": r"\b(black|dark)\b"}


def norm(s):
    return re.sub(r"[^A-Z0-9]+", " ", str(s).upper()).strip()


def score_room(item, reply):
    """As sim_web/eval.js score()."""
    r = reply.lower()
    if item["kind"] == "sign":
        ok = norm(item["text"]) in norm(reply)
        return {"kind": ok, "color": None, "text": ok}
    color = None if item["kind"] in ("cone", "plant") else bool(re.search(COLOR[item["color"]], r))
    return {"kind": bool(re.search(KIND[item["kind"]], r)), "color": color, "text": None}


class Side:
    """One server. extra: request fields of its own (merged over [llm] extra; chat_template_kwargs
    merged key by key); thought: whether it gets Jarvis's finished thought (Inkling's template)."""
    def __init__(self, label, url, model, extra=None, thought=True, late_system=""):
        self.label, self.url, self.model = label, url.rstrip("/"), model
        self.extra, self.thought, self.late_system = dict(extra or {}), thought, late_system
        self.rows = []


def _extra(c, side, body, skip=()):
    body.update({k: v for k, v in (c.get("extra") or {}).items() if k not in skip})
    for k, v in side.extra.items():
        if k == "chat_template_kwargs":
            body[k] = {**(body.get(k) or {}), **v}
        elif k not in skip:
            body[k] = v


def turn_body(cfg, side, user):
    c = cfg["llm"]
    status = ("Live status (mention it only when asked): battery 87%; visor closed; turret straight ahead; local time "
              + time.strftime("%H:%M, %A %d %B %Y") + " (" + time.strftime("%-I:%M %p").lower() + ").")
    history = []
    if isinstance(user, dict):
        for q, a in user["history"]:
            history += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        user = user["text"]
    text = user if isinstance(user, str) else user[0]
    if isinstance(user, str) and wants_eyes(text) and not (_AIM_EN.search(text) or _AIM_ZH.search(text)):
        user = (text, PICTURE)                  # Jarvis takes a picture first for such questions
    msgs = [{"role": "system", "content": system_prompt(cfg, CAPS)}] + history + [{"role": "system", "content": status}]
    if not isinstance(user, str):              # a picture goes before the words, as turn.py sends it
        msgs.append({"role": "user", "content": [{"type": "text", "text": "(camera, just now)"},
                                                 {"type": "image_url", "image_url": {"url": user[1]}}]})
    msgs.append({"role": "user", "content": text})
    body = {"model": side.model, "stream": True, "max_tokens": c["max_tokens"], "temperature": c["temperature"],
            "messages": msgs, "tools": [t for t in tools.schemas(CAPS) if t["function"]["name"] not in ("status_get", "time_now")]}
    _extra(c, side, body)
    body["messages"] = late_system(body["messages"], side.late_system or c.get("late_system"))
    thought = pick_thought(c, text) if side.thought else ""
    if thought:
        body["chat_template_kwargs"] = {**(body.get("chat_template_kwargs") or {}), "jarvis_thought": thought}
    return body


def vision_body(cfg, side, item, jpg):
    c = cfg["llm"]
    where = ("It is the camera on the helmet's crown turret; it sees where the turret points. It points "
             "straight ahead; the picture is about 55 degrees wide, its left and right are the wearer's left and right.")
    url = "data:image/jpeg;base64," + base64.b64encode(jpg).decode()
    body = {"model": side.model, "stream": True, "max_tokens": c["max_tokens"], "temperature": c["temperature"],
            "messages": [{"role": "system", "content": VISION_PROMPT.format(name=cfg["jarvis"]["name"], where=where)},
                         {"role": "user", "content": [
                             {"type": "text", "text": f'The user said: "{item["question"]}"\nWhat to look for: {item["question"]}'},
                             {"type": "image_url", "image_url": {"url": url}}]}]}
    _extra(c, side, body)
    return body


def think_body(cfg, side, prompt):
    c = cfg["llm"]
    body = {"model": side.model, "stream": True, "max_tokens": 4096, "temperature": c["temperature"],
            "messages": [{"role": "user", "content": prompt}]}
    body.update({k: v for k, v in (c.get("extra") or {}).items() if k != "reasoning_effort"})
    body["reasoning_effort"] = "high"
    if side.extra.get("chat_template_kwargs", {}).get("enable_thinking") is False:
        body["chat_template_kwargs"] = {"enable_thinking": True}      # (thinking on, for this part)
    return body


async def run(cfg, sides, runs, think_runs, out, parts=("turns", "vision", "thinking")):
    med = lambda xs: statistics.median(xs) if xs else float("nan")
    log = []
    async with aiohttp.ClientSession() as http:
        for s in sides:                                   # warm up (and fail early if a server is down)
            r = await ask(http, s.url, turn_body(cfg, s, "Hello."))
            if r.get("error"):
                raise SystemExit(f"{s.label} ({s.url}) does not answer: {r['error']}")

        if "turns" in parts:
            print(f"\n1. Turns, {runs} runs each (Jarvis's prompt, tools and finished thought; extra {cfg['llm'].get('extra')})")
            print(f"   {'case':<22}" + "".join(f"{s.label:>26}" for s in sides))
            totals = {s.label: [0, 0, []] for s in sides}
            for name, user, ok in TURNS:
                res = {s.label: [] for s in sides}
                for _ in range(runs):
                    for s in sides:
                        r = await ask(http, s.url, turn_body(cfg, s, user))
                        r["eyes"] = isinstance(user, str) and wants_eyes(user) and not (_AIM_EN.search(user) or _AIM_ZH.search(user))
                        r["ok"] = bool(ok(r))
                        res[s.label].append(r)
                        log.append({"part": "turn", "case": name, "side": s.label, **r})
                cells = []
                for s in sides:
                    rs = res[s.label]
                    good = sum(r["ok"] for r in rs)
                    firsts = [r["first_ms"] for r in rs if r["first_ms"]]
                    totals[s.label][0] += good
                    totals[s.label][1] += len(rs)
                    totals[s.label][2] += firsts
                    cells.append(f"{good}/{len(rs)} ok, {med(firsts):5.0f} ms")
                print(f"   {name:<22}" + "".join(f"{c:>26}" for c in cells))
                for s in sides:
                    for r in res[s.label]:
                        if not r["ok"]:
                            got = r.get("error") or ((r["calls"][0]["name"] + r["calls"][0]["arguments"]) if r["calls"]
                                                     else r["text"][:70])
                            print(f"        {s.label} wrong: {got!r}")
                            break
            print("   " + "-" * 22 + "".join(f"{'':>26}" for _ in sides))
            print(f"   {'all':<22}" + "".join(
                f"{f'{t[0]}/{t[1]} ok, {med(t[2]):5.0f} ms':>26}" for t in totals.values()))

        if "vision" in parts:
            index = json.loads((ROOMS / "index.json").read_text())
            print(f"\n2. Vision: {len(index)} pictures of the simulator's rooms (the look prompt)")
            vis = {s.label: [] for s in sides}
            for item in index:
                jpg = (ROOMS / item["file"]).read_bytes()
                for s in sides:
                    r = await ask(http, s.url, vision_body(cfg, s, item, jpg))
                    r["score"] = score_room(item, r["text"])
                    vis[s.label].append(r)
                    log.append({"part": "vision", "file": item["file"], "side": s.label, **r})
            for s in sides:
                rs = vis[s.label]
                rate = lambda k: [r["score"][k] for r in rs if r["score"][k] is not None]
                k, c_, t = rate("kind"), rate("color"), rate("text")
                print(f"   {s.label:<10} kind {sum(k)}/{len(k)}, colour {sum(c_)}/{len(c_)}, sign text {sum(t)}/{len(t)}; "
                      f"first text {med([r['first_ms'] for r in rs if r['first_ms']]):.0f} ms, "
                      f"done {med([r['done_ms'] for r in rs]):.0f} ms median")

        if "thinking" in parts:
            print(f"\n3. Thinking on (effort high, no finished thought, cap 4096 tokens), {think_runs} runs each")
            print(f"   {'case':<10}" + "".join(f"{s.label:>40}" for s in sides))
            tt = {s.label: [0, 0, 0, [], []] for s in sides}
            for name, prompt, ok in THINKING:
                cells = []
                res = {s.label: [] for s in sides}
                for _ in range(think_runs):
                    for s in sides:
                        r = await ask(http, s.url, think_body(cfg, s, prompt))
                        r["ok"] = bool(ok(r["text"])) and r["finish"] != "length"
                        r["reasoning"] += r.get("reasoning_inline", 0)
                        res[s.label].append(r)
                        log.append({"part": "thinking", "case": name, "side": s.label, **r})
                for s in sides:
                    rs = res[s.label]
                    good, cut = sum(r["ok"] for r in rs), sum(r["finish"] == "length" for r in rs)
                    t = tt[s.label]
                    t[0] += good
                    t[1] += len(rs)
                    t[2] += cut
                    t[3] += [r["reasoning"] for r in rs]
                    t[4] += [r["done_ms"] for r in rs]
                    cells.append(f"{good}/{len(rs)} ok, cut {cut}, think {med([r['reasoning'] for r in rs]):5.0f} ch, "
                                 f"{med([r['done_ms'] for r in rs]) / 1000:4.1f} s")
                print(f"   {name:<10}" + "".join(f"{c:>40}" for c in cells))
            for s in sides:
                t = tt[s.label]
                print(f"   {s.label:<10} all: {t[0]}/{t[1]} right, {t[2]} cut off at the cap; thinking "
                      f"{med(t[3]):.0f} chars median, {max(t[3]) if t[3] else 0} most; {med(t[4]) / 1000:.1f} s median")

    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps({"sides": [vars(s) | {"rows": None} for s in sides], "answers": log},
                                    ensure_ascii=False, indent=1))
    print(f"\nEvery answer: {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--b-url", required=True)
    ap.add_argument("--b-model", required=True)
    ap.add_argument("--b-label", default="B")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--think-runs", type=int, default=3)
    ap.add_argument("--out", default=str(ROOT / "logs" / "llm_ab.json"))
    ap.add_argument("--parts", default="turns,vision,thinking", help="any of turns, vision, thinking")
    ap.add_argument("--b-extra", default="{}", help="B's own request fields, JSON (e.g. Qwen's "
                    '{"chat_template_kwargs": {"enable_thinking": false}})')
    ap.add_argument("--b-no-thought", action="store_true", help="B does not get Inkling's finished thought")
    ap.add_argument("--b-late-system", default="", help='"user": B gets the status note as a user message (Qwen3.5)')
    a = ap.parse_args()
    cfg = config.load(a.config)
    sides = [Side("A", cfg["llm"]["url"], cfg["llm"]["model"]),
             Side(a.b_label, a.b_url, a.b_model, json.loads(a.b_extra), not a.b_no_thought, a.b_late_system)]
    print(f"A = {sides[0].model} at {sides[0].url} (Jarvis's)\n{a.b_label} = {a.b_model} at {a.b_url}")
    asyncio.run(run(cfg, sides, a.runs, a.think_runs, a.out, a.parts.split(",")))
