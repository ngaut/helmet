"""One conversation turn: ASR -> LLM (possibly several tool rounds) -> sentence-by-sentence TTS -> helmet."""
import asyncio
import base64
import json
import logging
import re
import time

from . import protocol as P
from .helmet import Helmet
from . import grants, scripts, standing, tools

log = logging.getLogger("jarvis.turn")

SYSTEM_PROMPT = """You are {name}, the voice assistant built into a smart helmet, modelled on JARVIS from Iron Man.
- How you sound: a composed, capable assistant. Polite and understated, matter-of-fact, warm without gushing; a light dry remark only when the moment invites it. Never describe your own personality, tone or style: just speak that way. Asked who you are, give your name and what you can do on this helmet.
- Everything you say is read aloud. Speak English by default; if the user speaks another language, reply in that language, in its natural spoken phrasing rather than translated English. Keep it conversational, usually 1 to 3 sentences. Plain sentences only: no lists, Markdown, emoji, dashes, brackets or ellipses.
- Answer exactly what was asked, nothing extra. For the time, say the spoken form the status note gives in brackets ("It's 10:03 pm.", "晚上十点零三分。"); the date or the weekday only when asked.
- When the user asks you to operate the helmet, call the tool and say nothing yourself: the helmet announces the action. Never say you did something without calling its tool. If an action fails, you will be asked to explain; then say why.
- You are a voice assistant and every second counts: keep your private reasoning to one short line, then act or answer.
- Battery, visor position and the local time are in the live status note just before the user's words: answer such questions from it directly, without a tool.
- A camera picture may come right before the user's message, marked "(camera, just now)": it is what the camera sees right now. If the question needs eyes, answer from it in a sentence or two, naming what matters rather than every object; otherwise ignore it. Do not assume a person in view is the user (it may be anyone): say "a person" or "someone", and do not remark on their looks (hair, face, body) unless asked. Never guess who a person is from their face. Without a picture, call look for anything you would need to see (what is in front of you, what they hold or wear, reading text); its answer is spoken to the user directly. Never only say that you will look or check ("let me take a look", "我先看看"): call look in the same reply, or answer without it.
- Do not make things up.
- This helmet currently has: {parts}. Never mention, or offer to control, parts that are not installed.
- When replying in another language, translate the part names too; do not mix languages."""

# Tools that change something on the helmet. When all of them succeed and Jarvis already said
# something with the call, the turn ends there: no second LLM call just to say "done".
ACTION_TOOLS = {"visor_set", "badge_face", "turret_aim", "turret_home", "badge_program", "badge_show",
                "badge_face_style"}
SPOKEN_RESULT = {"badge_program", "badge_face_style"}   # said early, and then the LLM says how it went

_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
MOOD_ZH = {"neutral": "平静", "happy": "开心", "sad": "难过", "angry": "生气", "surprised": "惊讶",
           "sleepy": "犯困", "thinking": "思考", "love": "爱心"}


def _ack_one(name, args, zh):
    """Spoken while the part is still moving, so in the progressive."""
    if name == "visor_set":
        if args.get("open"):
            return "正在打开面罩。" if zh else "Opening the visor."
        return "正在合上面罩。" if zh else "Closing the visor."
    if name == "badge_face":
        mood = str(args.get("mood", ""))
        return f"表情换成{MOOD_ZH.get(mood, mood)}。" if zh else f"Face set to {mood}."
    if name == "turret_aim":
        return "炮塔转向中。" if zh else "Aiming the turret."
    if name == "turret_home":
        return "炮塔回正中。" if zh else "Centering the turret."
    if name == "badge_face_style":
        a = args.get("action")
        if a == "make":
            return "好，我来设计这个表情风格。" if zh else "Designing that face style."
        if a == "use":
            return "正在换表情风格。" if zh else "Switching the face style."
        return None
    if name == "badge_program":
        if args.get("reset"):
            return "正在恢复徽章。" if zh else "Resetting the badge."
        return "好，我给徽章写个程序。" if zh else "Writing a program for the badge."
    return None


def quick_ack(text, calls):
    """A short spoken confirmation of action tools, in the user's language, said as soon as the
    commands go out (while the visor is still moving). The LLM (Inkling) never speaks alongside a
    tool call, and a second LLM round just to say "done" costs about a second; if a part then
    reports a failure, that second round happens and explains it."""
    zh = bool(_CJK.search(text or ""))
    parts = []
    for c in calls:
        try:
            args = json.loads(c["arguments"] or "{}")
        except (TypeError, ValueError):
            args = {}
        part = _ack_one(c["name"], args if isinstance(args, dict) else {}, zh)
        if part is None:
            return None
        if part not in parts:
            parts.append(part)
    return ("" if zh else " ").join(parts) or None


PART_NAMES = {"visor": "a visor that opens and closes", "face": "face displays on the ear badges",
              "script": "ear badges that run small programs you can write for them (badge_program)",
              "battery": "a battery", "turret": "a crown turret (laser disabled)",
              "camera": "a camera (for now the home computer's webcam, so you only see what is in front of that computer)"}
