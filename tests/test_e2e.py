"""End-to-end tests: fake services + the real Jarvis server + the helmet simulator.
    python tests/test_e2e.py
(Conversation content is Mandarin on purpose.)"""
import asyncio
import base64
import copy
import json
import math
import sys
import tempfile
import time
from pathlib import Path

import aiohttp
import numpy as np
from aiohttp import web

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "sim"))
sys.path.insert(0, str(ROOT / "tests"))

import fake_services                      # noqa: E402
import helmet_sim                         # noqa: E402
from jarvis import audio, config          # noqa: E402
from jarvis.backends import ASR, LLM, TTS, _parse_inline_calls, _TagFilter  # noqa: E402
from jarvis.gateway import is_local, make_app  # noqa: E402
from jarvis.tools import execute as tools_execute  # noqa: E402
from jarvis.turn import Splitter          # noqa: E402

FAKE, JV = 18001, 18765
results = []


def check(name, cond, info=""):
    results.append((name, bool(cond)))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{info}]" if info and not cond else ""))


async def start(app, port):
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    return runner


async def jarvis(cfg_over):
    cfg = copy.deepcopy(config.DEFAULTS)
    cfg["server"]["grants_file"] = tempfile.mktemp(prefix="jarvis_grants_", suffix=".json")  # (never the repo's)
    config._merge(cfg, cfg_over)
    ctx = {"cfg": cfg}
    http = aiohttp.ClientSession()
    ctx["http"] = http
    ctx["asr"], ctx["llm"], ctx["tts"] = ASR(cfg["asr"], http), LLM(cfg["llm"], http), TTS(cfg["tts"], http)
    await ctx["tts"].warmup()
    runner = await start(make_app(ctx), JV)
    return ctx, runner, http


def sim(*argv):
    return helmet_sim.Helmet(helmet_sim.args(["--server", f"ws://127.0.0.1:{JV}/helmet", "--key", "k",
                                              "--mute", "--timeout", "20", *argv]))


async def raw_helmet(session, node="t"):
    """A simulator connected by hand, for tests that need precise timing."""
    h = sim("--text", "x")
    h.ws = await session.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    await h.login(node)
    return h, asyncio.create_task(h.reader())


def camera_unit():
    """The webcam path with a stand-in cv2: settle time, release, BGR -> RGB, scaling."""
    import types
    from jarvis.camera import Camera, CameraError
    calls = {"read": 0, "released": 0}

    class Cap:
        def __init__(self, ok=True):
            self.ok = ok

        def isOpened(self):
            return self.ok

        def set(self, *a):
            pass

        def read(self):
            calls["read"] += 1
            f = np.zeros((720, 1280, 3), np.uint8)
            f[..., 0] = 200                                     # blue in BGR
            return True, f

        def release(self):
            calls["released"] += 1

    fake_cv2 = types.SimpleNamespace(CAP_AVFOUNDATION=1200, CAP_PROP_FRAME_WIDTH=3, CAP_PROP_FRAME_HEIGHT=4,
                                     VideoCapture=lambda i, api=None: Cap())
    real = sys.modules.get("cv2")
    sys.modules["cv2"] = fake_cv2
    try:
        cfg = dict(config.DEFAULTS["vision"], settle_s=0.05)
        jpg, size = Camera(cfg, "/tmp/jarvis_test_logs")._grab_webcam()
        from PIL import Image
        import io
        px = Image.open(io.BytesIO(jpg)).convert("RGB").getpixel((10, 10))
        check("webcam: frames read while exposure settles, then the camera is released",
              calls["read"] > 1 and calls["released"] == 1, calls)
        check("webcam: BGR frame becomes an RGB JPEG scaled to max_side",
              size == (1280, 720) and px[2] > 150 and px[0] < 60, (size, px))
        fake_cv2.VideoCapture = lambda i, api=None: Cap(ok=False)
        try:
            Camera(cfg, "/tmp/jarvis_test_logs")._grab_webcam()
            check("webcam: a closed camera raises a helpful error", False)
        except CameraError as e:
            check("webcam: a closed camera raises a helpful error", "Privacy & Security" in str(e), str(e))
    finally:
        if real is not None:
            sys.modules["cv2"] = real
        else:
            sys.modules.pop("cv2", None)


