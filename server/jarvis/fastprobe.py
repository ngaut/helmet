"""Can Inkling 2 answer Jarvis well without writing its own reasoning first?

Inkling 2 opens its own messages and always writes a thinking message before answering, even at
reasoning effort none (Splash: "at none it still reasons, briefly"); a thinking budget cannot cap it,
since generation never starts inside a thinking block. That reasoning is most of a turn's time.

This probe gives the model a short thinking message of our own, already finished, so its first
token is the answer (or a tool call). It renders Jarvis's real prompt with Splash's /apply-template,
appends <|message_model|><|content_thinking|>THOUGHT<|end_message|>, and generates with the text
completions API, interleaving it with the normal chat request for comparison.

Text completions drop special tokens from the text, so a tool call comes back as
NAME{"name":NAME,"args":{...}} and a second thinking message, if the model writes one, as plain
text; the printed samples show that.

    python -m jarvis.fastprobe [--config config.toml] [--runs 5]
"""
import argparse
import asyncio
import json
import re
import time
from pathlib import Path

import aiohttp

from . import config, tools
from .check import _timed
from .turn import is_chinese, pick_thought, system_prompt

ROOT = Path(__file__).resolve().parents[2]
# Measured 2026-11-26 (4 runs x 8 cases): an empty thought makes the model write a thinking
# message of its own after it (no gain); "Reply directly." cut first output 522 -> 141 ms but twice
# said "Let me take a look." without calling look.
THOUGHTS = ["Reply directly.",
            "Short spoken reply; if the request needs a tool, call it first.",
            "Answer briefly, or call the tool the request needs."]
CALL = re.compile(r'([A-Za-z_][\w]*)\{"name":"\1","args":(\{.*?\})\}', re.S)
CAPS = {"visor", "face", "battery", "camera"}


def cases():
    def tool(name, check=lambda a: True):
        return lambda text, calls: bool(calls) and calls[0]["name"] == name and check(calls[0]["args"])

    def says(*words):
        return lambda text, calls: not calls and all(w in text.lower() for w in words)

    return [
        ("chat", "Is today a good day for a bike ride?", lambda t, c: not c and len(t) > 10),
        ("close visor", "Close the visor.", tool("visor_set", lambda a: a.get("open") is False)),
        ("open visor", "Open the visor, please.", tool("visor_set", lambda a: a.get("open") is True)),
        ("battery", "What's the battery level?", says("87")),
        ("time (zh)", "现在几点？", lambda t, c: not c and (":" in t or "点" in t)),
        ("face", "Look happy for me!", tool("badge_face")),
        ("chat (zh)", "给我讲一个很短的笑话。", lambda t, c: not c and len(t) > 5),
        ("look", "What am I holding right now?", tool("look")),
        ("look 2", "Describe what's in front of me.", tool("look")),
        ("face 2", "Make an angry face.", tool("badge_face", lambda a: a.get("mood") == "angry")),
    ]


def parse(text):
    calls = []
    for m in CALL.finditer(text):
        try:
            args = json.loads(m.group(2))
        except json.JSONDecodeError:
            args = {}
        calls.append({"name": m.group(1), "args": args if isinstance(args, dict) else {}})
    first = CALL.search(text)
    return (text[:first.start()] if first else text).strip(), calls


async def fast(http, base, model, prompt_ids, max_tokens, temperature):
    """Streamed text completion: (ms to the first text, the text)."""
    body = {"model": model, "prompt": prompt_ids, "max_tokens": max_tokens, "temperature": temperature,
            "stream": True}
    t0, first, out = time.monotonic(), None, []
    async with http.post(base + "/v1/completions", json=body, timeout=aiohttp.ClientTimeout(total=120)) as r:
        if r.status != 200:
            raise RuntimeError(f"completions HTTP {r.status}: {(await r.text())[:200]}")
        async for raw in r.content:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            try:
                piece = (json.loads(line[5:]).get("choices") or [{}])[0].get("text") or ""
            except (json.JSONDecodeError, AttributeError, IndexError):
                continue
            if piece.strip() and first is None:
                first = (time.monotonic() - t0) * 1000
            out.append(piece)
    return first or float("nan"), "".join(out), (time.monotonic() - t0) * 1000


