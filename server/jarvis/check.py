"""Self-check: python -m jarvis.check [--think | --vision]
Tests the LLM (plain answer + tool call), TTS, and ASR (transcribing the synthesized sentence back),
printing latencies. --think also compares request parameters that try to shorten LLM reasoning.
--vision tests only vision: can the model read a test picture, and does the camera work."""
import argparse
import asyncio
import json
import time
from pathlib import Path

import aiohttp

from . import config, tools
from .audio import pcm_to_wav
from .backends import ASR, LLM, TTS
from .camera import Camera, test_picture

ROOT = Path(__file__).resolve().parents[2]
SENT = "Close the visor, then tell me what time it is."      # TTS -> ASR round trip


async def main(cfg, think=False):
    ok = True
    async with aiohttp.ClientSession() as http:
        llm, tts, asr = LLM(cfg["llm"], http), TTS(cfg["tts"], http), ASR(cfg["asr"], http)

        print(f"1. LLM  {cfg['llm']['url']}  {cfg['llm']['model']}  extra={cfg['llm'].get('extra')}")
        try:
            t0, first = time.monotonic(), []
            text, _ = await llm.stream([{"role": "user", "content": "Introduce yourself in one sentence."}], None,
                                       lambda s: first or first.append(time.monotonic()))
            print(f"   answer: {text.strip()[:80]}")
            ft = f"{(first[0] - t0) * 1000:.0f} ms" if first else "no text"
            print(f"   first text {ft}, total {(time.monotonic() - t0) * 1000:.0f} ms")
            t0 = time.monotonic()
            _, calls = await llm.stream([{"role": "user", "content": "Close the visor."}],
                                        tools.schemas({"visor", "face"}), lambda s: None)
            good = any(c["name"] == "visor_set" and json.loads(c["arguments"] or "{}").get("open") is False for c in calls)
            print(f"   tool call: {'OK' if good else 'FAIL'} {calls} ({(time.monotonic() - t0) * 1000:.0f} ms)")
            ok &= good
        except Exception as e:
            ok = False
            print(f"   FAIL {e!r}")

        print(f"2. TTS  {cfg['tts']['backend']}  {cfg['tts']['url']}  {cfg['tts']['model']}  voice {cfg['tts']['voice']}")
        pcm = b""
        try:
            t0 = time.monotonic()
            await tts.warmup()
            print(f"   load / warm-up {(time.monotonic() - t0) * 1000:.0f} ms, sample rate {tts.rate or '-'}")
            t0, first = time.monotonic(), None
            async for chunk in tts.synth(SENT):
                first = first or time.monotonic()
                pcm += chunk
            print(f"   first audio {(first - t0) * 1000:.0f} ms, {len(pcm) / 32000:.1f} s of audio "
                  f"in {(time.monotonic() - t0) * 1000:.0f} ms")
            out = ROOT / "logs" / "check_tts.wav"
            out.parent.mkdir(exist_ok=True)
            out.write_bytes(pcm_to_wav(pcm, 16000))
            print(f"   saved {out} (play it with afplay)")
        except Exception as e:
            ok = False
            print(f"   FAIL {e!r}")

        print(f"3. ASR  {cfg['asr']['backend']}  {cfg['asr']['url']}  {cfg['asr']['model']}")
        if pcm:
            try:
                t0 = time.monotonic()
                await asr.transcribe(b"\0\0" * 8000)              # the first request loads the model
                print(f"   load / warm-up {(time.monotonic() - t0) * 1000:.0f} ms")
                t0 = time.monotonic()
                text = await asr.transcribe(pcm)
                norm = lambda x: "".join(ch for ch in x.lower() if ch.isalnum())
                same = norm(text) == norm(SENT)
                print(f"   heard: {text} ({(time.monotonic() - t0) * 1000:.0f} ms, "
                      f"{'matches' if same else 'differs from'} the original: {SENT})")
            except Exception as e:
                ok = False
                print(f"   FAIL {e!r}")
        else:
            print("   skipped (no synthesized audio)")
        if think:
            await think_probe(cfg, http)
    print("\nall OK" if ok else "\nproblems found, see FAIL above")
    return ok