HELMET_CAMERA = ("a camera on the crown turret: it sees where the turret points, so turn the turret "
                 "first (turret_aim) to look elsewhere")
CAMERA_WHERE = {False: "For now it is the webcam of the home computer.",
                True: "It is the camera on the helmet's crown turret; it sees where the turret points."}


def camera_where(hv):
    """Where the picture comes from, for the vision model: the webcam, or the turret camera and
    where the turret points (so "on my left" can be told apart from the picture's left)."""
    if "camera" not in hv.caps:
        return CAMERA_WHERE[False]
    st = hv.state
    tu = st.get("turret") if isinstance(st.get("turret"), dict) else {}
    try:
        yaw, pitch = float(tu.get("yaw", 0)), float(tu.get("pitch", 0))
    except (TypeError, ValueError):
        yaw = pitch = 0.0
    side = "straight ahead" if abs(yaw) < 5 else f"{abs(yaw):.0f} degrees to the wearer's {'right' if yaw > 0 else 'left'}"
    tilt = "" if abs(pitch) < 5 else f", {abs(pitch):.0f} degrees {'up' if pitch > 0 else 'down'}"
    return (CAMERA_WHERE[True] + f" It points {side}{tilt}; the picture is about 55 degrees wide, "
            "its left and right are the wearer's left and right.")


def effective_caps(sess, ctx):
    """What Jarvis may use for this helmet: its own caps and the server's (the webcam). A camera
    is only offered when a vision model is configured to look through it."""
    caps = Helmet(ctx, sess).caps | set(ctx.get("server_caps") or ())
    if not ctx.get("vision"):
        caps.discard("camera")
    return caps


def camera_for(sess, ctx):
    """The helmet's own camera when it has one, else the server's webcam; None without vision."""
    if not ctx.get("vision"):
        return None
    hv = Helmet(ctx, sess)
    if "camera" in hv.caps:
        from .camera import HelmetCamera
        return HelmetCamera(hv)
    return ctx.get("camera") if "camera" in (ctx.get("server_caps") or ()) else None

VISION_PROMPT = """You are {name}, the voice assistant of a smart helmet, modelled on JARVIS from Iron Man: composed, understated, matter-of-fact.
You are looking through a camera. {where}
- Answer the user's question from the picture. Everything you say is read aloud: 1 to 3 short sentences in plain spoken phrasing, no lists, Markdown, emoji, dashes or brackets. Mention what matters for the question, not every detail.
- Reply in the language the user spoke in.
- Only describe what you can actually see. If the picture is too dark, blurry or does not show what was asked, say so.
- Do not assume a person in view is the user (it may be anyone): say "a person" or "someone", and do not remark on their looks (hair, face, body) unless asked.
- Do not guess who a person is from their face."""

END_CHARS = set("。！？!?；;\n")
SOFT_CHARS = set("，,、：:")
MD_RE = re.compile(r"[*#`>_~|]+")
NON_BMP_RE = re.compile(r"[\U00010000-\U0010FFFF]")       # emoji etc.


DASH_RE = re.compile(r"\s*(?:—+|–|--+|…+|\.\.\.)\s*")       # read as odd pauses or not at all


def _pause(m):
    """A dash or ellipsis becomes the comma a speaker would pause at."""
    before = m.string[m.start() - 1] if m.start() else ""
    return "，" if _CJK.match(before or " ") else ", "


def speakable(s):
    s = NON_BMP_RE.sub("", MD_RE.sub("", s))
    s = DASH_RE.sub(_pause, s).lstrip(" ,，")
    return re.sub(r"\s+", " ", s).strip()


class Splitter:
    """Cut streamed text into sentences. The first sentence may also be cut at a comma once it is
    long enough, so Jarvis starts speaking sooner (thresholds in characters: CJK text packs more
    speech per character than English)."""

    def __init__(self, first_soft_cjk=8, first_soft_latin=24):
        self.buf = ""
        self.first = True
        self.first_soft_cjk, self.first_soft_latin = first_soft_cjk, first_soft_latin

    def _soft_ok(self):
        cjk = sum(1 for ch in self.buf if "\u3000" <= ch <= "\u9fff")
        return len(self.buf) >= (self.first_soft_cjk if cjk * 2 >= len(self.buf) else self.first_soft_latin)

    def feed(self, text):
        out = []
        for ch in text:
            self.buf += ch
            cut = ch in END_CHARS or (ch == "." and len(self.buf) > 1 and not self.buf[-2].isdigit())
            if ch in "?!" and len(self.buf) < 3:                    # lone "?!" stays with the next text
                cut = False
            if not cut and self.first and ch in SOFT_CHARS and self._soft_ok():
                cut = True
            if cut:
                s = speakable(self.buf)
                if len(s) >= 2:
                    out.append(s)
                    self.buf = ""
                    self.first = False
        return out

    def flush(self):
        s = speakable(self.buf)
        self.buf = ""
        return [s] if s else []


def is_chinese(text):
    han = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    return han * 3 >= max(1, len(text.strip()))


