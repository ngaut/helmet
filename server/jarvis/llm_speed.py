"""How fast is Jarvis's LLM server?  python -m jarvis.llm_speed --label NAME [--runs 5]
                                    python -m jarvis.llm_speed --compare A.json B.json ...

Measures the [llm] of config.toml (what Jarvis uses), on Jarvis's own requests, to compare server
versions and options (logs/llm_speed_<label>.json; --compare prints them side by side):

1. Turns: the A/B test's English and Chinese turns (llm_ab.TURNS: Jarvis's prompt, tools, status note
   and finished thought), with the server's prompt cache as Jarvis has it: time to the first answer
   text or tool call (what the wearer waits for) and to the end. Answers are scored too, so a faster
   server that answers worse shows.
2. Cold prefill: the same prompt with a nonce in front, so nothing is cached (as after a restart or
   a long gap): Jarvis's prompt (~1.4K tokens) and a long conversation (~8K tokens).
3. Decode: a ~250-word answer, tokens per second after the first (reasoning tokens count too).
4. Vision: room pictures with the look prompt (the picture's prefill is most of it).
"""
import argparse
import asyncio
import json
import secrets
import statistics
import time
from pathlib import Path
from types import SimpleNamespace

import aiohttp

from . import config
from .llm_ab import ROOMS, TURNS, ask, turn_body, vision_body
from .turn import _AIM_EN, _AIM_ZH, wants_eyes

ROOT = Path(__file__).resolve().parents[2]
med = lambda xs: round(statistics.median(xs), 1) if xs else None

DECODE = ("Explain in about 250 words, in plain prose without lists, how the gears on a bicycle make it easier "
          "to ride up a hill.")
FILLER = [("Tell me about the old lighthouse on the coast.",
           "It was built in 1873 of granite blocks, stands 41 metres tall and was kept by three families in "
           "turn until the light was automated in 1968; the keepers' cottages are a small museum now, with the "
           "original lens, logbooks and a radio room you can visit on summer weekends."),
          ("What should I bring for a day hike in autumn?",
           "Layers you can take off, a rain shell, a warm hat, two litres of water, food that does not crush, "
           "a map even if you have your phone, a small first-aid kit, a headlamp because days are short, and "
           "shoes you have already worn in.")]


async def timed(http, url, body):
    """A non-streamed request: wall time and the server's usage and timings."""
    t0 = time.monotonic()
    async with http.post(url + "/chat/completions", json=body, timeout=aiohttp.ClientTimeout(total=300)) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:200]}")
        j = await r.json()
    return {"ms": round((time.monotonic() - t0) * 1000), "usage": j.get("usage") or {}, "timings": j.get("timings") or {}}


async def streamed_count(http, url, body):
    """Streamed: first-token time, end time and the completion's token count (from the final usage
    chunk when the server sends one, else the number of content chunks)."""
    t0, first, chunks, usage = time.monotonic(), None, 0, {}
    body = {**body, "stream": True, "stream_options": {"include_usage": True}}
    async with http.post(url + "/chat/completions", json=body, timeout=aiohttp.ClientTimeout(total=300)) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:200]}")
        async for raw in r.content:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            try:
                j = json.loads(line[5:])
            except json.JSONDecodeError:
                continue
            usage = j.get("usage") or usage
            for ch in j.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("content") or d.get("reasoning_content") or d.get("reasoning"):   # tokens either way
                    first = first or time.monotonic()
                    chunks += 1
    end = time.monotonic()
    tokens = usage.get("completion_tokens") or chunks
    rate = (tokens - 1) / (end - first) if first and end > first and tokens > 1 else None
    return {"first_ms": round((first - t0) * 1000) if first else None, "done_ms": round((end - t0) * 1000),
            "tokens": tokens, "tok_s": round(rate, 1) if rate else None, "usage_from_server": bool(usage)}


def cold(body):
    """The same request with a nonce at the very start, so no cached prefix matches."""
    b = json.loads(json.dumps(body))
    b["messages"][0]["content"] = f"[{secrets.token_hex(8)}] " + b["messages"][0]["content"]
    b.update({"stream": False, "max_tokens": 1})
    return b