# Measured 2026-11-25: Splash's thinking_token_budget (0..128) does not shorten Inkling's
# reasoning; it opens its own and decides the length. What the prompt says about thinking might.
# The "one short line" instruction won that comparison and is now in the system prompt.
PROMPT_VARIANTS = [
    ("current prompt", ""),
]
# Measured 2026-11-26 on Splash 1.7.3: chat_template_kwargs.enable_thinking=false does not stop
# Inkling's reasoning (507 vs 555 ms, 183 chars) and temperature 0 is within noise. What works is
# the finished thought ([llm] thought / thought_zh), which needs Splash started with our template.
REQUEST_VARIANTS = [
    ("with our thought", True),
    ("model's own reasoning", False),
]
RUNS = 5


def _probe_cases():
    from .camera import test_picture
    import base64
    url = "data:image/jpeg;base64," + base64.b64encode(test_picture()).decode()

    def tool(name, check=lambda a: True):
        return lambda text, calls: bool(calls) and calls[0]["name"] == name and check(_args(calls[0]))

    def says(*words):
        return lambda text, calls: not calls and all(w in text.lower() for w in words)

    return [
        ("chat", "Is today a good day for a bike ride?", lambda t, c: not c and len(t) > 10),
        ("close visor", "Close the visor.", tool("visor_set", lambda a: a.get("open") is False)),
        ("open visor", "Open the visor, please.", tool("visor_set", lambda a: a.get("open") is True)),
        ("battery", "What's the battery level?", says("87")),
        ("time (zh)", "现在几点？", lambda t, c: not c and (":" in t or "点" in t)),
        ("picture", [{"type": "text", "text": "What number is written here, and what colour is the square?"},
                     {"type": "image_url", "image_url": {"url": url}}], says("42", "red")),
    ]


def _args(call):
    try:
        a = json.loads(call["arguments"] or "{}")
        return a if isinstance(a, dict) else {}
    except json.JSONDecodeError:
        return {}


async def _timed(http, c, body):
    """One streamed request: (ms to the first answer text or tool call, text, tool calls, reasoning chars).
    Also fills body-independent extras in _timed.last: total ms and Splash's timings, if it sends them."""
    t0, first, text, reason, calls = time.monotonic(), None, [], 0, {}
    _timed.last = {}
    async with http.post(c["url"] + "/chat/completions", json=body, timeout=aiohttp.ClientTimeout(total=120)) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:160]}")
        async for raw in r.content:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            try:
                chunk = json.loads(line[5:])
                if chunk.get("timings"):
                    _timed.last["timings"] = chunk["timings"]
                d = (chunk.get("choices") or [{}])[0].get("delta") or {}
            except (json.JSONDecodeError, KeyError, IndexError, AttributeError):
                continue
            reason += len(d.get("reasoning_content") or d.get("reasoning") or "")
            if d.get("content") or d.get("tool_calls"):
                first = first or (time.monotonic() - t0) * 1000
            text.append(d.get("content") or "")
            for tc in d.get("tool_calls") or []:
                slot = calls.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                fn = tc.get("function") or {}
                slot["name"] += fn.get("name") or ""
                slot["arguments"] += fn.get("arguments") or ""
    _timed.last["done"] = (time.monotonic() - t0) * 1000
    return first or float("nan"), "".join(text), [calls[i] for i in sorted(calls)], reason


_timed.last = {}


