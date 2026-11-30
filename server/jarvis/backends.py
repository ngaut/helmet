"""The three backends: speech recognition (ASR), the language model (LLM) and speech synthesis (TTS).
All of them are HTTP services:
- LLM: your existing OpenAI-compatible server (default 127.0.0.1:8000)
- ASR / TTS: mlx-audio's OpenAI-compatible server (default 127.0.0.1:8001)
mock / say / tone backends allow debugging without models.
"""
import asyncio
import json
import logging
import math
import os
import re
import shutil
import tempfile
import time

import aiohttp
import numpy as np

from . import audio
from .protocol import AUDIO_RATE

log = logging.getLogger("jarvis.backends")


# ---------------------------------------------------------------- ASR
class ASR:
    def __init__(self, cfg, http: aiohttp.ClientSession):
        self.c, self.http = cfg, http

    async def warmup(self):
        if self.c["backend"] != "mlx":
            return
        try:
            await self.transcribe(b"\0\0" * 8000)          # the first request loads the model
            log.info("ASR model ready")
        except Exception as e:
            log.warning("ASR warm-up failed (the model will load on the first utterance): %r", e)

    async def transcribe(self, pcm16k: bytes) -> str:
        if self.c["backend"] == "mock":
            return self.c["mock_text"]
        form = aiohttp.FormData()
        form.add_field("file", audio.pcm_to_wav(pcm16k, AUDIO_RATE), filename="turn.wav", content_type="audio/wav")
        form.add_field("model", self.c["model"])
        form.add_field("response_format", "json")
        if self.c.get("language"):
            form.add_field("language", self.c["language"])
        async with self.http.post(self.c["url"] + "/audio/transcriptions", data=form,
                                  timeout=aiohttp.ClientTimeout(total=self.c["timeout"])) as r:
            body = await r.text()
            if r.status != 200:
                raise RuntimeError(f"ASR server returned {r.status}: {body[:300]}")
        try:
            text = json.loads(body).get("text", "")
        except json.JSONDecodeError:
            text = body
        return clean_transcript(text)


def clean_transcript(text: str) -> str:
    # Qwen3-ASR sometimes prefixes the text with "language Chinese<asr_text>"
    text = re.sub(r"^\s*language\s+\w+\s*<asr_text>", "", text)
    return text.replace("<asr_text>", "").strip()


# ---------------------------------------------------------------- LLM
def late_system(messages, mode):
    """Jarvis puts the live status note in a system message late in the conversation (so the cached
    prompt before it survives). Some chat templates allow a system message only at the start
    (Qwen3.5's raises an error): mode "user" sends those as user messages instead."""
    if mode != "user":
        return messages
    return [m if i == 0 or m.get("role") != "system" else {**m, "role": "user"} for i, m in enumerate(messages)]


