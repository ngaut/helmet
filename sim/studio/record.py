"""Studio recorder: a virtual helmet talking to the real assistant, recorded for the product film.

Everything on the assistant's side is the real thing: a separate server process started from
config.toml (same ASR, LLM on Splash, TTS, camera code) under the product name, on its own port.
The helmet side is simulated, with the same behaviour as the hardware:
  - the user's lines are spoken by the TTS service in another voice and sent as microphone audio
    (so they go through speech recognition like a real wearer's);
  - the left badge's visor link: visor_set is acknowledged once the visor receiver confirms
    (~30 ms over ESP-NOW), the state goes opening/closing, and the servos take ~0.45 s;
  - badge_face sets the mood on the ear badges;
  - the camera is a still picture (scene.jpg) given to the server as its camera source.
Recorded per take: every message from the server with its arrival time, the assistant's audio
chunks with arrival times, the user's audio, the helmet state changes, and the server's metrics.
Nothing is edited: the films' lines and response times come from these recordings
(sim/studio/web/lines.json).

  python sim/studio/record.py [--takes 3] [--name Vega]
"""
import argparse
import asyncio
import copy
import json
import os
import secrets
import subprocess
import sys
import time
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "server"))
from jarvis import auth, config                    # noqa: E402
from jarvis import protocol as P                    # noqa: E402
from jarvis.audio import resample, wav_to_pcm       # noqa: E402

HERE = Path(__file__).resolve().parent
PORT = 8775

# The episode. voice/lang: the TTS speaker for the user's line. "en": subtitle for other languages.
SCRIPT = [
    {"say": "Hey {name}, what can you do?"},
    {"say": "{name}, open the visor."},
    {"say": "What's my battery at?"},
    {"say": "Read me this note.", "camera": True},
    {"say": "现在几点？", "voice": "Vivian", "en": "What time is it?"},
    {"say": "Close the visor, and give me a smile."},
]
USER_VOICE, USER_LANG = "Aiden", "auto"
SERVO_S = 0.45            # visor travel (receiver: 25 us per 10 ms, 90 degrees in about 0.4 s)
RADIO_S = 0.03            # badge -> receiver -> badge confirmation
GAP_S = 1.6               # pause after the assistant finishes, before the next line


def toml_value(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k} = {toml_value(x)}" for k, x in v.items()) + "}"
    raise TypeError(type(v))


def dump_toml(cfg):
    lines = []
    for section, values in cfg.items():
        lines.append(f"[{section}]")
        for k, v in values.items():
            if v is not None:
                lines.append(f"{k} = {toml_value(v)}")
        lines.append("")
    return "\n".join(lines)


def studio_config(out, name, base):
    cfg = copy.deepcopy(config.load(base))
    cfg["server"].update(host="127.0.0.1", port=PORT, device_key=secrets.token_hex(16),
                         devices_file=str(out / "devices.json"), log_dir=str(out / "server_logs"))
    cfg["jarvis"]["name"] = name
    cfg["vision"].update(enabled=True, source=f"file:{HERE / 'scene.jpg'}")
    path = out / "studio.toml"
    path.write_text(dump_toml(cfg))
    return cfg, path


async def user_voice(http, tts_cfg, text, voice, lang):
    """The user's line from the TTS service, as a 24 kHz WAV (for the film) and 16 kHz PCM (sent)."""
    body = {"model": tts_cfg["model"], "input": text, "voice": voice, "lang_code": lang,
            "response_format": "wav", "stream": False}
    async with http.post(tts_cfg["url"] + "/audio/speech", json=body, timeout=aiohttp.ClientTimeout(total=120)) as r:
        if r.status != 200:
            raise RuntimeError(f"TTS for the user's line failed: {r.status} {(await r.text())[:200]}")
        wav = await r.read()
    pcm, rate = wav_to_pcm(wav)
    return wav, rate, resample(pcm, rate, P.AUDIO_RATE)