async def think_probe(cfg, http):
    """Can the system prompt shorten Inkling's reasoning, and does it still call the right tools and
    read a picture? Real system prompt, live status note and tools; config extra applied."""
    from . import tools
    from .turn import pick_thought, system_prompt
    caps = {"visor", "face", "battery", "camera"}
    c = cfg["llm"]
    print(f"\n4. reasoning vs prompt (1 warm-up + {RUNS} runs per case, median; extra {c.get('extra')})")
    cases = _probe_cases()
    med = lambda xs: sorted(xs)[len(xs) // 2]
    status = "Live status (mention it only when asked): battery 87%; visor closed; local time " \
             + time.strftime("%H:%M, %A %d %B %Y") + "."
    variants = [(p + " / " + r if len(PROMPT_VARIANTS) > 1 else r, line, over)
                for p, line in PROMPT_VARIANTS for r, over in REQUEST_VARIANTS]
    for label, extra_line, use_thought in variants:
        firsts, good, total, reasons, bad, dones, drafted, accepted = [], 0, 0, [], [], [], 0, 0
        for name, user, ok in cases:
            body = {"model": c["model"], "stream": True, "max_tokens": c["max_tokens"], "temperature": c["temperature"],
                    "messages": [{"role": "system", "content": system_prompt(cfg, caps) + extra_line},
                                 {"role": "system", "content": status}] + (
                        [{"role": "user", "content": user}] if isinstance(user, str) else   # a picture goes
                        [{"role": "user", "content": [{"type": "text", "text": "(camera, just now)"}, user[1]]},
                         {"role": "user", "content": user[0]["text"]}]),                     # as turn.py sends it
                    "tools": [t for t in tools.schemas(caps) if t["function"]["name"] not in ("status_get", "time_now")]}
            body.update(c.get("extra") or {})
            thought = pick_thought(c, user if isinstance(user, str) else user[0]["text"]) if use_thought else ""
            if thought:
                body["chat_template_kwargs"] = {**(body.get("chat_template_kwargs") or {}), "jarvis_thought": thought}
            for i in range(RUNS + 1):
                try:
                    first, text, calls, reason = await _timed(http, c, body)
                except Exception as e:
                    print(f"   {label}: {name}: {e}")
                    return
                if i == 0:
                    continue
                total += 1
                firsts.append(first)
                reasons.append(reason)
                dones.append(_timed.last.get("done", float("nan")))
                tm = _timed.last.get("timings") or {}
                drafted += tm.get("draft_n") or 0
                accepted += tm.get("draft_n_accepted") or 0
                if ok(text, calls):
                    good += 1
                else:
                    bad.append(f"{name}: {(calls[0]['name'] + calls[0]['arguments']) if calls else text[:60]!r}")
        acc = f"; draft accepted {accepted / drafted:.0%}" if drafted else ""
        print(f"   {label:<22}: first output {med(firsts):5.0f} ms median, {max(firsts):5.0f} worst; "
              f"done {med(dones):5.0f} ms; reasoning {med(reasons)} chars; correct {good}/{total}{acc}")
        for b in bad[:4]:
            print(f"        wrong: {b}")


VISION_Q = "What number is written in the picture, and what colour is the square? Answer in one short sentence."


async def _ask(vision, jpg, question):
    import base64
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": question},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}}]}]
    t0, first = time.monotonic(), []
    text, _ = await vision.stream(msgs, None, lambda s: first or first.append(time.monotonic()))
    return text.strip(), (first[0] - t0) * 1000 if first else float("nan"), (time.monotonic() - t0) * 1000


SIZES = [1280, 1024, 768, 640, 512]


def _label_picture():
    """A 1280x720 label: a large word and a small serial number (about 22 px tall), to see how
    far a picture can shrink before small text becomes unreadable."""
    from PIL import Image, ImageDraw, ImageFont

    def font(px):
        try:
            return ImageFont.load_default(size=px)
        except TypeError:
            return ImageFont.load_default()
    img = Image.new("RGB", (1280, 720), (200, 205, 210))
    d = ImageDraw.Draw(img)
    d.rectangle((340, 180, 940, 540), fill=(250, 250, 245), outline=(60, 60, 60), width=4)
    d.text((640, 300), "EXIT", fill=(200, 20, 30), font=font(110), anchor="mm")
    d.text((640, 440), "Serial K7-3049", fill=(30, 30, 30), font=font(22), anchor="mm")
    return img


def _jpeg(img, side):
    import io
    im = img.copy()
    im.thumbnail((side, side))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=85)
    return buf.getvalue(), im.size


async def _first_tokens(http, c, jpg, question):
    """(ms to the first token of any kind = image encode + prefill, ms to the first answer text)."""
    import base64
    body = {"model": c["model"], "stream": True, "max_tokens": c["max_tokens"], "temperature": c["temperature"],
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": question},
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}}]}]}
    body.update(c.get("extra") or {})
    t0, first_any, first_text = time.monotonic(), None, None
    async with http.post(c["url"] + "/chat/completions", json=body, timeout=aiohttp.ClientTimeout(total=120)) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:160]}")
        async for raw in r.content:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                continue
            try:
                chunk = json.loads(line[5:])
                if chunk.get("timings"):
                    _timed.last["timings"] = chunk["timings"]
                d = (chunk.get("choices") or [{}])[0].get("delta") or {}
            except (json.JSONDecodeError, KeyError, IndexError, AttributeError):
                continue
            now = (time.monotonic() - t0) * 1000
            if d.get("reasoning_content") or d.get("reasoning") or d.get("content"):
                first_any = first_any or now
            if d.get("content"):
                first_text = first_text or now
    return first_any or float("nan"), first_text or float("nan")