async def main(cfg, runs):
    c = cfg["llm"]
    base = c["url"].rsplit("/v1", 1)[0]
    status = "Live status (mention it only when asked): battery 87%; visor closed; local time " \
             + time.strftime("%H:%M, %A %d %B %Y") + "."
    schemas = [t for t in tools.schemas(CAPS | {"camera"}) if t["function"]["name"] not in ("status_get", "time_now")]
    med = lambda xs: sorted(xs)[len(xs) // 2]
    labels = ["chat API, own reasoning"] + [f"own thought {t!r}" for t in THOUGHTS]
    stats = {lab: {"first": [], "done": [], "good": 0, "n": 0, "bad": []} for lab in labels}
    samples = {lab: [] for lab in labels}
    async with aiohttp.ClientSession() as http:
        for name, user, ok in cases():
            messages = [{"role": "system", "content": system_prompt(cfg, CAPS)},
                        {"role": "system", "content": status}, {"role": "user", "content": user}]
            chat_body = {"model": c["model"], "stream": True, "max_tokens": c["max_tokens"],
                         "temperature": c["temperature"], "messages": messages, "tools": schemas}
            chat_body.update(c.get("extra") or {})
            async with http.post(base + "/apply-template",
                                 json={"model": c["model"], "messages": messages, "tools": schemas,
                                       **(c.get("extra") or {})}) as r:
                if r.status != 200:
                    print(f"apply-template HTTP {r.status}: {(await r.text())[:200]}")
                    return False
                prompt = (await r.json())["prompt"]
            ids = {}
            for t in THOUGHTS:
                text = prompt + "<|message_model|><|content_thinking|>" + t + "<|end_message|>"
                async with http.post(base + "/tokenize", json={"content": text}) as r:
                    ids[t] = (await r.json())["tokens"]
            for i in range(runs + 1):
                for lab in labels:
                    if lab == labels[0]:
                        first, text, calls, _ = await _timed(http, c, chat_body)
                        done = _timed.last.get("done", float("nan"))
                        calls = [{"name": k["name"], "args": json.loads(k["arguments"] or "{}")} for k in calls]
                    else:
                        t = THOUGHTS[labels.index(lab) - 1]
                        first, raw, done = await fast(http, base, c["model"], ids[t], 400, c["temperature"])
                        text, calls = parse(raw)
                    if i == 0:
                        continue          # warm-up
                    s = stats[lab]
                    s["n"] += 1
                    s["first"].append(first)
                    s["done"].append(done)
                    if ok(text, calls):
                        s["good"] += 1
                    else:
                        s["bad"].append(f"{name}: {calls[0]['name'] + json.dumps(calls[0]['args']) if calls else text[:70]!r}")
                    if i == 1:
                        shown = f"{calls[0]['name']}{json.dumps(calls[0]['args'])}" if calls else text[:90]
                        samples[lab].append(f"{name:<13} {shown!r}")
    print(f"\nreply without the model's own reasoning (1 warm-up + {runs} runs per case, median)")
    for lab in labels:
        s = stats[lab]
        print(f"   {lab:<24}: first output {med(s['first']):5.0f} ms, worst {max(s['first']):5.0f}; "
              f"done {med(s['done']):5.0f} ms; correct {s['good']}/{s['n']}")
        for b in s["bad"][:5]:
            print(f"        wrong: {b}")
    print("\nsamples (first run of each case):")
    for lab in labels:
        print(f"   {lab}:")
        for line in samples[lab]:
            print(f"      {line}")
    return True



# ---- multi-turn: does the model add reasoning of its own after our thought later in a conversation?
MULTI_TURNS = [
    ("Hi, introduce yourself.", None),
    ("What's the battery level?", None),
    ("现在几点？", None),
    ("Make a happy face.", "badge_face"),
    ("给我讲一个很短的笑话。", None),
    ("Tell me one fun fact about owls.", None),
    ("电池还剩多少？", None),
    ("Open the visor, please.", "visor_set"),
    ("今天星期几？", None),
    ("And what's the date today?", None),
    ("谢谢！", None),
    ("What am I holding?", "look"),
]
# 2026-11-26, 2 conversations each: "Answer briefly, or call the tool the request needs." and "No more
# thinking needed: ..." let the model add reasoning of its own in about half the later turns (up to
# 183 chars, ~0.4 s); "Thought done. Reply in one or two short spoken sentences, or call the needed
# tool." in 2 of 14. All chose tools right (48/48).
# (English thought, Chinese thought). History sends each thought back as the reply's reasoning and
# leaves out reasoning the model added, as turn.py does.
EN_THOUGHT = "Thought done. Reply in one or two short spoken sentences, or call the needed tool."
# 2026-11-26, 3 conversations of 11 turns each: the English thought for Chinese questions too let
# the model reason in 12/30 later turns (10/15 Chinese); with the Chinese thought below, 2/30 (0/15).
MULTI_THOUGHTS = [
    (EN_THOUGHT, "想好了。用一两句简短的口语回答，或调用需要的工具。"),
    ("Thought done. Reply in English, in one or two short spoken sentences, or call the needed tool.",
     "想好了。用一两句简短的口语回答，或调用需要的工具。"),
    ("Thought done. Reply in English, in one or two short spoken sentences, or call the needed tool.",
     "想好了。用中文、一两句简短的口语回答，或调用需要的工具。"),
]


async def multi(cfg, convs=3):
    from .backends import LLM
    c = cfg["llm"]
    schemas = [t for t in tools.schemas(CAPS) if t["function"]["name"] not in ("status_get", "time_now")]
    sysmsg = {"role": "system", "content": system_prompt(cfg, CAPS)}
    med = lambda xs: sorted(xs)[len(xs) // 2]
    print(f"\nmulti-turn ({len(MULTI_TURNS)} turns x {convs} conversations per thought)")
    async with aiohttp.ClientSession() as http:
        for pair in MULTI_THOUGHTS:
            llm = LLM({**c, "thought": pair[0], "thought_zh": pair[1]}, http)
            firsts, reasons, later_reasons, good, n, prefill, zh, wrong_lang = [], [], [], 0, 0, [], [], 0
            for conv in range(convs):
                history = []
                for i, (user, want) in enumerate(MULTI_TURNS):
                    status = {"role": "system", "content": "Live status (mention it only when asked): battery 87%; "
                              "visor closed; local time " + time.strftime("%H:%M, %A %d %B %Y") + "."}
                    msgs = [sysmsg] + history + [status, {"role": "user", "content": user}]
                    st, t0, first = {}, time.monotonic(), []
                    thought = pick_thought(llm.c, user)
                    text, calls = await llm.stream(msgs, schemas, lambda p: first or first.append(time.monotonic()), st,
                                                   thought)
                    ms = ((first[0] if first else time.monotonic()) - t0) * 1000
                    tm = st.get("timings") or {}
                    firsts.append(ms)
                    reasons.append(st.get("reasoning_chars", 0))
                    if i:
                        later_reasons.append(st.get("reasoning_chars", 0))
                    if any("\u4e00" <= ch <= "\u9fff" for ch in user):
                        zh.append(st.get("reasoning_chars", 0))
                    if tm.get("prompt_n") is not None and tm.get("cache_n") is not None:
                        prefill.append(tm["prompt_n"] - tm["cache_n"])
                    n += 1
                    got = calls[0]["name"] if calls else None
                    if not calls and text.strip() and is_chinese(text) != is_chinese(user):
                        wrong_lang += 1
                    good += (got == want)
                    msg = {"role": "assistant", "content": text, "reasoning_content": thought}
                    new = [status, {"role": "user", "content": user}]
                    if calls:
                        msg["tool_calls"] = [{"id": k["id"], "type": "function",
                                              "function": {"name": k["name"], "arguments": k["arguments"] or "{}"}}
                                             for k in calls]
                        new += [msg] + [{"role": "tool", "tool_call_id": k["id"], "content": "{\"ok\": true}"}
                                        for k in calls]
                    else:
                        new.append(msg)
                    history += new
                    if conv == 0:
                        print(f"   [{i}] {user[:28]:<30} {ms:5.0f} ms  reasoning {st.get('reasoning_chars', 0):3d}  "
                              f"prefill {tm.get('prompt_n', 0) - (tm.get('cache_n') or 0):4d}  "
                              f"{(got + ' ' + calls[0]['arguments']) if calls else text[:50]!r}")
            print(f"   thoughts {pair!r}:\n      first output median {med(firsts):.0f} ms; reasoning median "
                  f"{med(reasons)} chars (later turns {med(later_reasons)}, max {max(later_reasons)}); "
                  f"tool choice right {good}/{n}; prefill median {med(prefill) if prefill else '?'} tokens\n"
                  f"      turns that reasoned: {sum(1 for r in later_reasons if r)}/{len(later_reasons)} later turns, "
                  f"{sum(1 for r in zh if r)}/{len(zh)} Chinese turns; replies in the wrong language: {wrong_lang}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--multi", action="store_true", help="multi-turn conversations instead")
    a = ap.parse_args()
    if a.multi:
        raise SystemExit(asyncio.run(multi(config.load(a.config))) or 0)
    raise SystemExit(0 if asyncio.run(main(config.load(a.config), a.runs)) else 1)