def unit():
    camera_unit()
    from jarvis.turn import wants_eyes
    yes = ["What do you see?", "What am I holding?", "Can you read this for me?", "What colour is my shirt?",
           "你看看这是什么", "我手里拿的是什么", "帮我读一下", "Look at this.", "How many fingers?",
           "我前面有什么？", "What's in front of me?"]
    no = ["Close the visor.", "What is the battery level?", "你好，现在几点？", "Hi, introduce yourself.",
          "Open the visor halfway.", "把面罩合上"]
    check("eyes guess: visual requests match, helmet commands do not",
          all(wants_eyes(t) for t in yes) and not any(wants_eyes(t) for t in no),
          ([t for t in yes if not wants_eyes(t)], [t for t in no if wants_eyes(t)]))
    from jarvis.turn import aims_where_it_is

    class HV:
        state = {"turret": {"yaw": 0.0, "pitch": 0.0}}
    aim = lambda y, p: {"name": "turret_aim", "arguments": json.dumps({"yaw": y, "pitch": p})}
    check("an aim to where the turret already points is told apart from a real turn",
          aims_where_it_is(HV, [aim(0, 0)]) and aims_where_it_is(HV, [{"name": "turret_home", "arguments": "{}"}])
          and not aims_where_it_is(HV, [aim(-40, 0)]) and not aims_where_it_is(HV, [aim(0, 0), {"name": "visor_set",
                                                                                       "arguments": "{}"}]))
    print("unit")
    f = _TagFilter()
    out = "".join(f.feed(x) for x in ["你<th", "ink>不要</thi", "nk>好", "<", "b>"])
    check("streaming removal of <think>", out == "你好<b>", out)
    f = _TagFilter()
    out = "".join(f.feed(x) for x in ["<t", "hi", "nk", ">想", "</", "th", "in", "k>", "答", "a<", "3"])
    check("<think> split into 2-char chunks is still removed", out == "答a<3", out)
    f = _TagFilter()
    out = "".join(f.feed(x) for x in ["3", "<"]) + f.flush()
    check("a held-back '<' is returned at end of stream", out == "3<", out)
    f = _TagFilter()
    out = "".join(f.feed(x) for x in ["好", "<think>没闭合"]) + f.flush()
    check("an unclosed <think> is dropped", out == "好", out)
    f = _TagFilter()
    out = "".join(f.feed(x) for x in ["好<tool", "_call>{\"name\":1}</tool", "_call>的"])
    check("<tool_call> is kept out of speech and collected",
          out == "好的" and f.captured == ['<tool_call>{"name":1}</tool_call>'], (out, f.captured))
    t, c = _parse_inline_calls('好<tool_call>{"name":"visor_set","arguments":{"open":false}}</tool_call>')
    check("inline tool calls are parsed as a fallback",
          c and c[0]["name"] == "visor_set" and json.loads(c[0]["arguments"]) == {"open": False})
    s = Splitter()
    parts = s.feed("没问题，我这就把面罩合上，请稍等。圆周率是3.14，对吧。完成！") + s.flush()
    check("sentence splitting (early comma cut for a long first clause, no cut at a decimal point)",
          parts == ["没问题，我这就把面罩合上，", "请稍等。", "圆周率是3.14，对吧。", "完成！"], parts)
    s = Splitter()
    parts = s.feed("Sure, closing it now. Pi is 3.14, right? Done!") + s.flush()
    check("English splitting (no early cut at a short 'Sure,')",
          parts == ["Sure, closing it now.", "Pi is 3.14, right?", "Done!"], parts)
    s = Splitter()
    parts = s.feed("Of course, I will close the visor for you right now, it takes a second. Done.") + s.flush()
    check("English early comma cut once the clause is long enough",
          parts == ["Of course, I will close the visor for you right now,", "it takes a second.", "Done."], parts)
    from jarvis.turn import speakable
    check("dashes and ellipses become spoken pauses; hyphenated words stay",
          speakable("I'm Jarvis — at your service... wood-grain") == "I'm Jarvis, at your service, wood-grain"
          and speakable("我看不到——摄像头只朝前") == "我看不到，摄像头只朝前",
          (speakable("I'm Jarvis — at your service... wood-grain"), speakable("我看不到——摄像头只朝前")))
    from jarvis.turn import zh_time
    check("the status note's Mandarin time reads as spoken",
          [zh_time(22, 3), zh_time(0, 0), zh_time(14, 0), zh_time(9, 45)] == ["晚上十点零三分", "凌晨零点整", "下午两点整", "上午九点四十五分"],
          [zh_time(22, 3), zh_time(0, 0), zh_time(14, 0), zh_time(9, 45)])
    from jarvis.turn import quick_ack
    vc = lambda a: {"name": "visor_set", "arguments": json.dumps({"open": a})}   # noqa: E731
    acks = [quick_ack("close the visor", [vc(False)]), quick_ack("把面罩打开", [vc(True)]),
            quick_ack("open it", [vc(True)]),
            quick_ack("smile and open up", [{"name": "badge_face", "arguments": '{"mood":"happy"}'}, vc(True)]),
            quick_ack("x", [{"name": "status_get", "arguments": "{}"}]),
            quick_ack("x", [{"name": "visor_set", "arguments": "not json"}])]
    check("local acknowledgements follow the user's language and the arguments",
          acks == ["Closing the visor.", "正在打开面罩。", "Opening the visor.", "Face set to happy. Opening the visor.",
                   None, "Closing the visor."], acks)
    check("loopback detection", is_local("127.0.0.1") and is_local("::1") and not is_local("192.168.1.5")
          and not is_local(None))
    t = np.arange(24000) / 24000
    x = (0.5 * 32767 * np.sin(2 * math.pi * 440 * t)).astype("<i2").tobytes()
    for force_linear in (False, True):
        rs = audio.StreamResampler(24000, 16000)
        if force_linear:
            rs._soxr = None
        y = b"".join(rs.feed(x[i:i + 15363]) for i in range(0, len(x), 15363)) + rs.flush()
        y = np.frombuffer(y, "<i2").astype(float)
        ideal = 0.5 * 32767 * (2 * math.pi * 440 / 16000) ** 2        # peak 2nd difference of a clean sine
        check(f"chunked resampling is continuous with the right length ({'linear' if force_linear else 'soxr'})",
              abs(len(y) - 16000) <= 2 and np.abs(np.diff(y, 2)).max() < ideal * 1.3,
              (len(y), np.abs(np.diff(y, 2)).max()))