def pick_thought(llm_cfg, text):
    """The finished thought for this reply (config [llm] thought / thought_zh), or ""."""
    if is_chinese(text) and llm_cfg.get("thought_zh"):
        return llm_cfg["thought_zh"]
    return llm_cfg.get("thought") or ""


def system_prompt(cfg, caps, helmet_camera=False):
    if cfg["jarvis"]["system_prompt"]:
        return cfg["jarvis"]["system_prompt"]
    names = dict(PART_NAMES, camera=HELMET_CAMERA) if helmet_camera else PART_NAMES
    parts = ", ".join(names[c] for c in sorted(caps) if c in names) or "no controllable parts"
    return SYSTEM_PROMPT.format(name=cfg["jarvis"]["name"], parts=parts)


async def run_turn(sess, ctx, text=None, pcm=None, eyes=None, origin="wearer", allowed=None):
    """eyes: a camera capture the gateway already started while the wearer was talking, because
    a partial transcript asked for eyes. Used if the final transcript still does, else dropped.
    origin: who started the turn: "wearer", "standing" (an instruction the wearer gave earlier) or
    "program" (a badge program's tell(): its tools are what `allowed` permits, grants.py)."""
    allowed = frozenset(grants.PERMS if allowed is None else allowed)
    grants.origin.set((origin, allowed))                     # (this turn's task: tools.execute checks it)
    cam_ok = "camera" in allowed
    cfg, asr, llm, tts = ctx["cfg"], ctx["asr"], ctx["llm"], ctx["tts"]
    t0 = time.monotonic()
    m = {"input": "text" if text is not None else "audio"}

    def mark(k):
        if k not in m:
            m[k] = round((time.monotonic() - t0) * 1000)

    queue: asyncio.Queue = asyncio.Queue()
    speaker = None
    replies = []
    new = []
    try:
        await sess.set_phase("thinking")
        if text is None:
            m["audio_s"] = round(len(pcm) / (2 * P.AUDIO_RATE), 2)
            text = await asr.transcribe(pcm)
            mark("asr_ms")
        text = (text or "").strip()
        await sess.send(P.TRANSCRIPT, text=text)
        if not text:
            return
        m["transcript"] = text
        cam = camera_for(sess, ctx)
        hv = Helmet(ctx, sess)
        if eyes and (not wants_eyes(text) or aims_turret(hv, text)):
            eyes.cancel()                                    # the partial guess was wrong, or the
            eyes = None                                      # camera is about to turn elsewhere
        elif eyes:
            m["eyes_early"] = True
        elif cam and cam_ok and wants_eyes(text) and not aims_turret(hv, text):
            eyes = asyncio.create_task(_snap(cam))

        async def speak():
            while True:
                s = await queue.get()
                if s is None:
                    break
                await sess.send(P.REPLY, text=s)
                async for chunk in tts.synth(s):
                    mark("first_audio_ms")
                    await sess.set_phase("speaking")
                    await sess.send_audio(chunk)
                queue.task_done()
            await sess.send(P.AUDIO_END)

        speaker = asyncio.create_task(speak())
        splitter = Splitter()

        def say(s):
            mark("first_sentence_ms")
            replies.append(s)
            queue.put_nowait(s)

        async def heard():
            """Before badge_ask: what was said so far plays to its end; then Jarvis waits (idle: the
            badge shows the question instead of the talking face)."""
            for s in splitter.flush():
                say(s)
            await queue.join()
            await asyncio.sleep(max(0.0, getattr(sess, "_play_until", 0.0) - time.monotonic()))
            await sess.send(P.AUDIO_END)
            await sess.set_phase("idle")

        def on_text(piece):
            mark("llm_first_ms")
            for s in splitter.feed(piece):
                say(s)

        caps = effective_caps(sess, ctx)
        system = system_prompt(cfg, caps, "camera" in hv.caps)
        # The status note is kept in the history too, so that every prompt extends the previous one
        # exactly: Splash reuses its cached prompt state only for a strict prefix.
        # A spoken turn uses the note prewarm made when the wearer started talking, so the prompt
        # matches what was prefilled even if the minute changed since.
        status_text = getattr(sess, "turn_status", None) if pcm is not None else None
        sess.turn_status = None
        status = {"role": "system", "content": status_text or live_status(hv, caps)}
        agreed = grants.confirm(ctx, sess.helmet, text) if origin == "wearer" else None
        if agreed:                                   # a permission Jarvis asked for: the wearer's answer
            status["content"] += " " + agreed
        new = [status, {"role": "user", "content": text}]   # what history keeps: text only
        seen = []                                            # the camera frame, sent but not kept
        if eyes:
            frame = await eyes
            m["eyes"] = {k: v for k, v in frame.items() if k != "jpg"}
            if "jpg" in frame:
                m["eyes"]["kb"] = len(frame["jpg"]) // 1024
                seen = [eyes_message(frame)]
        tool_list = [t for t in tools.schemas(caps) if t["function"]["name"] not in STATUS_TOOLS] \
            + scripts.command_schemas(hv)              # what the badges' scripts added (command())
        if origin == "program":                        # a program's turn: its own permissions, no more
            tool_list = [t for t in tool_list if grants.tool_ok(t["function"]["name"], allowed)]
        thought = pick_thought(cfg["llm"], text)
        m["tools"] = []
        done = False
        local = None if eyes or origin == "program" else local_command(text, caps, cfg["jarvis"]["name"])
        if local:                                            # no LLM: run it, say it, done
            calls = [{"id": f"local_{i}", "name": n, "arguments": json.dumps(a)} for i, (n, a) in enumerate(local)]
            ack = quick_ack(text, calls)
            say(ack)
            new.append({"role": "assistant", "content": ack, "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in calls]})
            ok = True
            for c in calls:
                t1 = time.monotonic()
                result = await tools.execute(hv, c["name"], c["arguments"])
                ok &= bool(result.get("ok"))
                m["tools"].append({"name": c["name"], "args": c["arguments"], "ok": result.get("ok"),
                                   "ms": round((time.monotonic() - t1) * 1000)})
                new.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, ensure_ascii=False)})
            m["local"] = True
            if ok:
                m["fast_path"] = "local"
            done = ok                                        # a failure goes to the LLM to explain
        for _ in range(0 if done else 4):                   # at most 4 tool rounds
            messages = [{"role": "system", "content": system}] + sess.history + [status] + seen + new[1:]
            st = {}
            content, calls = await llm.stream(messages, tool_list, on_text, st, thought)
            tm = st.get("timings") or {}
            m.setdefault("rounds", []).append({"ms": round((time.monotonic() - t0) * 1000), "said": len(content or ""),
                                               "calls": len(calls), "reasoning": st.get("reasoning_chars", 0),
                                               "prompt": tm.get("prompt_n"), "cached": tm.get("cache_n")})
            for s in splitter.flush():
                say(s)
            splitter.first = False
            # The thought goes back as the reply's reasoning: it renders as the tokens the model
            # read, so the next prompt extends this one and Splash resumes from its cache. Reasoning
            # the model added of its own is left out, as before: sent back, it made the model reason
            # in more and more later turns.
            msg = {"role": "assistant", "content": content or ""}
            if thought:
                msg["reasoning_content"] = thought
            if calls:
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": c["name"], "arguments": c["arguments"] or "{}"}}
                                     for c in calls]
            new.append(msg)
            if not calls:
                # It said it would look but did not call look ("我先看看外面的情况。", seen in 4 of 5
                # answers to a weather question with either Inkling): keep the promise.
                if (not seen and cam_ok and promises_to_look(content) and "camera" in hv.caps
                        and camera_for(sess, ctx)):
                    result = await look(ctx, sess, text, json.dumps({"question": text}), on_text, m)
                    for s in splitter.flush():
                        say(s)
                    m["tools"].append({"name": "look", "args": "(promised)", "ok": result.get("ok")})
                    if result.get("ok"):
                        m["fast_path"] = "promise+look"
                        msg["content"] = ((content or "").strip() + " " + result["answer"]).strip()
                break
            results = []
            looked = None
            early = None
            # No "turning the turret" when it only "turns" to where it already points to look there
            # (asked what is in front, the model often aims at straight ahead first): just answer.
            if (not (content or "").strip() and all(c["name"] in ACTION_TOOLS for c in calls)
                    and not (asks_to_see(text) and "camera" in hv.caps and aims_where_it_is(hv, calls))):
                early = quick_ack(text, calls)
                if early:                                    # say it now; the motors take a while
                    say(early)                               # (the history keeps the call as generated)
            for c in sorted(calls, key=lambda c: c["name"] == "look"):     # actions first, then look
                t1 = time.monotonic()
                if c["name"] == "look" and not cam_ok:
                    result = {"ok": False, "error": "a conversation the badge program started may not use look"}
                elif c["name"] == "look" and seen:
                    result = {"ok": False, "error": "the camera picture is already in the conversation, right "
                                                    "before the user's message; answer from it"}
                elif c["name"] == "look":
                    if not replies:
                        splitter.first = True                 # the answer is the first thing said
                    result = await look(ctx, sess, text, c["arguments"], on_text, m)
                    for s in splitter.flush():
                        say(s)
                    if result.get("ok"):
                        looked = result["answer"]
                else:
                    if c["name"] == "badge_ask":
                        await heard()
                    result = await tools.execute(hv, c["name"], c["arguments"])
                    if c["name"] == "badge_ask":
                        await sess.set_phase("thinking")
                results.append(result)
                m["tools"].append({"name": c["name"], "args": c["arguments"], "ok": result.get("ok"),
                                   "ms": round((time.monotonic() - t1) * 1000)})
                new.append({"role": "tool", "tool_call_id": c["id"],
                            "content": json.dumps(result, ensure_ascii=False)})
            turned = any(c["name"] in ("turret_aim", "turret_home") for c in calls)
            if (looked is None and turned and all(r.get("ok") for r in results)
                    and not any(c["name"] == "look" for c in calls) and "camera" in hv.caps
                    and cam_ok and asks_to_see(text) and camera_for(sess, ctx)):
                # The camera sits on the turret: once it has arrived, look where it now points
                # and answer, instead of only saying that the turret turned.
                if not replies:
                    splitter.first = True
                question = (f"{text} (the turret has already turned there as asked: do not talk about "
                            "turning it; answer about what the picture shows)")
                result = await look(ctx, sess, text, json.dumps({"question": question}), on_text, m)
                for s in splitter.flush():
                    say(s)
                m["tools"].append({"name": "look", "args": "(after aiming)", "ok": result.get("ok")})
                if result.get("ok"):
                    looked = result["answer"]
                    m["fast_path"] = "aim+look"
                    new.append({"role": "assistant", "content": looked})
                    break
            if looked is not None and all(r.get("ok") for r in results):
                m["fast_path"] = "look"                   # the vision answer was already spoken
                new.append({"role": "assistant", "content": looked})
                break
            if (all(c["name"] in ACTION_TOOLS - SPOKEN_RESULT for c in calls)
                    and all(r.get("ok") for r in results)):
                if early:
                    m["fast_path"] = "ack"                # acknowledged while it moved, and it worked
                    break
                if (content or "").strip():
                    m["fast_path"] = "llm"                # the model already acknowledged it
                    break
        mark("llm_done_ms")
        await queue.put(None)
        await speaker
        speaker = None
        mark("audio_sent_ms")
        _remember(sess, ctx, new)
        prewarm(sess, ctx)                                   # ready for the next question
        # Stay in this turn until the audio has played, so the helmet knows when to listen again.
        # A barge-in during this wait cancels the turn and flushes the rest (below).
        left = sess.audio_left()
        if left:
            await asyncio.sleep(left)
    except asyncio.CancelledError:
        m["cancelled"] = True
        await sess.flush_audio()
        if new and "audio_sent_ms" not in m:                 # keep what was said so far in the history
            _remember(sess, ctx, new[:2] + [{"role": "assistant", "content": "".join(replies) + "…"}]
                      if replies else new[:2])
        raise
    except Exception as e:
        log.exception("turn failed")
        m["error"] = str(e) or repr(e)
        await sess.send(P.ERROR, message=m["error"])
        if speaker and not speaker.done():
            speaker.cancel()
        try:                                       # let the wearer hear that something went wrong
            async for chunk in tts.synth(cfg["jarvis"]["error_phrase"]):
                await sess.send_audio(chunk)
            await sess.send(P.AUDIO_END)
        except Exception:
            pass
    finally:
        if speaker and not speaker.done():
            speaker.cancel()
        if eyes and not eyes.done():
            eyes.cancel()
        m["reply"] = "".join(replies)
        mark("total_ms")
        try:
            await sess.set_phase("idle")
            await sess.send(P.METRICS, **m)
        except Exception:
            pass
        ctx["log_turn"](sess, m)


