"""Finding Jarvis on the LAN, and pairing a new badge without putting the key into its firmware.

Discovery (UDP, port server.discovery_port, default 8766): a badge broadcasts
    {"v":1,"type":"discover","node":"left-badge"}
and every Jarvis server on the LAN answers the sender with
    {"v":1,"type":"here","port":8765,"name":"Jarvis"}

Pairing (over the normal WebSocket): a badge without a key opens /helmet and sends
    {"v":1,"type":"pair","node":"left-badge","code":"482913"}
showing the same six digits on its screen. The request waits on the admin page (local only);
when the owner approves the code the badge shows, the server makes a key for that badge alone
(auth.DeviceStore, devices.json), sends
    {"v":1,"type":"paired","device":"<id>","key":"<its key>"}
and closes. The badge keeps both in NVS and connects again with hello (auth.py: the key itself
never crosses the network again). Nothing is approved automatically, requests expire after
PAIR_TIMEOUT_S, and a badge can be revoked on the admin page.
"""
import asyncio
import json
import logging
import re
import time

from . import protocol as P

log = logging.getLogger("jarvis.pairing")
PAIR_TIMEOUT_S = 180
MAX_PENDING = 4
_CODE = re.compile(r"^\d{6}$")


class Discovery(asyncio.DatagramProtocol):
    def __init__(self, ws_port, name="Jarvis"):
        self.reply = json.dumps({"v": P.VERSION, "type": P.HERE, "port": ws_port, "name": name}).encode()
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if len(data) > 512:
            return
        try:
            m = json.loads(data)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return
        if isinstance(m, dict) and m.get("type") == P.DISCOVER:
            self.transport.sendto(self.reply, addr)


async def start_discovery(host, udp_port, ws_port):
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: Discovery(ws_port), local_addr=(host, udp_port), allow_broadcast=True)
    log.info("discovery on udp %s:%d", host, udp_port)
    return transport


def pending(ctx):
    now = time.monotonic()
    return [{"code": c, "node": p["node"], "from": p["ip"], "age_s": round(now - p["t"])}
            for c, p in ctx.setdefault("pairs", {}).items()]


def decide(ctx, code, approve):
    p = ctx.setdefault("pairs", {}).get(str(code))
    if not p or p["fut"].done():
        return False
    p["fut"].set_result(bool(approve))
    return True


async def pair(ws, ctx, m, remote):
    """Hold a pairing request open until the owner decides on the admin page."""
    pairs = ctx.setdefault("pairs", {})
    code, node = str(m.get("code", "")), str(m.get("node") or "badge")[:40]

    async def fail(message):
        await ws.send_str(json.dumps({"v": P.VERSION, "type": P.ERROR, "message": message}))
        await ws.close(message=message.encode()[:120])

    if not _CODE.match(code):
        await fail("pairing code must be six digits")
        return ws
    if code in pairs or len(pairs) >= MAX_PENDING:
        await fail("too many pairing requests")
        return ws
    fut = asyncio.get_running_loop().create_future()
    pairs[code] = {"node": node, "ip": remote, "t": time.monotonic(), "fut": fut}
    log.info("pairing request from %s (%s), code %s: approve it on the admin page", node, remote, code)
    await ws.send_str(json.dumps({"v": P.VERSION, "type": P.PAIRING, "state": "waiting"}))
    closed = asyncio.create_task(ws.receive())               # the badge giving up ends the wait
    try:
        done, _ = await asyncio.wait({fut, closed}, timeout=PAIR_TIMEOUT_S, return_when=asyncio.FIRST_COMPLETED)
        if fut in done and fut.result():
            device, key = ctx["devices"].add(node, remote)
            await ws.send_str(json.dumps({"v": P.VERSION, "type": P.PAIRED, "device": device, "key": key}))
            log.info("paired %s (%s) as device %s", node, remote, device)
            await ws.close(message=b"paired")
        elif fut in done:
            await fail("pairing declined")
        elif not done:
            await fail("pairing timed out")
    finally:
        closed.cancel()
        pairs.pop(code, None)
    return ws