async def e2e():
    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    Path("/tmp/jarvis_test_devices.json").unlink(missing_ok=True)
    over = {"server": {"device_key": "k", "log_dir": "/tmp/jarvis_test_logs",
                       "devices_file": "/tmp/jarvis_test_devices.json"},
            "llm": {"url": base}, "asr": {"backend": "mlx", "url": base}, "tts": {"backend": "mlx", "url": base},
            "vision": {"url": base}}
    ctx, jr, http = await jarvis(over)
    check("TTS sample rate probed at startup (24000)", ctx["tts"].rate == 24000, ctx["tts"].rate)

    print("typed input: plain chat")
    h = await sim("--text", "你好").run()
    m = h.metrics[-1]
    replies = [e["text"] for e in h.events if e["type"] == "reply"]
    check("got a reply without reasoning or Markdown",
          replies and "想" not in "".join(replies) and "*" not in "".join(replies), replies)
    check("got audio", h.player.total > 16000, h.player.total)
    check("latencies recorded", all(k in m for k in ("llm_first_ms", "first_sentence_ms", "first_audio_ms",
                                                      "total_ms")), m)
    req = fake["llm_requests"][-1]
    names = [t["function"]["name"] for t in req["tools"]]
    stat = [x["content"] for x in req["messages"] if x.get("role") == "system"][1:]
    check("live status (battery, visor, time) sits just before the user's words; no status/time tools",
          len(stat) == 1 and "battery 87%" in stat[0] and "local time" in stat[0]
          and req["messages"][-2]["content"] == stat[0]
          and not {"status_get", "time_now"} & set(t["function"]["name"] for t in req["tools"]), stat)
    check("tools follow capabilities (no turret tool without a turret; no laser tool)",
          "visor_set" in names and "turret_aim" not in names and not any("laser" in n for n in names), names)
    check("system prompt lists only installed parts", "turret" not in req["messages"][0]["content"])

    print("voice input: ASR -> tool -> reply")
    pcm = (0.1 * 32767 * np.sin(2 * math.pi * 200 * np.arange(16000) / 16000)).astype("<i2").tobytes()
    wav = Path("/tmp/jarvis_test.wav")
    wav.write_bytes(audio.pcm_to_wav(pcm, 16000))
    h = await sim("--wav", str(wav), "--fast").run()
    m = h.metrics[-1]
    tr = [e["text"] for e in h.events if e["type"] == "transcript"]
    check("ASR language prefix stripped", tr == ["把面罩合上"], tr)
    check("visor_set(open=false) called", h.cmds == [("visor_set", {"open": False})], h.cmds)
    check("visor state is now closing or closed", h.state["visor"] in ("closing", "closed"), h.state)
    check("a plain visor command runs locally, without the LLM", m.get("fast_path") == "local"
          and m["reply"] == "正在合上面罩。" and not any(x["messages"][-1].get("content") == "把面罩合上"
                                                 for x in fake["llm_requests"][-1:]), m)
    mv = m
    n0 = len(fake["llm_requests"])
    h = await sim("--text", "麻烦把面罩合上，谢谢").run()
    m = h.metrics[-1]
    check("successful action with an acknowledgement: no second LLM call (fast path)",
          m.get("fast_path") == "llm" and m["tools"][0]["ok"] and "合上面罩" in m["reply"]
          and len(fake["llm_requests"]) - n0 == 1, m)
    check("ASR latency recorded", "asr_ms" in mv, mv)

    print("action tool without an acknowledgement")
    fake["silent_tools"] = True
    n0 = len(fake["llm_requests"])
    h = await sim("--text", "面罩合上吧，谢谢").run()
    fake["silent_tools"] = False
    m = h.metrics[-1]
    check("silent action tool: local acknowledgement, no second LLM call",
          m.get("fast_path") == "ack" and len(fake["llm_requests"]) - n0 == 1 and m["reply"] == "正在合上面罩。", m)

    print("English input")
    n0 = len(fake["llm_requests"])
    h = await sim("--text", "close the visor").run()
    m = h.metrics[-1]
    check("English command runs locally and acknowledges in English, no LLM call",
          h.cmds == [("visor_set", {"open": False})] and m["reply"] == "Closing the visor."
          and m.get("fast_path") == "local" and len(fake["llm_requests"]) - n0 == 0,
          (h.cmds, m.get("reply"), len(fake["llm_requests"]) - n0))
    from jarvis.turn import local_command as lc
    cases = {"Close the visor.": False, "Jarvis, open the visor halfway please.": None, "Can you open the visor?": True,
             "把面罩合上": False, "面罩打开一半": None, "帮我把面罩关上吧": False, "Don't close the visor.": None,
             "Should I close the visor?": None, "别关面罩": None, "Open the visor a bit": None,
             "Close the visor halfway": None, "What is the battery level?": None, "把面罩打开": True}
    got = {t: (lc(t, {"visor"}) or [(None, {"open": None})])[0][1]["open"] for t in cases}
    check("local commands: plain orders only; negations, questions, halves and vague amounts go to the LLM",
          got == cases and lc("Close the visor.", {"face"}) is None, {t: g for t, g in got.items() if g != cases[t]})
    req = fake["llm_requests"][-1]
    check("system prompt makes English the default", "Speak English by default" in req["messages"][0]["content"])

    print("bad tool arguments")

    class S:
        caps = {"visor"}
    r = await tools_execute(S(), "visor_set", "[0]")
    check("non-object arguments return an error instead of crashing", r["ok"] is False, r)
    r = await tools_execute(S(), "visor_set", '{"open": 1}')
    check("a non-boolean visor argument is rejected", r["ok"] is False and "true or false" in r["error"], r)

    print("prompt cache: every prompt extends the previous one")
    n0 = len(fake["llm_requests"])
    await sim("--text", "你好").run()
    await sim("--text", "你好").run()
    a, b = fake["llm_requests"][n0]["messages"], fake["llm_requests"][n0 + 1]["messages"]
    check("the second turn's prompt starts with the whole first prompt (status notes kept in history)",
          b[:len(a)] == a and len(b) > len(a), (len(a), len(b)))
    from jarvis.turn import _tokens as _tok, _trim
    hist = []
    for i in range(30):
        hist += [{"role": "system", "content": f"s{i}"}, {"role": "user", "content": f"u{i}"},
                 {"role": "assistant", "content": f"a{i}"}]
    t1 = _trim(hist[:63], 60)
    check("history is cut by half at once, starting at a turn's status note",
          len(t1) <= 33 and t1[0]["role"] == "system" and t1[1]["role"] == "user" and _trim(t1, 60) == t1,
          [x["content"] for x in t1[:3]])
    long = [dict(m, content=m["content"] * 400) for m in hist]          # ~100 tokens a message
    t2 = _trim(long, 0, 3000)
    check("history is kept to a token budget (about 3000 here): cut to about half, at a status note",
          sum(_tok(m) for m in t2) <= 1500 and len(t2) >= 3 and t2[0]["role"] == "system" and _trim(t2, 0, 3000) == t2
          and _trim(long[:9], 0, 3000) == long[:9], (len(t2), sum(_tok(m) for m in t2)))

    print("prewarm: the next prompt is prefilled between turns")
    p0, n0 = len(fake["prefill_requests"]), len(fake["llm_requests"])
    await sim("--text", "Tell me something.").run()
    await asyncio.sleep(0.2)
    pre = fake["prefill_requests"][p0:]
    await sim("--text", "And another thing.").run()
    real = fake["llm_requests"][n0 + 1]
    check("after a turn, a one-token request prefills system prompt + history + a status note",
          pre and pre[-1]["max_tokens"] == 1 and not pre[-1].get("stream")
          and pre[-1]["messages"][-1]["role"] == "system" and pre[-1]["messages"][-1]["content"].startswith("Live status")
          and pre[-1].get("tools") == real.get("tools"), [len(pre)] + [m["role"] for m in (pre[-1]["messages"] if pre else [])])
    k = len(pre[-1]["messages"]) if pre else 0           # the status note may differ by a minute
    check("the next question's prompt extends the prefilled one exactly",
          pre and real["messages"][:k - 1] == pre[-1]["messages"][:-1]
          and real["messages"][k - 1]["content"].startswith("Live status") and real["messages"][k]["role"] == "user",
          (len(pre[-1]["messages"]) if pre else None, len(real["messages"])))
    from types import SimpleNamespace
    from jarvis.turn import prewarm
    s1 = SimpleNamespace(id=99, caps={"battery"}, state={"battery": 50}, history=[{"role": "user", "content": "hi"}],
                         prewarm_task=None, prewarmed=None)
    p1 = len(fake["prefill_requests"])
    t1 = prewarm(s1, ctx)
    await t1
    t2 = prewarm(s1, ctx)
    s1.state["battery"] = 49
    t3 = prewarm(s1, ctx)
    await t3
    check("prewarm skips when nothing changed, runs again when the status changes",
          t1 and t2 is None and t3 and len(fake["prefill_requests"]) - p1 == 2, len(fake["prefill_requests"]) - p1)
    s2 = SimpleNamespace(id=98, caps={"battery"}, state={"battery": 50}, history=[], prewarm_task=None, prewarmed=None)
    p2 = len(fake["prefill_requests"])
    await prewarm(s2, ctx)
    got = fake["prefill_requests"][p2:]
    check("a fresh conversation (no history) prefills too: a stand-in user message after the status note",
          s2.prewarmed and len(got) == 1 and got[0]["messages"][-1] == {"role": "user", "content": "."}
          and got[0]["messages"][-2]["content"].startswith("Live status"),
          [m["role"] for m in got[0]["messages"]] if got else None)

    print("finished thought (Inkling answers without reasoning first)")
    llm_cfg = ctx["cfg"]["llm"]
    llm_cfg["thought"], llm_cfg["thought_zh"] = "Thought done.", "想好了。"
    n0 = len(fake["llm_requests"])
    await sim("--text", "Hello there").run()
    await sim("--text", "你好").run()
    r1, r2 = fake["llm_requests"][n0], fake["llm_requests"][n0 + 1]
    check("the thought goes to the template as jarvis_thought, in the wearer's language",
          (r1.get("chat_template_kwargs") or {}).get("jarvis_thought") == "Thought done."
          and (r2.get("chat_template_kwargs") or {}).get("jarvis_thought") == "想好了。"
          and r1.get("reasoning_effort") == llm_cfg["extra"].get("reasoning_effort"),
          (r1.get("chat_template_kwargs"), r2.get("chat_template_kwargs")))
    prev = [m for m in r2["messages"] if m["role"] == "assistant"][-1]
    check("the reply goes back with the thought as its reasoning, the model's own reasoning left out",
          prev.get("reasoning_content") == "Thought done." and "先想" not in json.dumps(r2["messages"], ensure_ascii=False),
          prev)
    llm_cfg["thought"], llm_cfg["thought_zh"] = "", ""
    n0 = len(fake["llm_requests"])
    await sim("--text", "Hello again").run()
    check("no thought configured: no jarvis_thought is sent",
          "chat_template_kwargs" not in fake["llm_requests"][n0], fake["llm_requests"][n0].get("chat_template_kwargs"))

    print("visor blocked: the failure is reported")
    fake["silent_tools"] = True                    # Inkling-like: no words with the tool call
    h = await sim("--text", "把面罩合上", "--block-visor").run()
    fake["silent_tools"] = False
    m = h.metrics[-1]
    check("local command that fails: the LLM explains why",
          m.get("local") and m["tools"][0]["ok"] is False and "blocked" in m["reply"] and not m.get("fast_path")
          and len(m["rounds"]) == 1, m)
    check("the acknowledgement is spoken while the part moves, before its result is in",
          m["reply"].startswith("正在合上面罩") and m["first_sentence_ms"] < m["tools"][0]["ms"] - 100,
          (m.get("first_sentence_ms"), m["tools"]))
    req = fake["llm_requests"][-1]
    sent = [x for x in req["messages"] if x.get("role") == "assistant" and x.get("tool_calls")]
    check("the LLM is told what was already said before the failure", sent and sent[-1]["content"] == "正在合上面罩。",
          sent)
    fake["silent_tools"] = True
    h = await sim("--text", "面罩合上吧，谢谢", "--block-visor").run()
    fake["silent_tools"] = False
    m = h.metrics[-1]
    check("LLM tool call that fails: acknowledged while moving, then a second round explains",
          m["tools"][0]["ok"] is False and "blocked" in m["reply"] and len(m["rounds"]) == 2
          and m["first_sentence_ms"] < m["rounds"][0]["ms"] + m["tools"][0]["ms"] - 100, m)
    check("conversation history survives reconnects",
          any(x.get("content") == "你好" for x in fake["llm_requests"][-1]["messages"]),
          [x.get("content") for x in fake["llm_requests"][-1]["messages"]])

    print("LLM writes the tool call into the text")
    fake["inline_tools"] = True
    h = await sim("--text", "把面罩合上").run()
    fake["inline_tools"] = False
    check("fallback parsing still runs the tool", h.cmds == [("visor_set", {"open": False})], h.cmds)
    said = " ".join(e["text"] for e in h.events if e["type"] == "reply")
    check("tool-call text is never spoken", "tool_call" not in said and "open\": false" not in said.lower(), said)

    print("LLM failure")
    h = await sim("--text", "boom").run()
    m = h.metrics[-1]
    check("error reported and an apology is spoken",
          m.get("error") and any(e["type"] == "error" for e in h.events) and h.player.total > 0, m)

    async with aiohttp.ClientSession() as s:
        print("barge-in while the LLM is still talking")
        h, rd = await raw_helmet(s, node="barge")
        await h.send("text", text="说慢一点")
        await asyncio.sleep(1.0)
        await h.send("turn", action="start")         # the wearer starts talking = interrupt
        await asyncio.sleep(0.3)
        await h.send("turn", action="cancel")
        await asyncio.wait_for(h.done.wait(), 10)
        await asyncio.sleep(0.3)
        types = [e["type"] for e in h.events]
        check("interrupted turn is marked cancelled and audio is flushed",
              h.metrics and h.metrics[-1].get("cancelled") and "audio_flush" in types, (types, h.metrics))
        phases = [e["phase"] for e in h.events if e["type"] == "status"]
        check("back to idle at the end", phases and phases[-1] == "idle", phases)
        await h.send("text", text="你好")
        h.done.clear()
        await asyncio.wait_for(h.done.wait(), 10)
        msgs = fake["llm_requests"][-1]["messages"]
        check("the interrupted exchange stays in the history",
              any(x.get("content") == "说慢一点" for x in msgs), [x.get("content") for x in msgs])
        await h.ws.close()
        rd.cancel()

        print("barge-in while the reply is still playing")
        h, rd = await raw_helmet(s, node="barge2")
        await h.send("text", text="你好")
        for _ in range(100):                           # wait until all audio was sent, playback still running
            if any(e["type"] == "audio_end" for e in h.events):
                break
            await asyncio.sleep(0.05)
        n_flush = sum(e["type"] == "audio_flush" for e in h.events)
        await h.send("turn", action="start")
        await asyncio.sleep(0.3)
        check("audio is flushed even after it was all sent",
              sum(e["type"] == "audio_flush" for e in h.events) == n_flush + 1, [e["type"] for e in h.events])
        await h.send("turn", action="cancel")
        await h.ws.close()
        rd.cancel()

        print("robustness")
        h, rd = await raw_helmet(s, node="junk")
        await h.ws.send_str("[1, 2, 3]")                 # not an object
        await h.ws.send_str('{"type": "state", "caps": "visor"}')   # caps not a list
        await h.send("text", text="你好")
        await asyncio.wait_for(h.done.wait(), 10)
        check("junk messages do not kill the connection", h.metrics, [e["type"] for e in h.events])
        await h.ws.close()
        rd.cancel()

        print("[llm] provider: local Splash or a cloud service")
        c = copy.deepcopy(config.DEFAULTS)
        c["llm"].update(provider="cloud", thought="t", thought_zh="z", priority="foreground",
                        extra={"reasoning_effort": "none"})
        config.apply_provider(c, {"JARVIS_LLM_API_KEY": "from-env"})
        local = config.apply_provider(copy.deepcopy(config.DEFAULTS), {})
        check("a cloud service gets no Splash fields, a capped max_tokens and the key from the environment",
              c["llm"]["thought"] == c["llm"]["thought_zh"] == c["llm"]["priority"] == "" and c["llm"]["extra"] == {}
              and c["llm"]["prewarm"] is False and c["llm"]["max_tokens"] == 4096 and c["llm"]["api_key"] == "from-env"
              and local["llm"]["provider"] == "local" and local["llm"]["max_tokens"] == 16384
              and local["llm"]["api_key"] == "", c["llm"])

        print("authentication: the key never crosses the network")
        from jarvis import auth

        async def hello_and(first, then=None):
            ws = await s.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
            await ws.send_str(json.dumps(first))
            msgs = []
            async for m in ws:
                if m.type != aiohttp.WSMsgType.TEXT:
                    break
                msgs.append(json.loads(m.data))
                if then and msgs[-1].get("type") == "challenge":
                    await ws.send_str(json.dumps(then(msgs[-1])))
                if msgs[-1].get("type") in ("welcome", "error"):
                    break
            await ws.close()
            return msgs

        msgs = await hello_and({"type": "hello", "key": "k", "caps": []})
        check("an old hello with the key in clear is refused, even with the right key",
              msgs and msgs[-1]["type"] == "error" and "in clear" in msgs[-1]["message"], msgs)
        cn = auth.new_nonce()
        msgs = await hello_and({"type": "hello", "device": "shared", "cnonce": cn, "caps": []},
                               lambda ch: {"type": "auth", "mac": auth.client_mac("wrong", ch["snonce"], cn)})
        check("the server proves it knows the key before the client says anything secret",
              msgs[0]["type"] == "challenge" and msgs[0]["proof"] == auth.server_proof("k", cn, msgs[0]["snonce"])
              and msgs[0]["proof"] != auth.server_proof("wrong", cn, msgs[0]["snonce"]), msgs[:1])
        check("a wrong key is refused", msgs[-1] == {"v": 1, "type": "error", "message": "bad key"}, msgs[-1])
        msgs = await hello_and({"type": "hello", "device": "abcdefabcdef", "cnonce": auth.new_nonce(), "caps": []})
        check("an unknown device gets no challenge", msgs == [{"v": 1, "type": "error", "message": "unknown device"}], msgs)
        msgs = await hello_and({"type": "hello", "device": "shared", "cnonce": "short", "caps": []})
        check("a malformed nonce is refused", msgs and msgs[-1]["type"] == "error", msgs)

    print("admin page")
    async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
        st = await r.json()
    check("status API lists recent turns", len(st["turns"]) >= 4, len(st["turns"]))
    async with http.get(f"http://127.0.0.1:{JV}/") as r:
        check("admin page loads", r.status == 200 and "Jarvis" in await r.text())
    async with http.post(f"http://127.0.0.1:{JV}/api/say", data='{"text":"hi"}',
                         headers={"Content-Type": "text/plain"}) as r:
        check("non-JSON POST is refused (cross-site request guard)", r.status == 415, r.status)
    async with http.post(f"http://127.0.0.1:{JV}/api/say", data="not json",
                         headers={"Content-Type": "application/json"}) as r:
        check("bad JSON gets 400", r.status == 400, r.status)
    async with http.get(f"http://127.0.0.1:{JV}/api/status", headers={"Host": "evil.example:8765"}) as r:
        check("unexpected Host header is refused (DNS rebinding guard)", r.status == 403, r.status)

    print("pairing and discovery")
    from jarvis import pairing
    tr = await pairing.start_discovery("127.0.0.1", 18766, JV)
    loop = asyncio.get_running_loop()
    got = loop.create_future()

    class Probe(asyncio.DatagramProtocol):
        def datagram_received(self, data, addr):
            got.done() or got.set_result(json.loads(data))
    pt, _ = await loop.create_datagram_endpoint(Probe, remote_addr=("127.0.0.1", 18766))
    pt.sendto(b'{"v":1,"type":"discover","node":"left-badge"}')
    here = await asyncio.wait_for(got, 3)
    check("discovery: a badge's broadcast gets the WebSocket port back", here == {"v": 1, "type": "here", "port": JV,
                                                                                 "name": "Jarvis"}, here)
    pt.close()
    tr.close()

    async def pair_once(code, approve):
        ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
        await ws.send_str(json.dumps({"v": 1, "type": "pair", "node": "left-badge", "code": code}))
        first = json.loads((await ws.receive(timeout=3)).data)
        async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
            listed = [p["code"] for p in (await r.json())["pairs"]]
        if approve is not None:
            async with http.post(f"http://127.0.0.1:{JV}/api/pair", json={"code": code, "approve": approve}) as r:
                assert r.status == 200
        msgs = [json.loads(m.data) for m in [await ws.receive(timeout=3)] if m.type == aiohttp.WSMsgType.TEXT]
        await ws.close()
        return first, listed, msgs

    first, listed, msgs = await pair_once("482913", True)
    paired = msgs[0] if msgs else {}
    check("pairing: the request waits on the admin page; approval sends a key for this badge alone",
          first["type"] == "pairing" and "482913" in listed and paired.get("type") == "paired"
          and len(paired.get("device", "")) == 12 and len(paired.get("key", "")) == 64
          and paired["key"] != ctx["cfg"]["server"]["device_key"], (first, listed, msgs))
    stored = json.loads(Path("/tmp/jarvis_test_devices.json").read_text())["devices"]
    import stat
    check("the badge's key is kept in devices.json, readable by the owner only",
          stored.get(paired.get("device"), {}).get("key") == paired.get("key")
          and stat.S_IMODE(Path("/tmp/jarvis_test_devices.json").stat().st_mode) == 0o600, stored)
    h = sim("--text", "x", "--key", paired.get("key", ""), "--device", paired.get("device", ""))
    h.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    await h.login("left-badge")
    welcome = json.loads((await h.ws.receive(timeout=3)).data)
    check("the paired badge connects with its own key", welcome["type"] == "welcome", welcome)
    async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
        listed_dev = [d["device"] for d in (await r.json())["devices"]]
    async with http.post(f"http://127.0.0.1:{JV}/api/device", json={"device": paired["device"], "revoke": True}) as r:
        rv = r.status
    closed = await h.ws.receive(timeout=3)
    check("revoking a badge on the admin page closes its connection", paired["device"] in listed_dev and rv == 200
          and closed.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING), (rv, closed))
    h.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    try:
        await h.login("left-badge")
        refused = None
    except SystemExit as e:
        refused = str(e)
    check("a revoked badge cannot connect again", refused and "unknown device" in refused, refused)
    await h.ws.close()
    first, listed, msgs = await pair_once("111111", False)
    check("pairing: a declined request gets no key", msgs and msgs[0]["type"] == "error"
          and "declined" in msgs[0]["message"], msgs)
    ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    await ws.send_str(json.dumps({"v": 1, "type": "pair", "node": "x", "code": "12ab"}))
    m = json.loads((await ws.receive(timeout=3)).data)
    check("pairing: a malformed code is refused", m["type"] == "error", m)
    await ws.close()
    async with http.post(f"http://127.0.0.1:{JV}/api/pair", json={"code": "999999", "approve": True}) as r:
        check("approving a code nobody asked for fails", r.status == 404, r.status)
    async with http.get(f"http://127.0.0.1:{JV}/api/status") as r:
        check("finished requests leave the list", (await r.json())["pairs"] == [])

    print("vision (look tool)")
    from PIL import Image
    from jarvis.camera import Camera
    card = Path("/tmp/jarvis_test_card.png")
    Image.new("RGB", (1600, 1200), (220, 30, 40)).save(card)
    vcfg = dict(ctx["cfg"]["vision"], source=f"file:{card}", save_last=True)
    ctx["camera"] = Camera(vcfg, "/tmp/jarvis_test_logs")
    ctx["vision"] = LLM(config.vision_llm(ctx["cfg"]), http)
    ctx["server_caps"] = {"camera"}
    n0, v0 = len(fake["llm_requests"]), len(fake["vision_requests"])
    h = await sim("--text", "What do you see?").run()
    m = h.metrics[-1]
    vr = fake["vision_requests"][v0:]
    check("eyes: a request that needs eyes gets the picture in its first LLM call (one call, no tool)",
          "red card" in m["reply"] and len(fake["llm_requests"]) - n0 == 1 and len(vr) == 1
          and not m["tools"] and "ms" in m.get("eyes", {}), (m.get("reply"), len(fake["llm_requests"]) - n0, m.get("eyes")))
    check("eyes: the picture is scaled to max_side before it is sent",
          vr and max(vr[0]["size"]) == vcfg["max_side"], vr and vr[0]["size"])
    sysmsg = fake["llm_requests"][n0]["messages"][0]["content"]
    check("the system prompt mentions the camera only when vision is on", "webcam" in sysmsg, sysmsg[-200:])

    n0, v0 = len(fake["llm_requests"]), len(fake["vision_requests"])
    h = await sim("--text", "Describe the room for me.").run()
    m = h.metrics[-1]
    check("look fallback: no eyes guessed, the model calls look; answer spoken directly (tool round + vision call)",
          "eyes" not in m and m.get("fast_path") == "look" and "red card" in m["reply"]
          and len(fake["llm_requests"]) - n0 == 2 and len(fake["vision_requests"]) - v0 == 1,
          (m.get("fast_path"), m.get("reply"), len(fake["llm_requests"]) - n0))
    check("look: timings recorded", all(k in m.get("look", {}) for k in ("capture_ms", "first_text_ms", "vision_ms")),
          m.get("look"))
    check("save_last keeps the picture for debugging", Path("/tmp/jarvis_test_logs/last_look.jpg").exists())
    hist = ctx["histories"]["main/sim-helmet"][-4:]
    check("look: history keeps the answer as text, never the image",
          hist[-1]["role"] == "assistant" and "red card" in hist[-1]["content"]
          and not any(isinstance(x.get("content"), list) for x in ctx["histories"]["main/sim-helmet"]), hist)

    print("eyes early: the camera starts while the wearer is still talking")
    pcm = (0.1 * 32767 * np.sin(2 * math.pi * 200 * np.arange(16000 * 2) / 16000)).astype("<i2").tobytes()
    wav2 = Path("/tmp/jarvis_test_2s.wav")
    wav2.write_bytes(audio.pcm_to_wav(pcm, 16000))
    fake["asr_rule"] = (1.9, "你看看我手里", "你看看我手里拿的是什么")
    a0, v0, p0 = len(fake["asr_calls"]), len(fake["vision_requests"]), len(fake["prefill_requests"])
    h = await sim("--wav", str(wav2)).run()                 # real time: 2 s of speech
    m = h.metrics[-1]
    calls = fake["asr_calls"][a0:]
    check("partial transcripts while talking start the camera; the final turn uses that frame",
          m.get("eyes_early") and "ms" in m.get("eyes", {}) and len(calls) >= 2 and min(calls) < 1.9
          and len(fake["vision_requests"]) - v0 == 1, (m.get("eyes_early"), m.get("eyes"), calls))
    pre = [b for b in fake["prefill_requests"][p0:] if isinstance(b["messages"][-1].get("content"), list)]
    real = fake["vision_requests"][-1]["body"]["messages"]
    check("the early frame is prefilled while the wearer talks; the turn's prompt extends it exactly",
          pre and real[:len(pre[-1]["messages"])] == pre[-1]["messages"]
          and real[len(pre[-1]["messages"])] == {"role": "user", "content": "你看看我手里拿的是什么"},
          (len(pre), [x["role"] for x in real[-3:]]))
    hist = ctx["histories"]["main/sim-helmet"]
    check("the frame is not kept in the history", not any(isinstance(x.get("content"), list) for x in hist))
    fake["asr_rule"] = (1.9, "你看看", "把面罩合上")             # the guess was wrong
    v0 = len(fake["vision_requests"])
    h = await sim("--wav", str(wav2)).run()
    m = h.metrics[-1]
    check("a wrong early guess is dropped: no picture is sent",
          "eyes" not in m and len(fake["vision_requests"]) == v0 and h.cmds == [("visor_set", {"open": False})],
          (m.get("eyes"), h.cmds))
    fake["asr_rule"] = None

    ctx["camera"] = Camera(dict(vcfg, source="file:/tmp/no_such_picture.png"), "/tmp/jarvis_test_logs")
    n0 = len(fake["llm_requests"])
    h = await sim("--text", "你看看我手里拿的是什么").run()
    m = h.metrics[-1]
    check("camera failure: no vision call; the LLM explains the error",
          not m.get("fast_path") and len(fake["llm_requests"]) - n0 == 2 and "camera" in m["reply"],
          (m.get("reply"), len(fake["llm_requests"]) - n0))

    print("helmet camera (the crown turret's): preferred over the webcam")
    green = Path("/tmp/jarvis_test_green.png")
    Image.new("RGB", (640, 480), (30, 200, 60)).save(green)
    n0, v0 = len(fake["llm_requests"]), len(fake["vision_requests"])
    h = await sim("--text", "What do you see?", "--turret", "--camera", str(green)).run()
    m = h.metrics[-1]
    sysmsg = fake["llm_requests"][n0]["messages"][0]["content"]
    check("eyes from the helmet: camera_snap answered, its picture reaches the model",
          ("camera_snap", {}) in h.cmds and "green card" in m["reply"] and len(fake["vision_requests"]) - v0 == 1,
          (h.cmds, m.get("reply")))
    check("the prompt describes the turret camera, not the webcam",
          "crown turret" in sysmsg and "it sees where the turret points" in sysmsg and "webcam" not in sysmsg,
          sysmsg[-300:])
    h = await sim("--text", "Describe the room for me.", "--turret", "--camera", str(green)).run()
    m = h.metrics[-1]
    check("look through the helmet camera", m.get("fast_path") == "look" and "green card" in m["reply"]
          and ("camera_snap", {}) in h.cmds, (m.get("fast_path"), m.get("reply"), h.cmds))
    v0 = len(fake["vision_requests"])
    h = await sim("--text", "Turn the turret to the left and tell me what you see there.", "--turret",
                  "--camera", str(green)).run()
    m = h.metrics[-1]
    names = [c[0] for c in h.cmds]
    check("turn the turret and look: no picture before it turns; aim, then a picture, then the answer",
          names == ["turret_aim", "camera_snap"] and m.get("fast_path") == "aim+look" and "green card" in m["reply"]
          and len(fake["vision_requests"]) - v0 == 1, (names, m.get("fast_path"), m.get("reply")))
    h = await sim("--text", "Is today a good day for a bike ride?", "--turret", "--camera", str(green)).run()
    m = h.metrics[-1]
    check("it said it would look and did not call look: Jarvis looks and answers",
          m.get("fast_path") == "promise+look" and "green card" in m["reply"] and ("camera_snap", {}) in h.cmds
          and m["reply"].startswith("Let me take a look"), (m.get("fast_path"), m.get("reply"), h.cmds))
    from jarvis.turn import promises_to_look
    check("promise detection: short announcements only",
          promises_to_look("我先看看外面的情况。") and promises_to_look("Let me take a look.")
          and not promises_to_look("It looks sunny, a fine day for a ride.") and not promises_to_look("好的，马上合上面罩。")
          and not promises_to_look("我看看" + "，" * 90))
    h = await sim("--text", "Point the turret right.", "--turret", "--camera", str(green)).run()
    m = h.metrics[-1]
    check("only turning the turret: no picture", [c[0] for c in h.cmds] == ["turret_aim"] and m.get("fast_path") == "ack",
          (h.cmds, m.get("fast_path")))
    print("one helmet, several nodes: the badge speaks, the turret node has the turret and camera")
    mb = sim("--text", "x", "--turret", "--camera", str(green))
    mb.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    await mb.login("turret")
    mb_reader = asyncio.create_task(mb.reader())
    v0 = len(fake["vision_requests"])
    h = await sim("--text", "Turn the turret to the left and tell me what you see there.").run()
    m = h.metrics[-1]
    check("turret and camera commands go to the node that has them",
          [c[0] for c in mb.cmds] == ["turret_aim", "camera_snap"] and not h.cmds
          and m.get("fast_path") == "aim+look" and "green card" in m["reply"]
          and len(fake["vision_requests"]) - v0 == 1, (mb.cmds, h.cmds, m.get("fast_path"), m.get("reply")))
    h = await sim("--text", "close the visor").run()
    n0 = len(fake["llm_requests"])
    await sim("--text", "你好").run()
    tool_names = [t["function"]["name"] for t in fake["llm_requests"][n0].get("tools", [])]
    check("the speaking node's own parts stay with it; the others' tools are offered too",
          ("visor_set", {"open": False}) in h.cmds and "turret_aim" in tool_names
          and not any(c[0] == "visor_set" for c in mb.cmds), (h.cmds, tool_names))
    await mb.ws.close()
    mb_reader.cancel()
    await asyncio.sleep(0.2)
    n0 = len(fake["llm_requests"])
    await sim("--text", "你好").run()
    tool_names = [t["function"]["name"] for t in fake["llm_requests"][n0].get("tools", [])]
    check("turret gone: its tools are gone", "turret_aim" not in tool_names, tool_names)
    # another helmet (here: named in the hello) is never mixed in, and a node connects once
    other = sim("--text", "x", "--turret", "--camera", str(green))
    other.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    await other.login("turret", helmet="bench")
    other_reader = asyncio.create_task(other.reader())
    await asyncio.sleep(0.2)
    n0 = len(fake["llm_requests"])
    await sim("--text", "你好").run()
    tool_names = [t["function"]["name"] for t in fake["llm_requests"][n0].get("tools", [])]
    check("a turret of another helmet is not part of this one", "turret_aim" not in tool_names, tool_names)
    second = sim("--text", "x", "--turret")
    second.ws = await http.ws_connect(f"ws://127.0.0.1:{JV}/helmet")
    await second.login("turret", helmet="bench")
    second_reader = asyncio.create_task(second.reader())
    for _ in range(40):
        if other.ws.closed:
            break
        await asyncio.sleep(0.05)
    bench = [x for x in ctx["sessions"].values() if x.helmet == "bench"]
    check("the same node connecting again replaces the older connection, which is told why",
          other.ws.closed and len(bench) == 1 and any(e.get("type") == "error" and e.get("message", "").startswith("replaced")
                                                     for e in other.events), (other.ws.closed, len(bench)))
    await second.ws.close()
    for t in (other_reader, second_reader):
        t.cancel()

    bad = Path("/tmp/jarvis_test_bad.txt")
    bad.write_text("not a picture")
    from jarvis.camera import HelmetCamera, CameraError

    class FakeSess:
        def __init__(self, res):
            self.res = res

        async def call(self, name, args, timeout=6.0):
            return self.res
    errs = []
    for res in ({"ok": False, "error": "lens covered"}, {"ok": True, "result": {"jpg": "@@@"}},
                {"ok": True, "result": {"jpg": base64.b64encode(b"GIF89a....").decode()}},
                {"ok": True, "result": "x"}):
        try:
            await HelmetCamera(FakeSess(res)).capture()
        except CameraError as e:
            errs.append(str(e))
    check("helmet camera: errors, damaged and non-JPEG pictures are refused", len(errs) == 4, errs)
    saved_vision = ctx.pop("vision")
    n0 = len(fake["llm_requests"])
    await sim("--text", "你好", "--camera", str(green)).run()
    req = fake["llm_requests"][n0]
    check("a helmet camera without a vision model: no look tool",
          "look" not in [t["function"]["name"] for t in req.get("tools", [])])
    ctx["vision"] = saved_vision

    ctx.pop("server_caps")
    n0 = len(fake["llm_requests"])
    await sim("--text", "你好").run()
    req = fake["llm_requests"][n0]
    check("vision off: no look tool and no camera in the prompt",
          "look" not in [t["function"]["name"] for t in req.get("tools", [])]
          and "webcam" not in req["messages"][0]["content"])

    await http.close()
    await jr.cleanup()
    await fr.cleanup()


if __name__ == "__main__":
    t = time.time()
    unit()
    asyncio.run(e2e())
    bad = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed in {time.time() - t:.1f}s")
    sys.exit(1 if bad else 0)