# Plain helmet commands run without the LLM: matched whole (politeness allowed, nothing else),
# so "don't close the visor" or "should I close the visor?" still go to the LLM.
_POLITE_EN = r"^(?:(?:hey|ok|okay)\s+)?(?:jarvis[,\s]+)?(?:please\s+|can you\s+|could you\s+|would you\s+)?"
_VISOR_EN = re.compile(_POLITE_EN + r"(?P<verb>close|shut|lower|open|raise|lift)(?:\s+up|\s+down)?\s+(?:the\s+|my\s+)?visor"
                       r"(?P<mod>\s+(?:half\s?way|half|all the way|fully|completely))?(?:\s+please)?[\s.!?]*$", re.I)
_VISOR_ZH = re.compile(r"^(?:(?:嘿|hey)?\s*(?:jarvis|贾维斯)[，,\s]*)?(?:请|帮我|麻烦)?(?:把)?面罩(?:给我)?"
                       r"(?P<verb>合上|关上|关闭|放下|打开|掀开|抬起|升起)(?P<half>一半)?(?:来)?(?:吧|一下)?[。！!？?\s]*$", re.I)
_VISOR_ZH2 = re.compile(r"^(?:请|帮我)?(?P<verb>合上|关上|关闭|打开)面罩(?:吧)?[。！!\s]*$")
_HALF_ZH = re.compile(r"^(?:请|帮我)?(?:把)?面罩(?:打开一半|开一半|半开)(?:吧)?[。！!\s]*$")


