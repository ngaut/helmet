"""One connected helmet (the left-ear badge acting as gateway)."""
import asyncio
import itertools
import json
import logging
import time

from aiohttp import web

from . import protocol as P

log = logging.getLogger("jarvis.session")
_ids = itertools.count(1)


def _caps(value):
    return {c for c in value if isinstance(c, str)} if isinstance(value, list) else set()


class Session:
    AUDIO_LEAD = 0.6          # max seconds of audio sent ahead of playback (the badge buffer is small)
    MAX_RECORD = 30 * P.AUDIO_RATE * 2

    def __init__(self, ws: web.WebSocketResponse, hello: dict):
        self.id = next(_ids)
        self.ws = ws
        self.node = str(hello.get("node") or "helmet")
        self.helmet = "main"        # set from the device key after the handshake (gateway.py)
        self.fw = str(hello.get("fw") or "?")
        self.caps = _caps(hello.get("caps"))
        self.state = {}
        self.phase = "idle"
        self.history = []
        self.rec = bytearray()
        self.listening = False
        self.eyes = None            # camera capture started early from a partial transcript
        self.peek_at = 0            # bytes of rec already transcribed for that
        self.peek_task = None
        self.prewarm_task = None    # prefilling the next prompt (turn.prewarm)
        self.prewarmed = None       # what was last prefilled: (history length, last message, status, frame)
        self.turn_status = None     # the status note prefilled when the wearer started talking
        self.turn_task = None
        self.pending = {}
        self._cmd = itertools.count(1)
        self._send_lock = asyncio.Lock()
        self._play_until = 0.0
        self.connected_at = time.time()
        self.device = None
        self.nonces = ("", "")      # (cnonce, snonce) of this connection's handshake: scripts are signed over them
        self.script_hash = None     # SHA-256 of the badge's Lua script, "" none, None: it runs no scripts (scripts.py)
        self.script_error = None
        self.script_note = None     # hello: why the badge runs none (e.g. stopped after a crash)
        self.script_waiter = None   # a future for the next script_status (scripts.try_on, api_script)
        self.script_failed = None   # (monotonic time, text) of the last script_error
        self.script_commands = []   # [{name, description}]: tools the script gave Jarvis (scripts.command_schemas)
        self.script_invokes = {}    # id -> future: commands Jarvis is running on the badge
        self.script_status = None   # a line the script put in Jarvis's status note (status())
        self.files = None           # {name: SHA-256} the badge keeps (hello "files"); None: it keeps none
        self.file_waiters = {}      # name -> future for its file_status
        self.files_lock = asyncio.Lock()   # one file sync at a time (scripts.sync_files)
        self.apps = None            # {name: manifest SHA-256} the badge keeps (hello "apps"); None: it takes none
        self.apps_lock = asyncio.Lock()    # one install or removal at a time (apps.py)
        self.app_inbox = None       # the install's answers (apps.handle)
        self.app_progress = None    # {name, done, total, t} while installing
        self.script_home = False    # the badge's program runs on the home library (badge_show works)
        self.programs = {}          # SHA-256 of what the badge runs -> the program's code (grants.running)
        self.widget = None          # what badge_show put on the screen, for the status note
        self.asking = None          # scripts.Asking: badge_ask is waiting for the wearer's answers

    @property
    def history_key(self):
        return f"{self.helmet}/{self.node}"

    def set_caps(self, value):
        self.caps = _caps(value)

    # ---- sending
    async def send(self, type_, **kw):
        if self.ws.closed:
            return
        async with self._send_lock:
            await self.ws.send_str(json.dumps({"v": P.VERSION, "type": type_, **kw}, ensure_ascii=False))

    async def set_phase(self, phase):
        if phase != self.phase:
            self.phase = phase
            await self.send(P.STATUS, phase=phase)

    async def send_audio(self, pcm: bytes):
        """Send audio as 20 ms frames, paced against the estimated playback position."""
        for i in range(0, len(pcm), P.FRAME_BYTES):
            frame = pcm[i:i + P.FRAME_BYTES]
            now = time.monotonic()
            ahead = self._play_until - now
            if ahead > self.AUDIO_LEAD:
                await asyncio.sleep(ahead - self.AUDIO_LEAD)
                now = time.monotonic()
            self._play_until = max(self._play_until, now) + len(frame) / (2 * P.AUDIO_RATE)
            if self.ws.closed:
                return
            async with self._send_lock:
                await self.ws.send_bytes(bytes([P.AUDIO_DOWN]) + frame)

    def audio_left(self):
        return max(0.0, self._play_until - time.monotonic())

    async def flush_audio(self):
        self._play_until = 0.0
        await self.send(P.AUDIO_FLUSH)

    # ---- helmet commands: send and wait for the ack
    async def call(self, name, args, timeout=6.0):
        cid = next(self._cmd)
        fut = asyncio.get_running_loop().create_future()
        self.pending[cid] = fut
        await self.send(P.CMD, id=cid, name=name, args=args)
        try:
            msg = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "the helmet did not respond (timeout)"}
        finally:
            self.pending.pop(cid, None)
        out = {"ok": bool(msg.get("ok"))}
        if msg.get("result") is not None:
            out["result"] = msg["result"]
        if msg.get("error"):
            out["error"] = msg["error"]
        return out

    def on_ack(self, msg):
        fut = self.pending.get(msg.get("id"))
        if fut and not fut.done():
            fut.set_result(msg)

    # ---- conversation turns
    async def cancel_turn(self):
        t = self.turn_task
        if t and not t.done():
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                me = asyncio.current_task()
                if me is not None and me.cancelling():      # we are being cancelled ourselves
                    raise
            except Exception:
                pass
        self.turn_task = None

    def summary(self):
        return {"id": self.id, "node": self.node, "helmet": self.helmet, "fw": self.fw, "caps": sorted(self.caps),
                "state": self.state, "phase": self.phase, "history": len(self.history),
                "connected": int(time.time() - self.connected_at), "script": self.script_hash, "script_error": self.script_error}