class Take:
    def __init__(self, out, key):
        self.out, self.key = out, key
        self.t0 = time.monotonic()
        self.events = []
        self.audio = []                      # (arrival s, bytes) of the assistant's voice
        self.state = {"battery": 87, "visor": "closed"}
        self.caps = ["visor", "face", "battery"]
        self.done = asyncio.Event()
        self.ws = None

    def now(self):
        return round(time.monotonic() - self.t0, 4)

    def log(self, kind, **kw):
        self.events.append({"t": self.now(), "kind": kind, **kw})

    async def send(self, type_, **kw):
        await self.ws.send_str(json.dumps({"v": P.VERSION, "type": type_, **kw}, ensure_ascii=False))

    async def send_state(self):
        await self.send(P.STATE, **self.state)
        self.log("state", **self.state)

    async def login(self):
        cnonce = auth.new_nonce()
        await self.send(P.HELLO, node="left-badge", fw="studio", caps=self.caps, device=auth.SHARED,
                        cnonce=cnonce, codec="pcm16")
        m = json.loads((await self.ws.receive(timeout=10)).data)
        if m.get("type") != P.CHALLENGE or m.get("proof") != auth.server_proof(self.key, cnonce, m.get("snonce", "")):
            raise SystemExit(f"handshake failed: {m}")
        await self.send(P.AUTH, mac=auth.client_mac(self.key, m["snonce"], cnonce))

    async def on_cmd(self, m):
        name, args, cid = m["name"], m.get("args") or {}, m["id"]
        self.log("cmd", name=name, args=args)
        if name == "visor_set":
            target = "open" if args.get("open") else "closed"
            if self.state["visor"] == target:
                return await self.send(P.ACK, id=cid, ok=True, result={"visor": target})
            await asyncio.sleep(RADIO_S)
            self.state["visor"] = "opening" if args.get("open") else "closing"
            await self.send_state()
            await self.send(P.ACK, id=cid, ok=True, result={"visor": self.state["visor"]})
            self.log("ack", name=name)
            await asyncio.sleep(SERVO_S)
            self.state["visor"] = target
            return await self.send_state()
        if name == "badge_face":
            self.log("face", mood=args.get("mood"))
            return await self.send(P.ACK, id=cid, ok=True, result={"mood": args.get("mood")})
        await self.send(P.ACK, id=cid, ok=False, error=f"unsupported: {name}")

    async def reader(self):
        async for msg in self.ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                if msg.data[0] == P.AUDIO_DOWN:
                    self.audio.append((self.now(), bytes(msg.data[1:])))
                continue
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            m = json.loads(msg.data)
            t = m.get("type")
            if t == P.CMD:
                asyncio.create_task(self.on_cmd(m))
                continue
            self.log("server", msg=m)
            if t == P.METRICS:
                self.done.set()

    def playback_end(self):
        """When the badge's speaker finishes: chunks play back to back, never before they arrive."""
        head = 0.0
        for t, b in self.audio:
            head = max(head, t) + len(b) / 2 / P.AUDIO_RATE
        return head