def local_command(text, caps, name="Jarvis"):
    """[(tool, args)] for a plain visor command, else None. "Half open" goes to the LLM, which
    explains that the visor only opens or closes fully. A leading "<name>," is allowed."""
    if "visor" not in caps:
        return None
    t = (text or "").strip()
    if name and name.lower() != "jarvis":
        t = re.sub(rf"^((?:hey|ok|okay)\s+)?{re.escape(name)}[，,\s]+", r"\1", t, flags=re.I)
    if _HALF_ZH.match(t):
        return None
    m = _VISOR_EN.match(t)
    if m:
        if (m["mod"] or "").strip().lower().startswith("half"):
            return None
        return [("visor_set", {"open": m["verb"].lower() not in ("close", "shut", "lower")})]
    m = _VISOR_ZH.match(t) or _VISOR_ZH2.match(t)
    if m:
        if m.groupdict().get("half"):
            return None
        return [("visor_set", {"open": m["verb"] not in ("合上", "关上", "关闭", "放下")})]
    return None


STATUS_TOOLS = {"status_get", "time_now"}     # answered from the live status note instead
VISOR_STATES = ("closed", "open", "closing", "opening")   # the helmet's "visor" state field


_CN_DIGITS = "零一二三四五六七八九"


def _cn_number(n):
    if n < 10:
        return _CN_DIGITS[n]
    tens, ones = divmod(n, 10)
    return ("" if tens == 1 else _CN_DIGITS[tens]) + "十" + (_CN_DIGITS[ones] if ones else "")