class LLM:
    def __init__(self, cfg, http: aiohttp.ClientSession):
        self.c, self.http = cfg, http

    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.c.get("api_key"):
            h["Authorization"] = "Bearer " + self.c["api_key"]
        return h

    async def prefill(self, messages, tools):
        """Have the server process a prompt now and keep it cached, generating one token: a later
        request that extends it then only prefills what it adds (Splash keeps a state at the last
        32-token page of every prompt). Returns the server's timings, if any."""
        body = {"model": self.c["model"], "messages": late_system(messages, self.c.get("late_system")), "max_tokens": 1,
                "temperature": self.c["temperature"]}
        if tools:
            body["tools"] = tools
        body.update(self.c.get("extra") or {})
        if self.c.get("priority"):
            body["priority"] = "background"            # never in the way of a turn
        async with self.http.post(self.c["url"] + "/chat/completions", json=body, headers=self._headers(),
                                  timeout=aiohttp.ClientTimeout(total=self.c["timeout"])) as r:
            if r.status != 200:
                raise RuntimeError(f"LLM server returned {r.status}: {(await r.text())[:200]}")
            return (await r.json()).get("timings") or {}

    async def stream(self, messages, tools, on_text, stats=None, thought="", overrides=None):
        """Streaming chat completion. Visible text is passed to on_text(str) as it arrives.
        Returns (full visible text, list of tool calls). stats, if given, gets reasoning_chars, the
        reasoning text, and the server's timings (prompt_n, cache_n) when it sends them.
        overrides: request fields that replace the configured ones (temperature, max_tokens)."""
        body = {
            "model": self.c["model"],
            "messages": late_system(messages, self.c.get("late_system")),
            "stream": True,
            "temperature": self.c["temperature"],
            "max_tokens": self.c["max_tokens"],
        }
        if tools:
            body["tools"] = tools
        body.update(self.c.get("extra") or {})
        if self.c.get("priority"):
            body["priority"] = self.c["priority"]
        body.update(overrides or {})
        if thought:                 # our template closes this thought before the model's reply
            body["chat_template_kwargs"] = {**(body.get("chat_template_kwargs") or {}), "jarvis_thought": thought}
        headers = self._headers()

        content, calls = [], {}
        finish = None
        think = _TagFilter()
        async with self.http.post(self.c["url"] + "/chat/completions", json=body, headers=headers,
                                  timeout=aiohttp.ClientTimeout(total=self.c["timeout"])) as r:
            if r.status != 200:
                raise RuntimeError(f"LLM server returned {r.status}: {(await r.text())[:300]}")
            async for raw in r.content:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if chunk.get("error"):
                    raise RuntimeError(f"LLM error: {chunk['error']}")
                if stats is not None and isinstance(chunk.get("timings"), dict):
                    stats["timings"] = chunk["timings"]          # Splash / llama-server: prompt_n, cache_n
                for ch in chunk.get("choices") or []:
                    finish = ch.get("finish_reason") or finish
                    d = ch.get("delta") or {}
                    if stats is not None:
                        r = d.get("reasoning_content") or d.get("reasoning") or ""
                        stats["reasoning_chars"] = stats.get("reasoning_chars", 0) + len(r)
                        if r:
                            stats["reasoning"] = stats.get("reasoning", "") + r
                    piece = d.get("content")                 # reasoning is not spoken
                    if piece:
                        visible = think.feed(piece)
                        if visible:
                            content.append(visible)
                            on_text(visible)
                    for tc in d.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                        slot["id"] = tc.get("id") or slot["id"]
                        fn = tc.get("function") or {}
                        slot["name"] += fn.get("name") or ""
                        slot["arguments"] += fn.get("arguments") or ""
        tail = think.flush()
        if tail:
            content.append(tail)
            on_text(tail)
        if finish == "length":
            log.warning("LLM output was cut off at max_tokens=%s (reasoning counts too); raise [llm] max_tokens",
                        self.c["max_tokens"])
        text = "".join(content)
        tool_calls = [calls[i] for i in sorted(calls)]
        if not tool_calls and think.captured:   # the server did not parse tool calls: fall back to the text
            _, tool_calls = _parse_inline_calls("".join(think.captured))
        for i, tc in enumerate(tool_calls):
            tc["id"] = tc["id"] or f"call_{i}"
        return text, tool_calls


class _TagFilter:
    """Streaming filter: <think>…</think> is dropped; <tool_call>…</tool_call> is not spoken
    but collected for fallback parsing."""
    TAGS = {"<think>": "</think>", "<tool_call>": "</tool_call>"}

    def __init__(self):
        self.buf, self.inside, self.captured = "", None, []

    def feed(self, s):
        self.buf += s
        out = []
        while True:
            if self.inside:
                close = self.TAGS[self.inside]
                j = self.buf.find(close)
                if j < 0:
                    return "".join(out)
                if self.inside == "<tool_call>":
                    self.captured.append(self.inside + self.buf[:j] + close)
                self.buf, self.inside = self.buf[j + len(close):], None
            else:
                hits = [(self.buf.find(t), t) for t in self.TAGS if self.buf.find(t) >= 0]
                if not hits:
                    k = self.buf.rfind("<")                     # the tail may be half a tag
                    partial = k >= 0 and any(t.startswith(self.buf[k:]) for t in self.TAGS)
                    cut = k if partial else len(self.buf)
                    out.append(self.buf[:cut])
                    self.buf = self.buf[cut:]
                    return "".join(out)
                j, tag = min(hits)
                out.append(self.buf[:j])
                self.buf, self.inside = self.buf[j + len(tag):], tag

    def flush(self):
        """End of stream: a held-back partial tag was really text; an unclosed tag is dropped."""
        out = "" if self.inside else self.buf
        self.buf, self.inside = "", None
        return out


INLINE_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def _parse_inline_calls(text):
    calls = []
    for m in INLINE_RE.finditer(text):
        try:
            obj = json.loads(m.group(1))
            args = obj.get("arguments", obj.get("parameters", {}))
            calls.append({"id": "", "name": obj["name"],
                          "arguments": args if isinstance(args, str) else json.dumps(args, ensure_ascii=False)})
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
    if calls:
        text = INLINE_RE.sub("", text).strip()
    return text, calls