async def run_take(n, out, cfg, http, name):
    take_dir = out / f"take_{n}"
    take_dir.mkdir()
    tk = Take(take_dir, cfg["server"]["device_key"])
    url = f"ws://127.0.0.1:{PORT}/helmet"
    tk.ws = await http.ws_connect(url, heartbeat=20)
    await tk.login()
    welcome = json.loads((await tk.ws.receive(timeout=10)).data)
    tk.log("server", msg=welcome)
    rd = asyncio.create_task(tk.reader())
    await tk.send_state()
    await asyncio.sleep(2.0)                                 # the connect prewarm settles
    for i, line in enumerate(SCRIPT, 1):
        text = line["say"].format(name=name)
        wav, rate, pcm = await user_voice(http, cfg["tts"], text, line.get("voice", USER_VOICE),
                                          line.get("lang", USER_LANG))
        (take_dir / f"user_{i}.wav").write_bytes(wav)
        tk.done.clear()
        tk.log("user_start", line=i, text=text, en=line.get("en", text), wav=f"user_{i}.wav",
               seconds=round(len(pcm) / 2 / P.AUDIO_RATE, 3), camera=bool(line.get("camera")))
        await tk.send(P.TURN, action="start")
        for k in range(0, len(pcm), P.FRAME_BYTES):
            await tk.ws.send_bytes(bytes([P.AUDIO_UP]) + pcm[k:k + P.FRAME_BYTES])
            await asyncio.sleep(P.FRAME_MS / 1000)
        await tk.send(P.TURN, action="end")
        tk.log("user_end", line=i)
        try:
            await asyncio.wait_for(tk.done.wait(), 90)
        except asyncio.TimeoutError:
            tk.log("timeout", line=i)
        await asyncio.sleep(max(0.0, tk.playback_end() - tk.now()) + GAP_S)
        print(f"   take {n} line {i}: {text}")
    await tk.ws.close()
    rd.cancel()
    # the assistant's audio: one raw file plus where each chunk starts in it
    chunks, offset = [], 0
    with open(take_dir / "assistant.pcm", "wb") as f:
        for t, b in tk.audio:
            f.write(b)
            chunks.append([t, offset, len(b)])
            offset += len(b)
    (take_dir / "episode.json").write_text(json.dumps({
        "name": name, "rate": P.AUDIO_RATE, "user_rate": 24000, "events": tk.events, "audio_chunks": chunks,
        "servo_s": SERVO_S, "radio_s": RADIO_S}, ensure_ascii=False, indent=1))
    replies = [e["msg"]["text"] for e in tk.events if e["kind"] == "server" and e["msg"].get("type") == P.REPLY]
    metrics = [e["msg"] for e in tk.events if e["kind"] == "server" and e["msg"].get("type") == P.METRICS]
    print(f"take {n}: " + " | ".join(replies))
    print("   first audio ms: " + ", ".join(str(m.get("first_audio_ms")) for m in metrics))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--takes", type=int, default=3)
    ap.add_argument("--name", default="Vega")
    ap.add_argument("--config", default=str(ROOT / "config.toml"), help="the base config (models and services)")
    ap.add_argument("--out", help="output folder (default sim/studio_out/<time>)")
    a = ap.parse_args()
    out = Path(a.out) if a.out else HERE.parent / "studio_out" / time.strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    cfg, path = studio_config(out, a.name, a.config)
    env = dict(os.environ, PYTHONPATH=str(ROOT / "server"))
    log = open(out / "server.log", "w")
    server = subprocess.Popen([sys.executable, "-m", "jarvis", "--config", str(path)], cwd=ROOT,
                              stdout=log, stderr=subprocess.STDOUT, env=env)
    try:
        async with aiohttp.ClientSession() as http:
            for _ in range(120):                               # the server is up, ASR/TTS/vision warmed
                if server.poll() is not None:
                    raise SystemExit(f"the studio server stopped; see {out / 'server.log'}")
                if "vision model ready" in (out / "server.log").read_text() or \
                        "TTS sample rate" in (out / "server.log").read_text():
                    break
                await asyncio.sleep(0.5)
            await asyncio.sleep(3)
            print(f"studio server on port {PORT} as {a.name}; recording {a.takes} takes into {out}")
            # Warm-up (not recorded): the first request after a start prefills the whole system prompt.
            warm = Take(out, cfg["server"]["device_key"])
            warm.ws = await http.ws_connect(f"ws://127.0.0.1:{PORT}/helmet")
            await warm.login()
            await warm.ws.receive(timeout=10)
            rd = asyncio.create_task(warm.reader())
            await warm.send(P.TEXT, text="Hello.")
            await asyncio.wait_for(warm.done.wait(), 90)
            await asyncio.sleep(1)
            await warm.ws.close()
            rd.cancel()
            for n in range(1, a.takes + 1):
                await run_take(n, out, cfg, http, a.name)
    finally:
        server.terminate()
        server.wait(10)
        log.close()
    print(f"done: {out}")


if __name__ == "__main__":
    asyncio.run(main())