def zh_time(hour, minute):
    """The time as said in Mandarin, e.g. 晚上十点零三分 (given ready-made in the status note: the
    model otherwise sometimes reasons its way to it)."""
    part = ("凌晨" if hour < 6 else "早上" if hour < 9 else "上午" if hour < 12 else "中午" if hour < 13
            else "下午" if hour < 18 else "晚上")
    h = hour % 12 or (0 if hour == 0 else 12)          # midnight is 凌晨零点
    hs = "两" if h == 2 else _cn_number(h)
    ms = "整" if minute == 0 else ("零" + _cn_number(minute) + "分" if minute < 10 else _cn_number(minute) + "分")
    return f"{part}{hs}点{ms}"


def live_status(hv, caps):
    """A short note sent just before the user's words: the helmet state and the time. Sent as a
    system message at the end, not in the system prompt, so the cached prompt prefix survives."""
    st, bits = hv.state, []
    if "battery" in caps and isinstance(st.get("battery"), (int, float)):
        bits.append(f"battery {st['battery']:.0f}%")
    if "visor" in caps and st.get("visor") in VISOR_STATES:
        bits.append(f"visor {st['visor']}")
    if "turret" in caps and isinstance(st.get("turret"), dict):
        tu = st["turret"]
        mode = tu.get("mode")
        bits.append(f"turret yaw {tu.get('yaw', 0)}, pitch {tu.get('pitch', 0)}"
                    + (f" ({mode})" if mode in ("tracking", "target lost") else ""))
    now = time.localtime()
    h12 = now.tm_hour % 12 or 12
    spoken = f"{h12}:{now.tm_min:02d} {'am' if now.tm_hour < 12 else 'pm'}; {zh_time(now.tm_hour, now.tm_min)}"
    bits.append(f"local time {now.tm_hour:02d}:{now.tm_min:02d} ({spoken}), " + time.strftime("%A %d %B %Y", now))
    for s in hv.nodes():                       # what the badges' programs report (status())
        if getattr(s, "script_status", None):
            bits.append(f"badge program: {s.script_status}")
        if getattr(s, "script_hash", None) and hasattr(hv, "ctx"):     # what it may do through Jarvis (grants.py)
            perms = grants.clean(grants.running(hv.ctx, s))
            bits.append("the badge program may use: " + (", ".join(perms) if perms else "nothing beyond the badge"))
    for s in hv.nodes():                       # what badge_show put on the screen
        line = scripts.widget_status(s) if getattr(s, "widget", None) else ""
        if line:
            bits.append(line)
    if hasattr(hv, "ctx") and "script" in caps:          # the face styles (badge_face_style's names)
        from . import faces
        kept = faces.titles(hv.ctx)
        if kept:
            cur = faces.current(hv.ctx)
            bits.append("badge face styles kept: " + ", ".join(kept) + "; in use: "
                        + (faces.title(hv.ctx, cur) if cur else "normal"))
    if hasattr(hv, "ctx") and hasattr(hv.sess, "helmet"):
        line = standing.status_line(hv)
        if line:
            bits.append(line)
    return "Live status (mention it only when asked): " + "; ".join(bits) + "."


# Requests that probably need eyes. On a match the camera starts at once, in parallel with
# everything else, and the frame goes into the first LLM request: one model call instead of
# tool call + capture + vision call. A false match costs a camera blink and ~0.3 s of image
# prefill; a miss falls back to the look tool.
_EYES_EN = re.compile(
    r"\b(see|seeing|look|looking|looks|watch|holding|hold|wearing|wear|read|reading|show|showing|"
    r"in front|colou?r|count|how many|recogni[sz]e|picture|photo|camera|what'?s (this|that)|"
    r"what is (this|that))\b", re.I)
_EYES_ZH = re.compile(r"看|瞧|拿着|手里|手上|穿着|戴着|读一下|念一下|读读|念念|这是什么|那是什么|这个是|颜色|几个|"
                      r"多少个|长什么样|摄像头|镜头|眼前|面前|前面|前边|跟前|对面|照片")


def wants_eyes(text):
    return bool(_EYES_EN.search(text or "") or _EYES_ZH.search(text or ""))