async def size_probe(cfg, http, camera_img=None, rounds=8):
    """Picture size against (a) image encode + prefill, from the first token of any kind, and
    (b) the first answer text, which adds the reasoning. Sizes are interleaved round by round so
    drift (caches, heat, other load) hits them all alike."""
    import math
    c = config.vision_llm(cfg)
    q = "What is in this picture? One short sentence."
    img = camera_img if camera_img is not None else _label_picture()
    pics = {side: _jpeg(img, side) for side in SIZES}
    res = {side: [] for side in SIZES}
    await _first_tokens(http, c, pics[SIZES[0]][0], q)              # warm-up
    for r in range(rounds):
        order = SIZES if r % 2 == 0 else list(reversed(SIZES))
        for side in order:
            res[side].append(await _first_tokens(http, c, pics[side][0], q))
    q1 = lambda xs: sorted(xs)[len(xs) // 4]
    q2 = lambda xs: sorted(xs)[len(xs) // 2]
    q3 = lambda xs: sorted(xs)[(3 * len(xs)) // 4]
    print(f"3. Picture size, {'camera frame' if camera_img is not None else 'label'}: {rounds} interleaved rounds; "
          "median [quartiles] in ms")
    for side in SIZES:
        (w, h) = pics[side][1]
        a = [x[0] for x in res[side]]
        t = [x[1] for x in res[side]]
        print(f"   {w}x{h} (~{math.ceil(w / 40) * math.ceil(h / 40)} tokens): first token {q2(a):5.0f} "
              f"[{q1(a):.0f}-{q3(a):.0f}]   first answer text {q2(t):5.0f} [{q1(t):.0f}-{q3(t):.0f}]")


async def vision_check(cfg):
    ok = True
    vc = config.vision_llm(cfg)
    async with aiohttp.ClientSession() as http:
        vision = LLM(vc, http)
        print(f"1. Vision model  {vc['url']}  {vc['model']}")
        try:
            jpg = test_picture()
            runs = []
            for i in range(4):                              # 1 warm-up + 3 runs
                text, ft, total = await _ask(vision, jpg, VISION_Q)
                if i:
                    runs.append((ft, total))
            med = lambda xs: sorted(xs)[len(xs) // 2]
            good = "42" in text and "red" in text.lower()
            ok &= good
            print(f"   test picture: {text}")
            print(f"   {'OK' if good else 'FAIL'}: expected 42 and red. First text {med([r[0] for r in runs]):.0f} ms, "
                  f"whole answer {med([r[1] for r in runs]):.0f} ms (median of 3)")
        except Exception as e:
            ok = False
            msg = str(e)
            print(f"   FAIL {msg[:300]}")
            if "image" in msg.lower() or "vision" in msg.lower():
                print("   The LLM server is running without vision (Splash prints \"language only\" at start).\n"
                      "   Restart it with the model's vision projector (--mmproj), or set [vision] url/model\n"
                      "   in config.toml to a separate vision model.")
            return False

        print(f"2. Camera  source {cfg['vision']['source']}")
        cam = Camera(dict(cfg["vision"], save_last=False, max_side=1280), cfg["server"]["log_dir"])
        try:
            t0 = time.monotonic()
            # Called on the main thread on purpose: macOS asks for camera permission only from the
            # main thread (OpenCV spins its run loop while the dialog is up). Once Terminal is
            # allowed, the Jarvis server (started from Terminal too) can use the camera from any thread.
            if str(cfg["vision"]["source"]).startswith("file:"):
                jpg, size = await cam.capture()
            else:
                jpg, size = cam._grab_webcam()
            cap_ms = (time.monotonic() - t0) * 1000
            print(f"   captured {size[0]}x{size[1]} in {cap_ms:.0f} ms (kept in memory only, not saved)")
            text, ft, total = await _ask(vision, jpg, "Describe what you see in one sentence.")
            print(f"   the model sees: {text}")
            print(f"   first text {ft:.0f} ms, whole answer {total:.0f} ms")
            from PIL import Image
            import io
            frame = Image.open(io.BytesIO(jpg)).convert("RGB")
            await size_probe(cfg, http, frame)
        except Exception as e:
            ok = False
            print(f"   FAIL {e}")
        finally:
            cam.close()
    print("\nall OK" if ok else "\nproblems found, see FAIL above")
    return ok


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.toml"))
    ap.add_argument("--think", action="store_true", help="also compare reasoning parameters")
    ap.add_argument("--vision", action="store_true", help="test only vision: test picture + camera")
    a = ap.parse_args()
    cfg = config.load(a.config)
    if a.vision:
        raise SystemExit(0 if asyncio.run(vision_check(cfg)) else 1)
    raise SystemExit(0 if asyncio.run(main(cfg, a.think)) else 1)
