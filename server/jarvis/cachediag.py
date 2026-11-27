"""Where does Jarvis's next prompt stop matching the previous one? (Splash resumes a conversation
from its cache only up to the first token that differs.)

Builds a two-turn conversation the way turn.py does (system prompt, status note, question, the
model's reply as returned, a local visor turn, the next status note and question), renders both
prompts with Splash's /apply-template, tokenizes them, and prints where they first differ.

    python -m jarvis.cachediag [--config config.toml]
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

import aiohttp

from . import config, tools
from .turn import STATUS_TOOLS, system_prompt

ROOT = Path(__file__).resolve().parents[2]
CAPS = {"visor", "face", "battery", "camera"}


async def render(http, base, model, messages, tool_list, extra):
    body = {"model": model, "messages": messages, "tools": tool_list, **extra}
    async with http.post(base + "/apply-template", json=body) as r:
        if r.status != 200:
            raise RuntimeError(f"apply-template {r.status}: {(await r.text())[:300]}")
        prompt = (await r.json())["prompt"]
    async with http.post(base + "/tokenize", json={"content": prompt}) as r:
        return prompt, (await r.json())["tokens"]


async def ask(http, c, messages, tool_list, extra, stream=False):
    body = {"model": c["model"], "messages": messages, "tools": tool_list, "max_tokens": 400,
            "temperature": c["temperature"], **extra}
    if not stream:
        async with http.post(c["url"] + "/chat/completions", json=body) as r:
            d = await r.json()
        return d["choices"][0]["message"], d.get("usage", {}), d.get("timings", {})
    from .backends import LLM
    llm = LLM({**c, "max_tokens": 400}, http)
    st = {}
    text, calls = await llm.stream(messages, tool_list, lambda piece: None, st)
    msg = {"content": text}
    if st.get("reasoning"):
        msg["reasoning_content"] = st["reasoning"]
    tm = st.get("timings") or {}
    return msg, {"prompt_tokens": tm.get("prompt_n"), "cached": tm.get("cache_n")}, tm


def show(label, p1, t1, p2, t2):
    n = next((i for i, (a, b) in enumerate(zip(t1, t2)) if a != b), min(len(t1), len(t2)))
    print(f"   {label}: first prompt {len(t1)} tokens, next {len(t2)}; identical for {n} tokens")
    # the text around the first difference, by characters
    k = next((i for i, (a, b) in enumerate(zip(p1, p2)) if a != b), min(len(p1), len(p2)))
    print(f"      first differing character at {k} of {len(p1)}:")
    print(f"      first: {p1[max(0, k - 120):k + 80]!r}")
    print(f"      next : {p2[max(0, k - 120):k + 80]!r}")


async def main(cfg):
    c = cfg["llm"]
    base = c["url"].rsplit("/v1", 1)[0]
    tool_list = [t for t in tools.schemas(CAPS) if t["function"]["name"] not in STATUS_TOOLS]
    sysmsg = {"role": "system", "content": system_prompt(cfg, CAPS)}
    stamp = time.strftime("%H:%M, %A %d %B %Y")
    s1 = {"role": "system", "content": f"Live status (mention it only when asked): battery 87%; visor closed; local time {stamp}."}
    u1 = {"role": "user", "content": "Hi, introduce yourself."}
    async with aiohttp.ClientSession() as http:
        for label, extra, wait, stream in (("config as is", c.get("extra") or {}, 0, False),
                                           ("config as is, next question 15 s later", c.get("extra") or {}, 15, False),
                                           ("config as is, streamed like Jarvis", c.get("extra") or {}, 15, True)):
            first = [sysmsg, s1, u1]
            msg, usage, tm = await ask(http, c, first, tool_list, extra, stream)
            reply = {"role": "assistant", "content": msg.get("content") or ""}
            if msg.get("reasoning_content"):
                reply["reasoning_content"] = msg["reasoning_content"]
            print(f"\n== {label}: reply {reply['content'][:60]!r}, reasoning {len(msg.get('reasoning_content') or '')} chars")
            print(f"   usage {json.dumps(usage)[:300]}")
            local = [{"role": "user", "content": "Close the visor."},
                     {"role": "assistant", "content": "Closing the visor.", "tool_calls": [
                         {"id": "local_0", "type": "function", "function": {"name": "visor_set", "arguments": "{\"open\": false}"}}]},
                     {"role": "tool", "tool_call_id": "local_0", "content": "{\"ok\": true}"}]
            s2 = {"role": "system", "content": s1["content"]}
            nxt = [sysmsg, s1, u1, reply, s2] + local + [s2, {"role": "user", "content": "What's the battery level?"}]
            p1, t1 = await render(http, base, c["model"], first, tool_list, extra)
            p2, t2 = await render(http, base, c["model"], nxt, tool_list, extra)
            show("prompts", p1, t1, p2, t2)
            await asyncio.sleep(wait)
            _, usage2, tm2 = await ask(http, c, nxt, tool_list, extra, stream)
            print(f"   next request: prompt {tm2.get('prompt_n')}, cached {tm2.get('cache_n')}; usage {json.dumps(usage2)[:300]}")
    return True


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    a = ap.parse_args()
    raise SystemExit(0 if asyncio.run(main(config.load(a.config))) else 1)