# Turning the turret (which carries the camera): a picture taken before it turns would show the
# wrong place, so no early eyes; after the turn, a request that asks about what is there gets a look.
_AIM_EN = re.compile(r"\bturret\b|\b(turn|point|aim|swing)\b.*\b(left|right|up|down|behind|around|back)\b", re.I)
_AIM_ZH = re.compile(r"炮塔|转向|转到|往左|往右|向左|向右|朝左|朝右|左边|右边|后面|抬高|放低")
_ASK_EN = re.compile(r"\b(what|which|who|describe|see|look|tell me|show me|read|is there|are there|any)\b", re.I)
_ASK_ZH = re.compile(r"什么|看|有没有|有几|描述|告诉我|是谁|哪")


def aims_turret(hv, text):
    return "turret" in hv.caps and bool(_AIM_EN.search(text or "") or _AIM_ZH.search(text or ""))


_PROMISE_EN = re.compile(r"\b(let me|i'?ll|i will|i'?m going to|going to)\s+(just\s+)?(take a (quick )?look|look|check|see "
                         r"what|have a look)\b", re.I)
_PROMISE_ZH = re.compile(r"(我|让我)(先|来|去)?(看看|看一下|看一眼|瞧瞧|查看一下)")


def promises_to_look(reply):
    """A reply that only announces looking: short, and says "let me look" / "我先看看"."""
    r = (reply or "").strip()
    return bool(r) and len(r) <= 80 and bool(_PROMISE_EN.search(r) or _PROMISE_ZH.search(r))


def aims_where_it_is(hv, calls, tol=2.0):
    """True if every call is turret_aim / turret_home to where the turret already points."""
    tu = hv.state.get("turret") if isinstance(hv.state.get("turret"), dict) else {}
    try:
        yaw, pitch = float(tu.get("yaw", 0)), float(tu.get("pitch", 0))
    except (TypeError, ValueError):
        return False
    for c in calls:
        if c["name"] == "turret_home":
            ty, tp = 0.0, 0.0
        elif c["name"] == "turret_aim":
            try:
                a = json.loads(c["arguments"] or "{}")
                ty, tp = float(a.get("yaw", 0)), float(a.get("pitch", 0))
            except (TypeError, ValueError, AttributeError):
                return False
        else:
            return False
        if abs(((ty - yaw + 180) % 360) - 180) > tol or abs(tp - pitch) > tol:
            return False
    return bool(calls)


def asks_to_see(text):
    return wants_eyes(text) or bool(_ASK_EN.search(text or "") or _ASK_ZH.search(text or ""))


async def _snap(cam):
    t0 = time.monotonic()
    try:
        jpg, size = await cam.capture()
        return {"jpg": jpg, "size": list(size), "ms": round((time.monotonic() - t0) * 1000)}
    except Exception as e:                      # reported in metrics; the turn goes on without eyes
        log.warning("camera: %s", e)
        return {"error": str(e), "ms": round((time.monotonic() - t0) * 1000)}


def _context(history, n=6):
    """Recent plain exchanges (no tool rounds) for the vision call, so follow-ups make sense."""
    plain = [{"role": h["role"], "content": h["content"]} for h in history
             if h["role"] in ("user", "assistant") and h.get("content") and not h.get("tool_calls")]
    return plain[-n:]


async def look(ctx, sess, text, arguments, on_text, m):
    """The look tool: grab a frame, ask the vision model, stream its answer straight to speech."""
    cam, vision, cfg = camera_for(sess, ctx), ctx.get("vision"), ctx["cfg"]
    info = m.setdefault("look", {})
    if not cam or not vision:
        return {"ok": False, "error": "no camera is configured"}
    try:
        args = json.loads(arguments) if isinstance(arguments, str) and arguments.strip() else (arguments or {})
        question = str(args.get("question") or text) if isinstance(args, dict) else text
    except json.JSONDecodeError:
        question = text
    t0 = time.monotonic()
    try:
        jpg, size = await cam.capture()
    except Exception as e:
        log.warning("camera: %s", e)
        return {"ok": False, "error": f"camera: {e}"}
    info.update(capture_ms=round((time.monotonic() - t0) * 1000), size=list(size), kb=len(jpg) // 1024)
    url = "data:image/jpeg;base64," + base64.b64encode(jpg).decode()
    messages = [{"role": "system", "content": VISION_PROMPT.format(name=cfg["jarvis"]["name"], where=camera_where(Helmet(ctx, sess)))}] \
        + _context(sess.history) + [{"role": "user", "content": [
            {"type": "text", "text": f'The user said: "{text}"\nWhat to look for: {question}'},
            {"type": "image_url", "image_url": {"url": url}}]}]
    t1 = time.monotonic()

    def first(piece):
        info.setdefault("first_text_ms", round((time.monotonic() - t1) * 1000))
        on_text(piece)

    try:
        answer, _ = await vision.stream(messages, None, first)
    except Exception as e:
        log.warning("vision model: %s", e)
        return {"ok": False, "error": f"the vision model failed: {str(e)[:200]}"}
    info["vision_ms"] = round((time.monotonic() - t1) * 1000)
    answer = (answer or "").strip()
    if not answer:
        return {"ok": False, "error": "the vision model returned nothing"}
    return {"ok": True, "answer": answer}


def eyes_message(frame):
    """The camera frame as a message of its own, just before the wearer's words: so that it can be
    prefilled while they are still talking (prewarm), and the turn only adds their words."""
    return {"role": "user", "content": [
        {"type": "text", "text": "(camera, just now)"},
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(frame["jpg"]).decode()}}]}


