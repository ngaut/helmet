"""Helmet simulator: pretends to be the left-ear badge gateway + the mainboard and talks to the Jarvis server.

  python sim/helmet_sim.py                       interactive: type to talk; /r to talk through the Mac mic; /q quits
  python sim/helmet_sim.py --text "Close the visor."   say one thing, then exit
  python sim/helmet_sim.py --wav recording.wav   say one recording, then exit

Audio: played directly when sounddevice is installed; otherwise saved to sim_out/ and played with afplay.
"""
import argparse
import base64
import io
import asyncio
import json
import shutil
import subprocess
import sys
import threading
import wave
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from jarvis import auth                        # noqa: E402
from jarvis import protocol as P               # noqa: E402
from jarvis.audio import resample, wav_to_pcm  # noqa: E402

try:
    import sounddevice as sd
except Exception:                         # optional
    sd = None

OUT = Path(__file__).resolve().parent / "sim_out"


class Player:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.buf = bytearray()
        self.total = 0
        self.n = 0
        self.stream = None
        self.q = bytearray()
        self.lock = threading.Lock()
        if enabled and sd is not None:
            try:
                self.stream = sd.RawOutputStream(samplerate=P.AUDIO_RATE, channels=1, dtype="int16",
                                                 blocksize=320, callback=self._cb)
                self.stream.start()
            except Exception as e:
                print(f"(cannot open the speaker: {e}; saving files instead)")
                self.stream = None

    def _cb(self, outdata, frames, t, status):
        n = len(outdata)
        with self.lock:
            chunk = bytes(self.q[:n])
            del self.q[:n]
        outdata[:len(chunk)] = chunk
        if len(chunk) < n:
            outdata[len(chunk):] = b"\0" * (n - len(chunk))

    def feed(self, pcm):
        self.total += len(pcm)
        if self.stream:
            with self.lock:
                self.q += pcm
        else:
            self.buf += pcm

    def flush(self):
        with self.lock:
            self.q.clear()
        self.buf.clear()

    def pending_s(self):
        with self.lock:
            return len(self.q) / (2 * P.AUDIO_RATE)

    def end(self):
        if self.stream or not self.buf:
            return
        OUT.mkdir(exist_ok=True)
        self.n += 1
        path = OUT / f"reply_{self.n}.wav"
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(P.AUDIO_RATE)
            w.writeframes(bytes(self.buf))
        self.buf.clear()
        print(f"   [audio saved to {path}]")
        if self.enabled and shutil.which("afplay"):
            subprocess.Popen(["afplay", str(path)])