async def measure(cfg, label, runs):
    side = SimpleNamespace(label=label, url=cfg["llm"]["url"], model=cfg["llm"]["model"])
    url = side.url
    out = {"label": label, "url": url, "model": side.model, "when": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": runs}
    async with aiohttp.ClientSession() as http:
        async with http.get(url.rsplit("/v1", 1)[0] + "/status", timeout=aiohttp.ClientTimeout(total=5)) as r:
            try:
                st = await r.json(content_type=None)
            except Exception:
                st = {}
        out["server"] = {k: st.get(k) for k in ("version", "splash_version", "model", "activations", "weights")
                         if st.get(k) is not None}
        for _ in range(2):                                   # warm up: the prompt cache, as Jarvis has it
            r = await ask(http, url, turn_body(cfg, side, "Hello."))
            if r.get("error"):
                raise SystemExit(f"{url} does not answer: {r['error']}")

        print(f"\n{label}: {side.model} at {url} {out['server'] or ''}")
        print(f"1. Turns, {runs} runs each (time to first answer text or tool call / to the end)")
        turns, ok, n = {}, 0, 0
        for name, user, check in TURNS:
            rs = []
            for _ in range(runs):
                r = await ask(http, url, turn_body(cfg, side, user))
                # as llm_ab: such a question comes with the picture Jarvis took first
                r["eyes"] = isinstance(user, str) and wants_eyes(user) and not (_AIM_EN.search(user) or _AIM_ZH.search(user))
                r["ok"] = bool(check(r)) if not r.get("error") else False
                rs.append(r)
            ok += sum(r["ok"] for r in rs)
            n += len(rs)
            turns[name] = {"first_ms": med([r["first_ms"] for r in rs if r["first_ms"]]),
                           "done_ms": med([r["done_ms"] for r in rs]), "ok": sum(r["ok"] for r in rs),
                           "wrong": [r.get("error") or (r["calls"][0]["name"] + r["calls"][0]["arguments"] if r["calls"]
                                                        else r["text"][:120]) for r in rs if not r["ok"]]}
            t = turns[name]
            print(f"   {name:<22} {t['ok']}/{runs} ok  first {t['first_ms']} ms  done {t['done_ms']} ms")
        firsts = [t["first_ms"] for t in turns.values() if t["first_ms"]]
        dones = [t["done_ms"] for t in turns.values()]
        out["turns"] = {"cases": turns, "ok": ok, "n": n, "first_ms": med(firsts), "done_ms": med(dones)}
        print(f"   all: {ok}/{n} ok, first {med(firsts)} ms, done {med(dones)} ms (medians of the case medians)")

        print("2. Cold prefill (nothing cached)")
        base = turn_body(cfg, side, "Is today a good day for a bike ride?")
        long_ = json.loads(json.dumps(base))
        hist = []
        while sum(len(m["content"]) for m in hist) < 26000:     # ~8K tokens of earlier conversation
            for q, a in FILLER:
                hist += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        long_["messages"] = long_["messages"][:1] + hist + long_["messages"][1:]
        out["prefill"] = {}
        for name, body in (("jarvis prompt", base), ("long conversation", long_)):
            rs = [await timed(http, url, cold(body)) for _ in range(runs)]
            toks = rs[-1]["usage"].get("prompt_tokens")
            ms = med([r["ms"] for r in rs])
            out["prefill"][name] = {"ms": ms, "prompt_tokens": toks,
                                    "tok_s": round(toks / ms * 1000) if toks and ms else None,
                                    "timings": rs[-1]["timings"]}
            print(f"   {name:<22} {toks} tokens: {ms} ms" + (f" ({round(toks / ms * 1000)} tok/s)" if toks and ms else ""))

        print("3. Decode (~250 words, no reasoning)")
        body = {"model": side.model, "max_tokens": 600, "temperature": cfg["llm"]["temperature"],
                "messages": [{"role": "user", "content": DECODE}]}
        body.update(cfg["llm"].get("extra") or {})
        rs = [await streamed_count(http, url, body) for _ in range(max(3, runs // 2))]
        out["decode"] = {"tok_s": med([r["tok_s"] for r in rs if r["tok_s"]]), "tokens": med([r["tokens"] for r in rs]),
                         "first_ms": med([r["first_ms"] for r in rs if r["first_ms"]]),
                         "usage_from_server": all(r["usage_from_server"] for r in rs)}
        d = out["decode"]
        print(f"   {d['tokens']} tokens, {d['tok_s']} tok/s" + ("" if d["usage_from_server"] else " (chunks, not tokens)"))

        print("4. Vision (look prompt, 6 room pictures)")
        index = json.loads((ROOMS / "index.json").read_text())[:6]
        rs = [await ask(http, url, vision_body(cfg, side, item, (ROOMS / item["file"]).read_bytes())) for item in index]
        out["vision"] = {"first_ms": med([r["first_ms"] for r in rs if r["first_ms"]]), "done_ms": med([r["done_ms"] for r in rs])}
        print(f"   first text {out['vision']['first_ms']} ms, done {out['vision']['done_ms']} ms (median)")
    return out


def compare(paths):
    rs = [json.loads(Path(p).read_text()) for p in paths]
    w = 18
    row = lambda name, vals: print(f"{name:<34}" + "".join(f"{('-' if v is None else v)!s:>{w}}" for v in vals))
    print(f"{'':<34}" + "".join(f"{r['label']:>{w}}" for r in rs))
    row("turns ok", [f"{r['turns']['ok']}/{r['turns']['n']}" for r in rs])
    row("turns: first output, ms", [r["turns"]["first_ms"] for r in rs])
    row("turns: done, ms", [r["turns"]["done_ms"] for r in rs])
    for k in rs[0]["prefill"]:
        row(f"cold prefill {k}, ms", [r["prefill"][k]["ms"] for r in rs])
        row(f"  tokens per second", [r["prefill"][k]["tok_s"] for r in rs])
    row("decode, tokens per second", [r["decode"]["tok_s"] for r in rs])
    row("vision: first text, ms", [r["vision"]["first_ms"] for r in rs])
    row("vision: done, ms", [r["vision"]["done_ms"] for r in rs])
    print("\nslowest turn cases (first output, ms):")
    names = sorted(rs[0]["turns"]["cases"], key=lambda n: -(rs[0]["turns"]["cases"][n]["first_ms"] or 0))[:6]
    for n in names:
        row(f"  {n}", [r["turns"]["cases"].get(n, {}).get("first_ms") for r in rs])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--label", default="now")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--out", default="")
    ap.add_argument("--compare", nargs="+")
    a = ap.parse_args()
    if a.compare:
        compare(a.compare)
    else:
        res = asyncio.run(measure(config.load(a.config), a.label, a.runs))
        out = Path(a.out or ROOT / "logs" / f"llm_speed_{a.label}.json")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
        print(f"\nSaved {out}")