def prewarm(sess, ctx, frame=None, for_turn=False, delay=0.0):
    """Prefill the next prompt up to where the wearer's next words go: the system prompt, the
    history, a status note and, once an early camera frame is in, that frame. Splash then resumes
    the real request from there, so the turn only prefills the question and the thought. Measured
    on Splash 1.7.3: prefill costs about 90 ms plus 0.9 ms a token, and a turn otherwise prefills
    100-400 tokens (the previous reply, a local visor turn, the status note), a picture about 600
    more. Runs after every turn, when a helmet connects, when the wearer starts talking
    (for_turn: the turn then uses that same status note) and when an early frame arrives; skipped
    when nothing changed since the last one. A prefill already running delays a turn that starts
    meanwhile (Splash runs one prefill at a time), so the one at connect waits `delay` seconds and
    is dropped if the wearer is talking or a turn is running by then."""
    cfg = ctx["cfg"]
    if not cfg["llm"].get("prewarm", True) or not ctx.get("llm"):
        return None
    caps = effective_caps(sess, ctx)
    if frame is not None and getattr(sess, "turn_status", None):
        status_text = sess.turn_status
    else:
        status_text = live_status(Helmet(ctx, sess), caps)
    if for_turn:
        sess.turn_status = status_text
    status = {"role": "system", "content": status_text}
    key = (len(sess.history), json.dumps(sess.history[-1:], ensure_ascii=False), status_text,
           id(frame) if frame is not None else None)
    if sess.prewarmed == key:
        return None
    sess.prewarmed = key
    messages = [{"role": "system", "content": system_prompt(cfg, caps, "camera" in Helmet(ctx, sess).caps)}] + sess.history + [status]
    if frame is not None:
        messages.append(eyes_message(frame))
    elif not any(m.get("role") == "user" for m in messages):
        # Splash refuses a prompt without a user message (a fresh conversation: history empty).
        # A stand-in keeps everything before it, the system prompt and the status note, cached:
        # the turn's own user message starts at the same place.
        messages.append({"role": "user", "content": "."})
    tool_list = [t for t in tools.schemas(caps) if t["function"]["name"] not in STATUS_TOOLS] \
        + scripts.command_schemas(Helmet(ctx, sess))   # (the same list the turn will send)
    before = sess.prewarm_task

    async def run():
        if delay:
            await asyncio.sleep(delay)
            if sess.listening or (sess.turn_task and not sess.turn_task.done()):
                sess.prewarmed = None
                return
        if before and not before.done():
            try:
                await before                                 # one at a time, in order
            except BaseException:
                pass
        t0 = time.monotonic()
        try:
            tm = await ctx["llm"].prefill(messages, tool_list)
            log.debug("prewarm #%d: %s tokens, %s cached, %.0f ms", sess.id, tm.get("prompt_n"),
                      tm.get("cache_n"), (time.monotonic() - t0) * 1000)
        except Exception as e:
            sess.prewarmed = None
            log.warning("prewarm #%d failed (%d messages): %s", sess.id, len(messages), e)

    sess.prewarm_task = asyncio.create_task(run())
    return sess.prewarm_task


def _remember(sess, ctx, msgs):
    llm = ctx["cfg"]["llm"]
    sess.history = _trim(sess.history + msgs, llm.get("history_messages") or 0, llm.get("history_tokens") or 0)
    ctx.setdefault("histories", {})[sess.history_key] = sess.history      # survives reconnects


def _tokens(msg):
    """About how many tokens a message takes: a CJK character is about one, other text about four
    characters a token, plus the tool calls' arguments and a little per message."""
    text = msg.get("content")
    text = text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)
    for c in msg.get("tool_calls") or []:
        text += json.dumps(c, ensure_ascii=False)
    cjk = len(_CJK.findall(text))
    return cjk + (len(text) - cjk) // 4 + 4


def _trim(history, n=0, tokens=0):
    """Past n messages (0 = any number) or about `tokens` tokens (0 = any), drop to the newest half
    at once rather than one turn at a time: every cut changes the prompt right after the system
    prompt and so discards the server's prompt cache, which a cut every turn would do on every turn."""
    sizes = [_tokens(m) for m in history] if tokens else []
    if (not n or len(history) <= n) and (not tokens or sum(sizes) <= tokens):
        return history
    keep = max(n // 2, 2) if n and len(history) > n else len(history)
    if tokens:
        total, k = 0, 0
        for size in reversed(sizes):                         # the newest half of the budget
            if total + size > tokens // 2 and k >= 2:
                break
            total += size
            k += 1
        keep = min(keep, k)
    h = history[-keep:]
    while h and h[0]["role"] not in ("user", "system"):     # never start in the middle of a tool round
        h = h[1:]
    if h and h[0]["role"] == "user" and len(history) > len(h) and history[-len(h) - 1]["role"] == "system":
        h = [history[-len(h) - 1]] + h                      # keep a turn's status note with it
    return h