# ---------------------------------------------------------------- TTS
class TTS:
    """synth(text) is an async generator yielding 16 kHz pcm16 chunks."""

    def __init__(self, cfg, http: aiohttp.ClientSession):
        self.c, self.http = cfg, http
        self.rate = cfg.get("sample_rate") or 0
        self._fallback_until = 0.0

    async def warmup(self):
        audio.resample(b"\0\0" * 480, 24000, AUDIO_RATE)          # import scipy now, not on the first sentence
        if self.c["backend"] != "mlx" or self.rate:
            return
        try:
            body = self._body("Hello.", stream=False, fmt="wav")    # also loads the model
            async with self.http.post(self.c["url"] + "/audio/speech", json=body,
                                      timeout=aiohttp.ClientTimeout(total=300)) as r:
                data = await r.read()
                if r.status != 200:
                    raise RuntimeError(data[:200])
            self.rate = audio.wav_rate(data)
            log.info("TTS sample rate %d Hz", self.rate)
        except Exception as e:
            self.rate = 24000
            log.warning("could not probe the TTS sample rate (%r); assuming 24000 Hz", e)

    def _body(self, text, stream, fmt):
        b = {"model": self.c["model"], "input": text, "response_format": fmt, "stream": stream,
             "lang_code": self.c["lang_code"], "streaming_interval": self.c["streaming_interval"]}
        if self.c.get("voice"):
            b["voice"] = self.c["voice"]
        if self.c.get("instruct"):
            b["instruct"] = self.c["instruct"]
        return b

    async def synth(self, text):
        be = self.c["backend"]
        if be == "tone":
            async for x in _tone(text):
                yield x
            return
        if be == "say":
            yield await _say(text, self.c["say_voice"])
            return
        if time.monotonic() < self._fallback_until:          # TTS server was unreachable: use say for a minute
            yield await _say(text, self.c["say_voice"])
            return
        if not self.rate:
            await self.warmup()
        try:
            async for x in self._mlx(text):
                yield x
        except aiohttp.ClientConnectorError as e:
            if not shutil.which("say"):
                raise RuntimeError(f"cannot reach the TTS server {self.c['url']}: {e}")
            log.warning("cannot reach the TTS server %s; using macOS say for now", self.c["url"])
            self._fallback_until = time.monotonic() + 60
            yield await _say(text, self.c["say_voice"])

    async def _mlx(self, text):
        rs = audio.StreamResampler(self.rate, AUDIO_RATE)
        async with self.http.post(self.c["url"] + "/audio/speech", json=self._body(text, True, "pcm"),
                                  timeout=aiohttp.ClientTimeout(total=self.c["timeout"])) as r:
            if r.status != 200:
                raise RuntimeError(f"TTS server returned {r.status}: {(await r.text())[:300]}")
            async for chunk in r.content.iter_any():
                out = rs.feed(chunk)
                if out:
                    yield out
        tail = rs.flush()
        if tail:
            yield tail


async def _tone(text):
    """Debug backend: an 80 ms beep per character."""
    n = max(1, len(text))
    t = np.arange(int(AUDIO_RATE * 0.08 * n)) / AUDIO_RATE
    y = (0.2 * 32767 * np.sin(2 * math.pi * 440 * t)).astype("<i2").tobytes()
    step = AUDIO_RATE // 5 * 2
    for i in range(0, len(y), step):
        await asyncio.sleep(0)
        yield y[i:i + step]


async def _say(text, voice):
    """macOS built-in `say`: audible output without any model (not streaming)."""
    if not shutil.which("say"):
        raise RuntimeError("no `say` command on this machine (macOS only)")
    fd, path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        p = await asyncio.create_subprocess_exec(
            "say", "-v", voice, "-o", path, "--file-format=WAVE", f"--data-format=LEI16@{AUDIO_RATE}", text,
            stderr=asyncio.subprocess.PIPE)
        _, err = await p.communicate()
        if p.returncode:
            raise RuntimeError(f"say failed (voice {voice!r}?): {err.decode(errors='ignore').strip()}")
        with open(path, "rb") as f:
            pcm, rate = audio.wav_to_pcm(f.read())
        return audio.resample(pcm, rate, AUDIO_RATE)
    finally:
        os.unlink(path)