class Helmet:
    def __init__(self, a):
        self.a = a
        self.caps = ["visor", "face", "battery"] + (["turret"] if a.turret else []) + (["camera"] if a.camera else [])
        self.state = {"battery": 87, "visor": "open", "turret": {"yaw": 0, "pitch": 0} if a.turret else None}
        self.player = Player(enabled=not a.mute)
        self.ws = None
        self.done = asyncio.Event()
        self.metrics = []
        self.cmds = []
        self.events = []

    async def send(self, type_, **kw):
        await self.ws.send_str(json.dumps({"v": P.VERSION, "type": type_, **kw}, ensure_ascii=False))

    async def send_state(self):
        await self.send(P.STATE, **{k: v for k, v in self.state.items() if v is not None})

    async def on_cmd(self, m):
        name, args, cid = m["name"], m.get("args") or {}, m["id"]
        self.cmds.append((name, args))
        print(f"   ⚙ run {name} {args}")
        if name == "visor_set":
            if self.a.block_visor:
                await asyncio.sleep(0.3)
                return await self.send(P.ACK, id=cid, ok=False, error="visor blocked: motor current limit, stopped")
            # Like the left badge: ack once the visor receiver confirms the target (a few ms over
            # ESP-NOW), while the servos still move; the final state follows about 0.4 s later.
            target = "open" if args["open"] else "closed"
            if self.state["visor"] == target:
                return await self.send(P.ACK, id=cid, ok=True, result={"visor": target})
            self.state["visor"] = "opening" if args["open"] else "closing"
            await asyncio.sleep(0.03)
            await self.send_state()
            await self.send(P.ACK, id=cid, ok=True, result={"visor": self.state["visor"]})
            await asyncio.sleep(0.4)
            self.state["visor"] = target
            return await self.send_state()
        if name == "badge_face":
            return await self.send(P.ACK, id=cid, ok=True, result={"mood": args["mood"]})
        if name == "turret_aim" and self.state["turret"] is not None:
            self.state["turret"] = {"yaw": args["yaw"], "pitch": args["pitch"]}
            await asyncio.sleep(0.4)
            return await self.send(P.ACK, id=cid, ok=True, result=self.state["turret"])
        if name == "turret_home" and self.state["turret"] is not None:
            self.state["turret"] = {"yaw": 0, "pitch": 0}
            return await self.send(P.ACK, id=cid, ok=True, result=self.state["turret"])
        if name == "camera_snap" and self.a.camera:
            from PIL import Image
            img = Image.open(self.a.camera).convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=85)
            return await self.send(P.ACK, id=cid, ok=True, result={
                "jpg": base64.b64encode(buf.getvalue()).decode(), "w": img.width, "h": img.height})
        await self.send(P.ACK, id=cid, ok=False, error=f"unsupported: {name}")

    async def login(self, node="sim-helmet", helmet=None):
        """hello -> challenge (check the server's proof) -> auth (auth.py); the key is never sent.
        helmet: which helmet this node belongs to (shared key only; default the wearer's, "main")."""
        cnonce = auth.new_nonce()
        extra = {"helmet": helmet} if helmet else {}
        await self.send(P.HELLO, node=node, fw="sim-0.1", caps=self.caps, device=self.a.device,
                        cnonce=cnonce, codec="pcm16", **extra)
        msg = await self.ws.receive(timeout=10)
        m = json.loads(msg.data) if msg.type == aiohttp.WSMsgType.TEXT else {}
        if m.get("type") != P.CHALLENGE:
            raise SystemExit(f"Jarvis refused the connection: {m.get('message', m)}")
        if m.get("proof") != auth.server_proof(self.a.key, cnonce, m.get("snonce", "")):
            raise SystemExit("the server could not prove it knows the key: not Jarvis, or a different key")
        await self.send(P.AUTH, mac=auth.client_mac(self.a.key, m["snonce"], cnonce))

    async def reader(self):
        async for msg in self.ws:
            if msg.type == aiohttp.WSMsgType.BINARY:
                if msg.data[0] == P.AUDIO_DOWN:
                    self.player.feed(msg.data[1:])
                continue
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            m = json.loads(msg.data)
            t = m["type"]
            self.events.append(m)
            if t == P.WELCOME:
                print(f"✓ connected, session #{m['session']}, Jarvis tools: {', '.join(m['tools'])}")
            elif t == P.STATUS:
                print(f"   · {m['phase']}")
            elif t == P.TRANSCRIPT:
                print(f"🗣 you: {m['text']}")
            elif t == P.REPLY:
                print(f"🤖 Jarvis: {m['text']}")
            elif t == P.CMD:
                asyncio.create_task(self.on_cmd(m))
            elif t == P.AUDIO_END:
                self.player.end()
            elif t == P.AUDIO_FLUSH:
                self.player.flush()
            elif t == P.ERROR:
                print(f"✗ error: {m['message']}")
            elif t == P.METRICS:
                self.metrics.append(m)
                keys = [("asr_ms", "asr"), ("llm_first_ms", "1st text"), ("first_sentence_ms", "1st sentence"),
                        ("first_audio_ms", "1st audio"), ("total_ms", "total")]
                print("   ⏱ " + "  ".join(f"{lbl} {m[k]}" for k, lbl in keys if k in m) + " ms")
                self.done.set()

    async def speak_pcm(self, pcm, realtime=True):
        await self.send(P.TURN, action="start")
        for i in range(0, len(pcm), P.FRAME_BYTES):
            await self.ws.send_bytes(bytes([P.AUDIO_UP]) + pcm[i:i + P.FRAME_BYTES])
            if realtime:
                await asyncio.sleep(P.FRAME_MS / 1000)
        await self.send(P.TURN, action="end")

    async def speak_wav(self, path, realtime=True):
        pcm, rate = wav_to_pcm(Path(path).read_bytes())
        await self.speak_pcm(resample(pcm, rate, P.AUDIO_RATE), realtime)

    async def speak_mic(self):
        if sd is None:
            print("sounddevice is not installed: pip install sounddevice")
            return
        loop = asyncio.get_running_loop()
        await self.send(P.TURN, action="start")
        q: asyncio.Queue = asyncio.Queue()

        def cb(indata, frames, t, status):
            loop.call_soon_threadsafe(q.put_nowait, bytes(indata))

        stream = sd.RawInputStream(samplerate=P.AUDIO_RATE, channels=1, dtype="int16", blocksize=320, callback=cb)
        stream.start()
        print("🎙 listening... press Enter to stop")
        stop = loop.run_in_executor(None, sys.stdin.readline)
        while not stop.done():
            try:
                data = await asyncio.wait_for(q.get(), 0.1)
                await self.ws.send_bytes(bytes([P.AUDIO_UP]) + data)
            except asyncio.TimeoutError:
                pass
        stream.stop()
        stream.close()
        await self.send(P.TURN, action="end")

    async def run(self):
        async with aiohttp.ClientSession() as http:
            self.ws = await http.ws_connect(self.a.server, heartbeat=20)
            await self.login()
            await self.send_state()
            rd = asyncio.create_task(self.reader())
            if self.a.text or self.a.wav:
                self.done.clear()
                if self.a.text:
                    await self.send(P.TEXT, text=self.a.text)
                else:
                    await self.speak_wav(self.a.wav, realtime=not self.a.fast)
                await asyncio.wait_for(self.done.wait(), self.a.timeout)
                while self.player.pending_s() > 0:            # let the speaker finish before exiting
                    await asyncio.sleep(0.05)
                await asyncio.sleep(0.2)
            else:
                await self.repl()
            await self.ws.close()
            rd.cancel()
        return self

    async def repl(self):
        loop = asyncio.get_running_loop()
        print("type + Enter = talk; /r = talk through the mic; /wav <path> = talk with a recording; "
              "/stop = interrupt; /q = quit")
        while True:
            line = (await loop.run_in_executor(None, sys.stdin.readline))
            if not line:
                return
            line = line.strip()
            if line in ("/q", "/quit"):
                return
            if line == "/r":
                await self.speak_mic()
            elif line.startswith("/wav "):
                await self.speak_wav(line[5:].strip())
            elif line == "/stop":
                await self.send(P.TURN, action="cancel")
            elif line:
                await self.send(P.TEXT, text=line)


def args(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--server", default="ws://127.0.0.1:8765/helmet")
    ap.add_argument("--key", default="change-me", help="the server's shared device_key (config.toml)")
    ap.add_argument("--device", default=auth.SHARED, help="device id; 'shared' uses server.device_key")
    ap.add_argument("--text")
    ap.add_argument("--wav")
    ap.add_argument("--fast", action="store_true", help="send the recording faster than real time")
    ap.add_argument("--turret", action="store_true", help="pretend a turret is installed")
    ap.add_argument("--camera", help="pretend the helmet has a camera; answer camera_snap with this picture")
    ap.add_argument("--block-visor", action="store_true", help="pretend the visor is blocked")
    ap.add_argument("--mute", action="store_true", help="do not play audio")
    ap.add_argument("--timeout", type=float, default=90)
    return ap.parse_args(argv)


if __name__ == "__main__":
    try:
        asyncio.run(Helmet(args()).run())
    except KeyboardInterrupt:
        pass
