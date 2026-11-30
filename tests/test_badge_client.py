"""The left-ear badge's Jarvis client (C, firmware/ear-voice/main/jarvis) against the real Jarvis
server and fake ASR/LLM/TTS: discovery, pairing approved on the admin API, the challenge-response
hello, a spoken hold-to-talk turn with pre-roll, Jarvis's voice coming back, a badge_face command,
the battery state, revocation, and a rogue "Jarvis" on the network that answers discovery.
Builds the client with tests/host/build.sh first.
Run: python tests/test_badge_client.py"""
import asyncio
import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))
sys.path.insert(0, str(ROOT / "tests"))

import numpy as np                       # noqa: E402

import fake_services                     # noqa: E402
from aiohttp import WSMsgType, web       # noqa: E402

from jarvis import audio, auth, pairing, tools  # noqa: E402
from test_e2e import FAKE, JV, check, jarvis, results, start  # noqa: E402

UDP = 18866
ROGUE_UDP, ROGUE_WS = 18867, 18868


async def main():
    build = ROOT / "firmware/ear-voice/tests/host/build.sh"
    subprocess.run([str(build)], check=True, capture_output=True)

    fake = fake_services.make_app()
    fr = await start(fake, FAKE)
    base = f"http://127.0.0.1:{FAKE}/v1"
    Path("/tmp/jarvis_badge_devices.json").unlink(missing_ok=True)
    ctx, jr, http = await jarvis({"server": {"device_key": "secret-k", "log_dir": "/tmp/jarvis_test_logs",
                                             "devices_file": "/tmp/jarvis_badge_devices.json"},
                                  "llm": {"url": base}, "asr": {"backend": "mlx", "url": base},
                                  "tts": {"backend": "mlx", "url": base}})
    disc = await pairing.start_discovery("127.0.0.1", UDP, JV)

    tmp = Path(tempfile.mkdtemp())
    key_file, wav = tmp / "key", tmp / "speech.wav"
    pcm = (0.2 * 32767 * np.sin(2 * math.pi * 220 * np.arange(16000 * 2) / 16000)).astype("<i2").tobytes()
    wav.write_bytes(audio.pcm_to_wav(pcm, 16000))
    fake["asr_calls"].clear()

    proc = await asyncio.create_subprocess_exec(
        "/tmp/badge_sim", "127.0.0.1", str(UDP), str(wav), "14",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        env=dict(os.environ, JV_KEY_FILE=str(key_file), ASAN_OPTIONS="detect_leaks=0"))
    lines, t0, faced, battery = [], time.monotonic(), None, []

    async def read():
        nonlocal faced
        while True:
            raw = await proc.stdout.readline()
            if not raw:
                return
            line = raw.decode().strip()
            lines.append((round(time.monotonic() - t0, 2), line))
            if line.startswith("LINK PAIRING "):
                code = line.split()[2]
                async with http.post(f"http://127.0.0.1:{JV}/api/pair", json={"code": code, "approve": True}) as r:
                    assert r.status == 200
            if line == "PHASE idle" and any(x[1].startswith("HEARD") for x in lines) and faced is None:
                sess = next(iter(ctx["sessions"].values()))
                battery.append(sess.state.get("battery"))
                faced = [await tools.execute(sess, "badge_face", '{"mood":"happy"}'),
                         await tools.execute(sess, "badge_face", '{"mood":"nonsense"}')]

    reader = asyncio.create_task(read())
    await asyncio.wait_for(proc.wait(), 40)
    await reader
    err = (await proc.stderr.read()).decode()
    text = [l for _, l in lines]

    check("finds Jarvis by UDP discovery and asks to pair with a six-digit code",
          "LINK FINDING " in text[0] + " " and any(l.startswith("LINK PAIRING ") and len(l.split()[2]) == 6 for l in text),
          text[:4])
    stored = key_file.read_text() if key_file.exists() else ""
    dev, _, key = stored.partition(":")
    check("after approval the badge stores its own device id and key and connects with the handshake",
          ctx["devices"].key_for(dev) == key and len(key) == 64 and key != "secret-k"
          and any(l.startswith("LINK ONLINE") for l in text), (stored[:20], text[:6]))
    m = ctx["turns"][0] if ctx["turns"] else {}
    heard = fake["asr_calls"][-1] if fake["asr_calls"] else 0
    check("hold-to-talk turn: 2 s of speech plus about 0.3 s of pre-roll reach the server",
          m.get("input") == "audio" and 2.2 <= heard <= 2.45, (heard, m.get("input")))
    check("the server's phases arrive in order", [l for l in text if l.startswith("PHASE")][:4]
          == ["PHASE listening", "PHASE thinking", "PHASE speaking", "PHASE idle"],
          [l for l in text if l.startswith("PHASE")])
    audio_n = int(next(l for l in text if l.startswith("AUDIO")).split()[1])
    check("Jarvis's voice comes back as 16 kHz PCM", audio_n > 16000 * 0.5, audio_n)
    check("transcript and reply texts arrive", any(l.startswith("TEXT transcript") for l in text)
          and any(l.startswith("TEXT reply") for l in text))
    check("badge_face: shown and acknowledged; an unknown mood is refused",
          faced and faced[0].get("ok") is True and faced[0].get("result") == {"mood": "happy"}
          and faced[1].get("ok") is False and "FACE happy" in text, faced)
    check("battery state sent after connecting", battery == [64], battery)
    check("no memory errors in the C client (AddressSanitizer)", "ERROR: AddressSanitizer" not in err
          and "runtime error" not in err, err[-600:])

    # second run: the key is already stored, so no pairing
    proc = await asyncio.create_subprocess_exec(
        "/tmp/badge_sim", "127.0.0.1", str(UDP), "-", "3", stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env=dict(os.environ, JV_KEY_FILE=str(key_file), ASAN_OPTIONS="detect_leaks=0"))
    out = (await asyncio.wait_for(proc.communicate(), 20))[0].decode().splitlines()
    check("restart with a stored key: straight online, no pairing",
          any(l.startswith("LINK ONLINE") for l in out) and not any(l.startswith("LINK PAIRING") for l in out), out[:4])

    async def run_badge(seconds, approve=False, env=None, port=UDP):
        proc = await asyncio.create_subprocess_exec(
            "/tmp/badge_sim", "127.0.0.1", str(port), "-", str(seconds), stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=dict(os.environ, JV_KEY_FILE=str(key_file), ASAN_OPTIONS="detect_leaks=0", **(env or {})))
        out = []
        while True:
            raw = await asyncio.wait_for(proc.stdout.readline(), 90)
            if not raw:
                break
            line = raw.decode().strip()
            out.append(line)
            if approve and line.startswith("LINK PAIRING "):
                async with http.post(f"http://127.0.0.1:{JV}/api/pair",
                                     json={"code": line.split()[2], "approve": True}) as r:
                    assert r.status == 200
        err = (await proc.stderr.read()).decode()
        await proc.wait()
        return out, err

    # Lua scripts (server/jarvis/scripts.py, firmware/common/badge_script): the file is the truth
    sdir = tmp / "badge_scripts"
    ctx["cfg"]["server"]["scripts_dir"] = str(sdir)
    demo = ('on("start", function() face("happy"); send("hello", {n = 1}) end)\n'
            'on("message", function(d) light(d.light, 128); send("got", d) end)\n')
    (sdir / "main").mkdir(parents=True)
    (sdir / "main" / "left-badge.lua").write_text(demo)

    async def script_run(seconds, during=None, env=None):
        task = asyncio.create_task(run_badge(seconds, env=env))
        got = {}
        for _ in range(int(seconds * 20)):
            sess = next((s for s in ctx["sessions"].values() if s.node == "left-badge"), None)
            if sess and during and not got:
                got = await during(sess) or {"done": True}
            await asyncio.sleep(0.05)
        out, err = await task
        return got, out, err

    def events():
        return [e["name"] for e in ctx["script_events"]][::-1] if "script_events" in ctx else []

    async def first(sess):
        for _ in range(60):
            if sess.script_hash:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"helmet": "main", "node": "left-badge", "data": {"light": "arcs"}}) as r:
            msg_ok = r.status == 200
        await asyncio.sleep(0.4)
        cnonce, snonce = sess.nonces
        sig = auth.script_sig(ctx["devices"].key_for(sess.device), snonce, cnonce, "left-badge", "face('sad')")
        return {"hash": sess.script_hash, "msg_ok": msg_ok, "events": events(), "sig": sig,
                "status": await (await http.get(f"http://127.0.0.1:{JV}/api/scripts")).json()}
    s1, sout1, serr1 = await script_run(4, first)
    check("connect: Jarvis pushes the signed script from badge_scripts/<helmet>/<node>.lua and the badge runs it",
          s1.get("hash") == hashlib.sha256(demo.encode()).hexdigest() and "script_status" in s1.get("events", [])
          and "SCRIPT_FACE happy" in sout1, (s1.get("hash"), s1.get("events"), [l for l in sout1 if "SCRIPT" in l]))
    check("the script's send() reaches Jarvis; a script_msg reaches its on('message') and sets the side light",
          s1.get("msg_ok") and s1["events"][-2:] == ["hello", "got"] and "SCRIPT_LIGHT 2 128" in sout1
          and ctx["script_events"][0]["data"] == {"light": "arcs"}, (s1.get("events"), sout1[-6:]))
    st = s1.get("status", {})
    check("/api/scripts lists the file and that the badge runs it", st.get("files", [{}])[0].get("node") == "left-badge"
          and st.get("online", [{}])[0].get("current") is True, st)

    async def again(sess, extra=None):
        for _ in range(40):
            if sess.script_hash:
                break
            await asyncio.sleep(0.05)
        n0 = len(ctx["script_events"])
        await sess.send("script", name="left-badge", code="face('sad')", sig=s1["sig"])           # old connection's
        await sess.send("script", name="left-badge", code="face('sad')", sig="0" * 64)
        await asyncio.sleep(0.5)
        return {"new": [e for e in list(ctx["script_events"])[:len(ctx["script_events"]) - n0]][::-1],
                "hash": sess.script_hash}
    s2, sout2, serr2 = await script_run(3, again)
    statuses = [e["data"] for e in s2.get("new", []) if e["name"] == "script_status"]
    check("restart: the badge keeps the script and runs it at once; its hello names it, so nothing is resent",
          "SCRIPT_FACE happy" in sout2 and len(statuses) == 2, (statuses, [l for l in sout2 if "SCRIPT" in l]))
    check("a script signed for an earlier connection (a replay) or with a wrong signature is refused, the old one stays",
          [s.get("error") for s in statuses] == ["bad signature", "bad signature"] and s2.get("hash") == s1.get("hash")
          and "SCRIPT_FACE sad" not in sout2, statuses)

    # a crash while the script ran (JV_SCRIPT_CRASHED plays the restart): the badge drops its kept
    # script, says why in hello, and Jarvis does not send it again by itself
    async def crashed(sess):
        await asyncio.sleep(1.0)
        return {"hash": sess.script_hash, "note": sess.script_note,
                "events": [e for e in list(ctx["script_events"])[:6]]}
    n_before = len(ctx["script_events"])
    sc, soutc, serrc = await script_run(3, crashed, env={"JV_SCRIPT_CRASHED": "1"})
    new = [e["name"] for e in list(ctx["script_events"])[:len(ctx["script_events"]) - n_before]]
    check("after a crash while the script ran: the badge removes it, tells Jarvis why, and Jarvis does not resend it",
          sc.get("hash") == "" and "crash" in str(sc.get("note")) and "script_status" not in new
          and "script_note" in new and "script_error" in new
          and not Path(str(key_file) + ".lua").exists() and "SCRIPT_FACE happy" not in soutc, (sc, new))

    async def remove(sess):
        await asyncio.sleep(0.3)
        # refused (a syntax error): 422, the file goes back, the badge goes on with its script
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": "face('sad')"}) as r:
            first_ok = r.status == 200
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": "this is not lua"}) as r:
            syntax = (r.status, await r.json())
        await asyncio.sleep(0.3)
        kept_file = (sdir / "main" / "left-badge.lua").read_text()
        kept_hash = sess.script_hash
        # a new script learns where things stand at its start (link, phase, visor), not only on changes
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge",
                                   "code": "on('link', function(s) send('link_now', s) end)"}) as r:
            sticky_ok = r.status == 200
        await asyncio.sleep(0.4)
        link_now = next((e["data"] for e in ctx["script_events"] if e["name"] == "link_now"), None)
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": "every(50, function() oops() end)"}) as r:
            bad = await r.json()
        await asyncio.sleep(0.5)
        err = next((e["data"] for e in ctx["script_events"] if e["name"] == "script_error"), None)
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": ""}) as r:
            gone = await r.json()
        await asyncio.sleep(0.4)
        return {"bad": bad, "err": err, "gone": gone, "hash": sess.script_hash, "first_ok": first_ok,
                "syntax": syntax, "kept_file": kept_file, "kept_hash": kept_hash, "sticky_ok": sticky_ok,
                "link_now": link_now}
    s3, sout3, serr3 = await script_run(5, remove)
    check("a script the badge refuses (syntax error): 422 with its error, the file and the badge keep the previous one",
          s3.get("first_ok") and s3["syntax"][0] == 422 and "syntax error" in s3["syntax"][1].get("error", "")
          and s3["kept_file"] == "face('sad')" and s3["kept_hash"] == hashlib.sha256(b"face('sad')").hexdigest()
          and "SCRIPT_FACE sad" in sout3 and sout3.count("SCRIPT_FACE sad") >= 1, (s3.get("syntax"), s3.get("kept_file")))
    check("a new script gets the current link state at its start", s3.get("sticky_ok") and s3.get("link_now") == "online",
          s3.get("link_now"))
    check("a script that fails at run time reports the error to Jarvis (script_error, with the line)",
          s3.get("bad", {}).get("sent") and "oops" in str(s3.get("err")) and ":1:" in str(s3.get("err")), s3.get("err"))
    check("POST /api/script with empty code removes it: the file goes, the badge stops and forgets it",
          s3.get("gone", {}).get("ok") and s3.get("hash") == "" and not (sdir / "main" / "left-badge.lua").exists()
          and "SCRIPT_FACE -" in sout3, (s3, sout3[-4:]))
    sizes = []
    for code in ("x = 1 " * 6000, "s = '" + "\x01" * 20000 + "'"):     # 36 KB; 20 KB that escapes to 120 KB
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": code}) as r:
            sizes.append((r.status, (await r.json()).get("error", "")))
    check("a script the badge could not take (over 32 KB, or over its 64 KB frame once escaped) is refused up front",
          [x[0] for x in sizes] == [400, 400] and "at most 32768" in sizes[0][1] and "escaped" in sizes[1][1]
          and not (sdir / "main" / "left-badge.lua").exists(), sizes)
    # the rest of the API: the screen, sound, the battery, and what scripts ask of Jarvis
    rich = """
show('Hello', 0, 'cyan')
draw({{'fill', 'black'}, {'circle', 120, 120, 60, 'orange', true}, {'text', 80, 110, 'Hi', 'white'}})
tone(880, 100)
send('battery', battery())
clock(function(t, err) send('clock', {hour = t and t.hour, err = err}) end)
remember('count', 41)
recall('count', function(v) send('recalled', v) end)
ask('what is 2+2?', function(a, err) send('asked', {a = a, err = err}) end)
jarvis('status_get', {}, function(r) send('status', r and r.battery) end)
jarvis('laser_on', {}, function(r, err) send('refused', err) end)
say('Hello from the badge')
"""
    async def rich_run(sess):
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": rich}) as r:
            st = r.status
        await asyncio.sleep(2.5)
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:40][::-1]}
        return {"status": st, "events": evs}
    rr, soutr, serrr = await script_run(6, rich_run)
    ev = rr.get("events", {})
    check("the screen, sound and battery from Lua: a text line, a drawing, a beep, the battery level",
          rr.get("status") == 200 and "SCRIPT_SHOW Hello 64d2ff" in soutr
          and any(l.startswith("SCRIPT_DRAW [[\"fill\",0],[\"circle\",120,120,60,16752394,1]") for l in soutr)
          and "SOUND [[880,100,60]]" in soutr and ev.get("battery") == 64, (rr, [l for l in soutr if l.startswith("SCRIPT_") or l.startswith("SOUND")]))
    check("scripts ask Jarvis: the time, a memory kept on the Mac, its language model, a helmet tool; "
          "a tool not for programs is refused; say() is spoken, in phase speaking",
          isinstance((ev.get("clock") or {}).get("hour"), int) and ev.get("recalled") == 41
          and "Jarvis" in str((ev.get("asked") or {}).get("a")) and ev.get("status") == 64
          and "not a tool for programs" in str(ev.get("refused"))
          and (ev.get("call:say") or {}).get("ok") is True
          and "PHASE speaking" in soutr and "PHASE idle" in soutr[soutr.index("PHASE speaking"):]
          and json.loads((sdir / "main" / "left-badge.memory.json").read_text()) == {"count": 41},
          {k: v for k, v in ev.items() if k in ("clock", "recalled", "asked", "status", "refused", "call:say")})

    # more abilities: commands Jarvis's LLM can call, the web through the Mac (never the Mac or the
    # LAN), a whole turn started by the script, the backlight and the microphone level
    from jarvis import scripts as jscripts
    real_ok = jscripts._address_ok
    jscripts._address_ok = lambda h, ip: h == "localhost" or real_ok(h, ip)     # the fake "web" on this machine
    web_url = f"http://localhost:{FAKE}/web"
    power = f"""
command('pomodoro', 'Start a focus timer', function(d) show('focus ' .. tostring(d), 0) return {{started = true, note = d}} end)
fetch('{web_url}/data.json', function(r, err) send('json', r and r.json) end)
fetch('{web_url}/page.html', function(r, err) send('html', r and r.body) end)
fetch('http://127.0.0.1:{JV}/api/status', function(r, err) send('lan', err) end)
fetch('{web_url}/to-lan?to=http://127.0.0.1:{JV}/api/status', function(r, err) send('redirect', err) end)
fetch('file:///etc/passwd', function(r, err) send('file', err) end)
fetch('{web_url}/big.txt', function(r, err) send('big', r and {{n = #r.body, head = r.body:sub(1, 2)}} or err) end)
fetch('{web_url}/deep.json', function(r, err) send('deep', r and {{json = r.json ~= nil, n = r.body and #r.body}} or err) end)
brightness(30)
send('mic', mic_level())
status('focus timer: 12 min left')
picture('{web_url}/red.png', function(r, err) send('pic', r or err) end)
"""
    async def power_run(sess):
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script",
                             json={"helmet": "main", "node": "left-badge", "code": power}) as r:
            st = r.status
        await asyncio.sleep(1.5)
        cmds = list(sess.script_commands)
        from jarvis.turn import live_status
        from jarvis.helmet import Helmet as _H
        note = live_status(_H(ctx, sess), sess.caps)
        t0 = ctx["turn_seq"]
        async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": "use command pomodoro"}) as r:
            pass
        for _ in range(300):
            if ctx["turn_seq"] > t0:
                break
            await asyncio.sleep(0.05)
        turn_cmd = ctx["turns"][0] if ctx["turn_seq"] > t0 else {}
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:60][::-1]}
        # tell(): the script starts a turn of its own; the old program's command is gone
        t1 = ctx["turn_seq"]
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                             "code": "tell('hello from the badge')"}) as r:
            pass
        for _ in range(300):
            if ctx["turn_seq"] > t1:
                break
            await asyncio.sleep(0.05)
        told = ctx["turns"][0] if ctx["turn_seq"] > t1 else {}
        # a name that passes the first check but resolves to this Mac when connecting (DNS
        # rebinding) is refused by the connection's own resolver
        saved = jscripts._public, jscripts._address_ok
        jscripts._public, jscripts._address_ok = (lambda h: True), real_ok
        try:
            await jscripts.fetch(ctx, f"http://localhost:{JV}/api/status")
            rebound = "fetched"
        except ValueError as e:
            rebound = str(e)
        jscripts._public, jscripts._address_ok = saved
        # removing the program takes its commands and status line from Jarvis too
        sess.script_commands = [{"name": "stale", "description": "x"}]
        sess.script_status = "stale"
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                             "code": ""}) as r:
            pass
        removed = {"cmds": list(sess.script_commands), "status": sess.script_status}
        # a picture that arrives after the program let go of the screen does not stick
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                             "code": f"picture('{web_url}/red.png') draw(nil)"}) as r:
            pass
        await asyncio.sleep(1.0)
        return {"rebound": rebound, "removed": removed, "status": st, "cmds": cmds, "turn": turn_cmd, "events": evs, "told": told, "note": note,
                "cmds_after": list(sess.script_commands)}
    pw, soutw, serrw = await script_run(14, power_run)
    jscripts._address_ok = real_ok
    ev = pw.get("events", {})
    tc = pw.get("turn", {})
    check("a script teaches Jarvis a command: its LLM gets the tool, calls it, the badge runs it and answers",
          pw.get("cmds") == [{"name": "pomodoro", "description": "Start a focus timer"}]
          and any(t["name"] == "cmd_pomodoro" and t["ok"] for t in tc.get("tools") or [])
          and "started" in (tc.get("reply") or "") and "SCRIPT_SHOW focus until lunch ffffff" in soutw,
          (pw.get("cmds"), tc.get("tools"), tc.get("reply")))
    check("fetch() through the Mac: JSON as a table, HTML as its text; the Mac and the LAN refused, also "
          "behind a redirect; only http(s)",
          ev.get("json") == {"temp": 21, "sky": "clear"} and "News All is well ." in str(ev.get("html"))
          and "not a public address" in str(ev.get("lan")) and "not a public address" in str(ev.get("redirect"))
          and "http:// or https://" in str(ev.get("file")),
          {k: ev.get(k) for k in ("json", "html", "lan", "redirect", "file")})
    check("tell(): the script starts a turn as if the wearer had said it; a new program's commands replace the old",
          pw.get("told", {}).get("transcript") == "(from the badge program) hello from the badge"
          and pw.get("cmds_after") == [],
          (pw.get("told", {}).get("transcript"), pw.get("cmds_after")))
    check("fetch() reads a page that arrives in pieces (not just the first 4 KB); JSON nested too deep "
          "for the badge comes as text; a name resolving to the Mac when connecting is refused",
          ev.get("big") == {"n": 15000, "head": "00"} and ev.get("deep", {}).get("json") is False
          and ev.get("deep", {}).get("n") == 600 and "not a public address" in str(pw.get("rebound")),
          (ev.get("big"), ev.get("deep"), pw.get("rebound")))
    check("removing the program takes its commands and status line from Jarvis; a late picture does not stick",
          pw.get("removed") == {"cmds": [], "status": None}
          and soutw.count("SCRIPT_PICTURE 120x120 f800") == 1, (pw.get("removed"),
          [l for l in soutw if "PICTURE" in l or "SCRIPT_DRAW" in l]))
    check("status() puts a line in Jarvis's status note; picture() fits an image into 120 x 120 and the badge shows it",
          "badge program: focus timer: 12 min left" in pw.get("note", "")
          and ev.get("pic") == {"w": 120, "h": 120} and "SCRIPT_PICTURE 120x120 f800" in soutw,
          (pw.get("note"), ev.get("pic"), [l for l in soutw if "PICTURE" in l or "SCRIPT_DRAW" in l]))
    check("brightness() and mic_level() reach the badge's backlight and microphone",
          "BRIGHTNESS 30" in soutw and ev.get("mic") == 42, (ev.get("mic"), [l for l in soutw if "BRIGHT" in l]))

    # The libraries kept on the badge (badge_scripts/lib) and the home screen: Jarvis sends the
    # files the badge does not have, runs the program on home, and badge_show puts widgets there
    import shutil
    from jarvis import scripts as js
    from jarvis.helmet import Helmet
    from jarvis.tools import execute
    shutil.copytree(ROOT / "badge_scripts" / "lib", sdir / "lib")
    files_dir = tmp / "badge_files"
    fenv = {"JV_FILES_DIR": str(files_dir)}
    prog = ("on('message', function(d) if d.mine then draw({{'fill', 'red'}}) elseif d.release then draw(nil) end end)\n")
    (sdir / "main" / "left-badge.lua").write_text(prog)

    async def home_run(sess):
        for _ in range(100):
            if sess.script_hash == js.sha(js.HOME + prog):
                break
            await asyncio.sleep(0.05)
        out = {"files": sorted(sess.files or {}), "hash_ok": sess.script_hash == js.sha(js.HOME + prog),
               "home": sess.script_home}
        seq = ctx["turn_seq"]
        async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": "show a countdown"}):
            pass
        for _ in range(100):
            if ctx["turn_seq"] > seq:
                break
            await asyncio.sleep(0.05)
        out["turn"] = ctx["turns"][0] if ctx["turn_seq"] > seq else {}
        await asyncio.sleep(3.0)                                    # 2 s, then it rings and Jarvis speaks
        from jarvis.turn import live_status
        out["note"] = live_status(Helmet(ctx, sess), sess.caps)
        out["events"] = {e["name"]: e["data"] for e in list(ctx["script_events"])[:30][::-1]}
        hv = Helmet(ctx, sess)
        out["zh"] = await execute(hv, "badge_show", json.dumps({"kind": "card", "title": "饕餮"}, ensure_ascii=False))
        out["zh_ok"] = await execute(hv, "badge_show", json.dumps({"kind": "card", "title": "专注时间到了", "text": "OK"}))
        out["bad"] = await execute(hv, "badge_show", json.dumps({"kind": "countdown"}))
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"helmet": "main", "node": "left-badge", "data": {"mine": True}}):
            pass
        await asyncio.sleep(0.3)
        out["card"] = await execute(hv, "badge_show", json.dumps({"kind": "card", "title": "Hello", "text": "under the program"}))
        await asyncio.sleep(0.3)
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg",
                             json={"helmet": "main", "node": "left-badge", "data": {"release": True}}):
            pass
        for _ in range(100):                                        # the tap comes at 9 s
            if sess.widget is None:
                break
            await asyncio.sleep(0.05)
        out["after_tap"] = sess.widget
        out["closed"] = [e["data"] for e in list(ctx["script_events"])[:10] if e["name"] == "widget_closed"]
        return out
    hr, south, serrh = await script_run(12, home_run, env=dict(fenv, JV_TAPS="9000"))
    tc = hr.get("turn", {})
    draws = [l for l in south if l.startswith("SCRIPT_DRAW")]
    check("the badge gets the libraries (core, facekit, home, sfx, ui) and runs the program on home",
          hr.get("files") == ["core", "facekit", "home", "sfx", "ui"] and hr.get("hash_ok") and hr.get("home")
          and sorted(p.name for p in files_dir.iterdir()) == ["core", "facekit", "home", "sfx", "ui"],
          (hr.get("files"), hr.get("hash_ok"), sorted(p.name for p in files_dir.iterdir()) if files_dir.exists() else None))
    check("badge_show: Jarvis's LLM puts a countdown on the screen (large digits in a ring); it rings, "
          "Jarvis says what it was given, and the badge tells Jarvis",
          any(t["name"] == "badge_show" and t["ok"] for t in tc.get("tools") or [])
          and any('"0:02",16752394,32,"center"' in l for l in draws) and any('"Done"' in l for l in draws)
          and any(l.startswith("SOUND [[784,160") for l in south)
          and (hr.get("events", {}).get("call:say") or {}).get("args", {}).get("text") == "Tea is ready"
          and (hr.get("events", {}).get("widget_done") or {}).get("title") == "Tea",
          (tc.get("tools"), draws[:3], [l for l in south if l.startswith("SOUND")], hr.get("events", {}).get("widget_done")))
    check("Jarvis's status note says what the badge shows", "the badge shows a finished countdown 'Tea'" in hr.get("note", ""),
          hr.get("note"))
    import re as _re
    def font_cps(p):
        return {int(x, 16) for x in _re.findall(r"/\* U\+([0-9A-F]{4,5}) ", (ROOT / p).read_text())}
    have = font_cps("firmware/ear-voice/components/sdgoods_board/fonts/si_yuan_black_icon_16.c") | \
        font_cps("firmware/ear-voice/main/fonts/badge_zh16.c")
    common = "".join(l.strip() for l in (ROOT / "firmware/ear-voice/tools/zh_common_3500.txt").read_text().splitlines()
                     if not l.startswith("#"))
    check("the list of characters the badge draws matches its fonts (platform + the badge's Chinese font): "
          "all 3500 common characters (General Standard Chinese Characters, level 1), and more",
          {ord(c) for c in js.BADGE_ZH} == {c for c in have if c > 0x7e} and len(common) == 3500
          and set(common) <= js.BADGE_ZH and len(js.BADGE_ZH) == 3548, len(js.BADGE_ZH))
    check("badge_show takes common Chinese and refuses what the badge cannot draw (饕餮), and a countdown "
          "without seconds",
          hr.get("zh_ok", {}).get("ok") and not hr.get("zh", {}).get("ok")
          and "cannot draw 餮饕" in hr.get("zh", {}).get("error", "")
          and "needs seconds" in str(hr.get("bad")), (hr.get("zh_ok"), hr.get("zh"), hr.get("bad")))
    check("while the program holds the screen a widget is a line of text; when it lets go, the card is drawn",
          hr.get("card", {}).get("ok") and "SCRIPT_SHOW Hello ffffff" in south
          and any('"Hello"' in l and '"under the program"' in l for l in draws), (hr.get("card"), draws[-3:]))
    check("a tap closes the widget, and Jarvis knows", hr.get("after_tap") is None and "TAP 120 120" in south
          and any(c.get("why") == "tap" for c in hr.get("closed") or []), (hr.get("after_tap"), hr.get("closed")))

    # again: nothing is sent (the badge names what it keeps); a changed library is sent, and the
    # program loads again; a library gone from the Mac goes from the badge
    def sent_files(err):
        return [l.split("jarvis: file ")[1].split(" (")[0] for l in err.splitlines() if "jarvis: file " in l]

    async def settle(sess):
        await asyncio.sleep(2.0)
        return {"files": dict(sess.files or {})}
    r2, out2, err2 = await script_run(4, settle, env=fenv)
    (sdir / "lib" / "sfx.lua").write_text((sdir / "lib" / "sfx.lua").read_text().replace("beep = {{880, 120}}", "beep = {{900, 120}}"))
    (sdir / "lib" / "extra.lua").write_text("return {x = 1}\n")
    r3, out3, err3 = await script_run(4, settle, env=fenv)
    (sdir / "lib" / "extra.lua").unlink()
    r4, out4, err4 = await script_run(4, settle, env=fenv)
    check("a badge that has the libraries gets none again; a changed or new one is sent and the program "
          "reloads; one removed on the Mac is removed from the badge",
          sent_files(err2) == [] and sorted(sent_files(err3)) == ["extra", "sfx"] and sent_files(err4) == ["extra"]
          and sum("script left-badge running" in l for l in err3.splitlines()) == 1
          and "extra" in r3.get("files", {}) and "extra" not in r4.get("files", {})
          and sorted(p.name for p in files_dir.iterdir()) == ["core", "facekit", "home", "sfx", "ui"],
          (sent_files(err2), sent_files(err3), sent_files(err4),
           [l for l in err3.splitlines() if "running" in l]))
    shutil.rmtree(sdir / "lib")
    (sdir / "main" / "left-badge.lua").unlink()

    # Apps (server/jarvis/apps.py, firmware/ear-voice/main/apps.c): a folder on the Mac with modules,
    # pictures and data; the badge keeps files by SHA-256, so an update sends only what changed
    from PIL import Image
    from jarvis import apps as japps
    adir = tmp / "badge_apps"
    ctx["cfg"]["server"]["apps_dir"] = str(adir)
    apps_store = tmp / "badge_apps_store"
    aenv = {"JV_APPS_DIR": str(apps_store), "JV_PROBE": "5,5"}
    game = adir / "game"
    (game / "img").mkdir(parents=True)
    Image.new("RGB", (400, 300), (0, 0, 255)).save(game / "img" / "bg.png")            # opaque: a JPEG, 240 wide
    spr = Image.new("RGBA", (16, 8), (0, 0, 0, 0))
    for x in range(8):
        for y in range(8):
            spr.putpixel((x, y), (255, 0, 0, 255))
    spr.save(game / "img" / "ship.png")                                                 # transparent parts: a sprite
    (game / "blob.bin").write_bytes(os.urandom(100 * 1024))                             # 4 pieces of 32 KB
    (game / "words.lua").write_text("return {hello = 'hi'}\n")
    (game / "level.txt").write_text("#..#")
    (game / "empty.txt").write_text("")                                                # nothing to send: made on the badge
    import wave as _wave
    with _wave.open(str(game / "beep.wav"), "wb") as w:                                # 44.1 kHz stereo: converted on the Mac
        w.setnchannels(2), w.setsampwidth(2), w.setframerate(44100)
        tt = np.arange(int(44100 * 0.3)) / 44100
        w.writeframes(np.repeat((np.sin(2 * np.pi * 660 * tt) * 20000).astype("<i2"), 2).tobytes())
    (game / "app.json").write_text('{"memory_kb": 1024, "version": "1"}')
    (game / "main.lua").write_text(
        "local w = use 'words'\n"
        "local bw, bh = gfx.load('img/bg.png')\n"
        "local sw, sh = gfx.load('img/ship.png')\n"
        "big = ('x'):rep(400 * 1024)\n"
        "gfx.image('img/bg.png', 0, 0) gfx.image('img/ship.png', 0, 0) gfx.present()\n"
        "local beep = sound.play('beep.wav', {volume = 50}) "
        "on('sound_done', function(id) send('beeped', {mine = id == beep}) end) "
        "on('start', function() send('app', {w = w.hello, level = readfile('level.txt'), bg = {bw, bh}, ship = {sw, sh},"
        " blob = #readfile('blob.bin'), empty = readfile('empty.txt'), mem = perf().memory_kb, img = perf().image_kb}) end)\n"
        "-- not an app to install: the app 'nothing' in a comment, nor say('app \"none\"')\n")
    (sdir / "main" / "left-badge.lua").write_text('app "game"\n')

    def fetched(err):
        return [l.split("apps: ")[1] for l in err.splitlines() if "files to fetch" in l]

    async def app_settle(sess):
        for _ in range(200):
            if any(e["name"] == "app" for e in list(ctx["script_events"])[:5]):
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        for _ in range(30):                                     # its beep ends
            if any(e["name"] == "beeped" for e in list(ctx["script_events"])[:5]):
                break
            await asyncio.sleep(0.05)
        ev = next((e["data"] for e in ctx["script_events"] if e["name"] == "app"), None)
        beeped = next((e["data"] for e in ctx["script_events"] if e["name"] == "beeped"), None)
        ctx["script_events"].clear()
        return {"apps": dict(sess.apps or {}), "ev": ev, "beeped": beeped, "error": sess.script_error}
    a1, aout1, aerr1 = await script_run(8, app_settle, env=aenv)
    built = japps.build(ctx, "game")
    blobs = sorted(p.name for p in (apps_store / "blobs").iterdir()) if (apps_store / "blobs").exists() else []
    screens = [l for l in aout1 if l.startswith("SCRIPT_SCREEN")]
    check("an app: Jarvis installs it before the program that runs it (7 files, a 100 KB one in pieces, and an "
          "empty one the badge makes itself), and the program runs it: modules, readfile, a 1 MB memory limit, "
          "pictures converted on the Mac; `app` in a comment or a string is not an app to install "
          "(a 400 x 300 PNG to a 240 x 180 JPEG, a sprite with transparent parts)",
          a1.get("apps", {}).get("game") == built.hash and a1.get("ev") is not None
          and a1["ev"].get("w") == "hi" and a1["ev"].get("level") == "#..#" and a1["ev"].get("bg") == [240, 180]
          and a1["ev"].get("ship") == [16, 8] and a1["ev"].get("blob") == 100 * 1024 and a1["ev"].get("mem", 0) > 400
          and a1["ev"].get("empty") == ""
          and fetched(aerr1) == ["game: 7 files to fetch (%.0f KB)" % (sum(f["size"] for f in built.files.values()) / 1024)]
          and (apps_store / "game.json").read_text() == built.manifest
          and blobs == sorted(f["sha256"][:32] for f in built.files.values()),
          (a1, fetched(aerr1), blobs, aerr1[-800:]))
    check("the app's pictures on the screen: the sprite's solid red over the blue JPEG",
          any(l.endswith(" f800") for l in screens), screens[:3])
    plays = [l for l in aout1 if l.startswith("SOUND_")]
    done_peak = next((int(l.split()[-1]) for l in plays if l.startswith("SOUND_DONE")), 0)
    check("an app's sound: a 44.1 kHz stereo WAV converted on the Mac (IMA ADPCM, 16 kHz mono) plays at "
          "half volume, and its end reaches the program (on 'sound_done')",
          any(n.startswith("beep.wav: IMA ADPCM 0.3 s") for n in built.notes)
          and any(l.startswith("SOUND_PLAY 1 ") and l.split()[3] == "50" for l in plays)
          and 8000 < done_peak < 11500 and a1.get("beeped") == {"mine": True},
          (built.notes, plays, done_peak))
    a2, aout2, aerr2 = await script_run(4, app_settle, env=aenv)
    # an update whose only new file is empty (the empty file's copy gone): nothing to send, made there
    empty_blob = apps_store / "blobs" / hashlib.sha256(b"").hexdigest()[:32]
    empty_blob.unlink()
    (game / "blank.txt").write_text("")
    a2b, _, aerr2b = await script_run(4, app_settle, env=aenv)
    check("an update that adds only an empty file completes: the badge makes it, nothing is sent",
          a2b.get("apps", {}).get("game") == japps.build(ctx, "game").hash and empty_blob.exists()
          and fetched(aerr2b) == [], (a2b.get("apps"), fetched(aerr2b), aerr2b[-500:]))
    (game / "words.lua").write_text("return {hello = 'hello again'}\n")
    a3, aout3, aerr3 = await script_run(6, app_settle, env=aenv)
    check("again: nothing is sent; a changed module is the only file sent, and the program loads again",
          fetched(aerr2) == [] and "jarvis: app game" not in aerr2 and fetched(aerr3) == ["game: 1 files to fetch (0 KB)"]
          and (a3.get("ev") or {}).get("w") == "hello again"
          and len(list((apps_store / "blobs").iterdir())) == 8, (fetched(aerr2), fetched(aerr3), a3.get("ev")))
    # An install picks up where it stopped: the first 64 KB of a file already on the badge
    (game / "blob.bin").write_bytes(os.urandom(200 * 1024))
    nb = japps.build(ctx, "game")
    big_sha = nb.files["blob.bin"]["sha256"]
    (apps_store / "blobs" / (big_sha[:32] + ".part")).write_bytes(nb.blobs[big_sha][:64 * 1024])
    a4, aout4, aerr4 = await script_run(6, app_settle, env=aenv)
    check("an install picks up where it stopped (64 KB of a 200 KB file kept: 136 KB sent)",
          fetched(aerr4) == ["game: 1 files to fetch (136 KB)"] and (a4.get("ev") or {}).get("blob") == 200 * 1024
          and not any(p.suffix == ".part" for p in (apps_store / "blobs").iterdir())
          and len(list((apps_store / "blobs").iterdir())) == 8, (fetched(aerr4), a4.get("ev")))

    # A video: converted on the Mac (ffmpeg), read from flash a frame at a time, on its sound's clock
    movie = adir / "movie"
    movie.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-filter_complex",
                    "color=c=red:s=64x48:r=30:d=0.5[a];color=c=lime:s=64x48:r=30:d=0.5[b];[a][b]concat=n=2:v=1:a=0[v];"
                    "sine=frequency=500:sample_rate=44100:duration=1[s]",
                    "-map", "[v]", "-map", "[s]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(movie / "clip.mp4")], check=True, capture_output=True)
    (movie / "main.lua").write_text(
        "local v, w, h = video.play('clip.mp4')\n"
        "on('frame', function() gfx.video(v, 0, 0) gfx.present() end)\n"
        "on('video_done', function(id) send('video_done', {mine = id == v, w = w, h = h, playing = video.playing()}) end)\n")
    (sdir / "main" / "left-badge.lua").write_text('app "movie"\n')

    async def watch_video(sess):
        out = {}
        for _ in range(100):
            if any(e["name"] == "video_done" for e in list(ctx["script_events"])[:5]):
                break
            await asyncio.sleep(0.05)
        out["done"] = next((e["data"] for e in ctx["script_events"] if e["name"] == "video_done"), None)
        ctx["script_events"].clear()
        out["removed"] = await japps.remove(sess, ctx, "movie")
        return out
    v1, vout1, verr1 = await script_run(8, watch_video, env=aenv)
    vbuilt = japps.build(ctx, "movie")
    probes = [int(l.split()[-1], 16) for l in vout1 if l.startswith("SCRIPT_SCREEN")]
    colors = []
    for px in probes:                               # RGB565 at 5, 5: red, then green
        c = "red" if px >> 11 > 24 and (px >> 5) & 63 < 12 else "green" if px >> 11 < 6 and (px >> 5) & 63 > 48 else "?"
        if not colors or colors[-1] != c:
            colors.append(c)
    check("an app's video: an MP4 converted on the Mac (JPEG frames, 15 a second, with its sound), played "
          "with its sound track; its frames reach the screen in order (red, then green) and its end reaches "
          "the program (on 'video_done')",
          any(n.startswith("clip.mp4: video 64x48, 15 fps, 1.0 s, with sound") for n in vbuilt.notes)
          and any(l.startswith("SOUND_PLAY") for l in vout1)
          and colors[:2] == ["red", "green"]
          and v1.get("done") == {"mine": True, "w": 64, "h": 48, "playing": False},
          (vbuilt.notes, colors, v1, [l for l in vout1 if l.startswith("SOUND_")], verr1[-600:]))
    shutil.rmtree(movie)
    (sdir / "main" / "left-badge.lua").write_text('app "game"\n')

    # Refused: not enough room; a forged manifest; the tool: list, run (the repo's demo), remove
    async def room(sess):
        for _ in range(100):
            if sess.script_hash is not None and sess.apps is not None:
                break
            await asyncio.sleep(0.05)
        (game / "blob.bin").write_bytes(os.urandom(300 * 1024))
        why = await japps.install(sess, ctx, "game")
        cnonce, snonce = sess.nonces
        sess.app_inbox = asyncio.Queue()
        await sess.send("app", name="game", manifest=nb.manifest, sig="0" * 64)
        forged = await asyncio.wait_for(sess.app_inbox.get(), 5)
        sess.app_inbox = None
        return {"room": why, "forged": forged}
    r5, _, _ = await script_run(4, room, env=dict(aenv, JV_APPS_FREE=str(200 * 1024)))
    check("the badge refuses an app it has no room for, and a manifest not signed with its key",
          "not enough room on the badge" in str(r5.get("room")) and r5.get("forged", {}).get("error") == "bad signature",
          r5)
    # The badge keeps 32 apps at most; collecting files never touches an app it keeps
    for k in range(32):
        (adir / f"tiny{k:02d}").mkdir()
        (adir / f"tiny{k:02d}" / "main.lua").write_text(f"x = {k}\n")

    async def many(sess):
        for _ in range(100):
            if sess.apps is not None and getattr(sess, "sync_task", None) is not None and sess.sync_task.done():
                break
            await asyncio.sleep(0.05)
        out = {"errors": [w for k in range(32) if (w := await japps.install(sess, ctx, f"tiny{k:02d}"))]}
        out["kept"] = sorted(sess.apps)
        return out
    r33, _, err33 = await script_run(12, many, env=aenv)
    tiny_left = sorted(p.stem for p in apps_store.glob("tiny*.json"))
    check("the badge keeps 32 apps at most: the 33rd is refused, and the 32 it keeps keep their files",
          len(r33.get("errors", [])) == 1 and "32 apps at most" in r33["errors"][0] and len(r33.get("kept", [])) == 32
          and len(tiny_left) == 31 and all((apps_store / "blobs" / japps.build(ctx, n).files["main.lua"]["sha256"][:32]).exists()
                                          for n in tiny_left), (r33, len(tiny_left)))
    for k in range(32):
        shutil.rmtree(adir / f"tiny{k:02d}")
    shutil.copytree(ROOT / "badge_apps" / "demo", adir / "demo")

    async def tool_run(sess):
        for _ in range(300):
            if sess.apps is not None and getattr(sess, "sync_task", None) is not None and sess.sync_task.done():
                break                                       # (after the connection's own sync: the game's update)
            await asyncio.sleep(0.05)
        hv = Helmet(ctx, sess)
        out = {"list": await execute(hv, "badge_app", json.dumps({"action": "list"}))}
        out["run"] = await execute(hv, "badge_app", json.dumps({"action": "run", "name": "demo"}))
        await asyncio.sleep(0.8)
        out["file"] = (sdir / "main" / "left-badge.lua").read_text()
        out["bad"] = await execute(hv, "badge_app", json.dumps({"action": "run", "name": "nothing"}))
        out["remove"] = await execute(hv, "badge_app", json.dumps({"action": "remove", "name": "demo"}))
        out["after"] = dict(sess.apps)
        out["file2"] = (sdir / "main" / "left-badge.lua").read_text() if (sdir / "main" / "left-badge.lua").exists() else ""
        api = await (await http.get(f"http://127.0.0.1:{JV}/api/apps")).json()
        out["api"] = [a["name"] for a in api.get("apps", [])]
        return out
    t6, tout6, terr6 = await script_run(20, tool_run, env=aenv)
    demo_screens = [l for l in tout6 if l.startswith("SCRIPT_SCREEN")]
    demo_sounds = [l for l in tout6 if l.startswith("SOUND_")]
    check("the demo plays its music (an MP3 converted on the Mac) in a loop, and it stops when its program goes",
          any(l.startswith("SOUND_PLAY") and l.split()[3:5] == ["40", "1"] for l in demo_sounds)
          and any(l.startswith("SOUND_STOP ") and l.endswith("(1)") for l in demo_sounds), demo_sounds)
    check("badge_app: list names the apps; run installs the demo and makes `app \"demo\"` the program (its "
          "frames reach the screen); an unknown app is refused; remove takes the app and its program away",
          t6.get("list", {}).get("apps") == ["demo", "game"] and t6.get("run", {}).get("ok")
          and t6.get("file") == 'app "demo"\n' and len(demo_screens) >= 3
          and not t6.get("bad", {}).get("ok") and "no app 'nothing'" in t6.get("bad", {}).get("error", "")
          and t6.get("remove", {}).get("ok") and "demo" not in t6.get("after", {}) and t6.get("file2") == ""
          and t6.get("api") == ["demo", "game"],
          ({k: v for k, v in t6.items() if k != "list"}, t6.get("list"), demo_screens[:2], terr6[-600:]))
    # The folder gone: the badge's copy goes at the next connection
    shutil.rmtree(game)
    a7, _, aerr7 = await script_run(4, app_settle, env=aenv)
    check("an app whose folder is gone is removed from the badge when it connects, files and all",
          "game" not in a7.get("apps", {}) and not (apps_store / "game.json").exists()
          and list((apps_store / "blobs").iterdir()) == [], (a7, list((apps_store / "blobs").iterdir())))
    check("no memory errors in the apps (AddressSanitizer)",
          all("ERROR: AddressSanitizer" not in e and "runtime error" not in e for e in (aerr1, aerr3, aerr4, terr6, aerr7)),
          [e[-400:] for e in (aerr1, aerr3, aerr4, terr6, aerr7) if "AddressSanitizer" in e or "runtime error" in e])

    # Permissions (server/jarvis/grants.py): what a program may do through Jarvis
    from jarvis import grants as jgrants
    asks_all = ("on('start', function() say('hi') fetch('https://example.com/x', function() end) "
                "jarvis('visor_set', {open = true}, function() end) tell('hello') picture('camera') "
                "command('ping', 'answers pong', function() return 'pong' end) "
                "ask('what is 2+2', function(a, e) send('asked', {a = a, e = e}) end) "
                "remember('k', 1) after(600, function() send('done', {}) end) end)\n")

    async def in_origin(who, allowed, fn):
        jgrants.origin.set((who, frozenset(allowed)))
        return await fn()

    def denied():
        return sorted({e["data"]["permission"] for e in ctx["script_events"] if e["name"] == "denied"})

    async def perms_run(sess):
        out = {}
        for _ in range(100):
            if sess.script_hash is not None and sess.sync_task and sess.sync_task.done():
                break
            await asyncio.sleep(0.05)
        hv = Helmet(ctx, sess)
        for label, allow in (("none", []), ("all", list(jgrants.PERMS))):
            ctx["script_events"].clear()
            async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                                                                           "code": asks_all, "allow": allow}) as r:
                out[label + "_push"] = r.status
            for _ in range(60):
                if any(e["name"] == "done" for e in ctx["script_events"]):
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.3)
            out[label] = denied()
            out[label + "_asked"] = next((e["data"] for e in ctx["script_events"] if e["name"] == "asked"), None)
            out[label + "_note"] = __import__("jarvis.turn", fromlist=["x"]).live_status(hv, sess.caps)
            out[label + "_cmds"] = [t["function"]["name"] for t in js.command_schemas(hv)]
            await sess.cancel_turn()
        # a turn the program started: only its own tools (its commands only with "commands"; never
        # badge_program, badge_app or standing_add)
        for label, allow in (("talk", ["converse"]), ("talkcmd", ["converse", "commands"])):
            code = ("command('ping', 'answers pong', function() return 'pong' end) "
                    "on('start', function() after(300, function() tell('make the badge show a happy face') end) end)\n")
            async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                                                                           "code": code, "allow": allow}) as r:
                pass
            seq, n = ctx["turn_seq"], len(fake["llm_requests"])
            for _ in range(100):
                if ctx["turn_seq"] > seq:
                    break
                await asyncio.sleep(0.05)
            body = fake["llm_requests"][n] if len(fake["llm_requests"]) > n else {}
            out[label] = sorted(t["function"]["name"] for t in body.get("tools", []))
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                                                                       "code": ""}) as r:
            pass
        # who may grant: badge_program's allow counts in the wearer's turn, not a standing instruction's
        # or a program's
        fake["program_requests"].clear()
        out["by_wearer"] = await asyncio.create_task(in_origin("wearer", jgrants.PERMS, lambda: execute(
            hv, "badge_program", json.dumps({"request": "make the badge show a happy face", "allow": ["camera"]}))))
        out["by_standing"] = await asyncio.create_task(in_origin("standing", jgrants.PERMS, lambda: execute(
            hv, "badge_program", json.dumps({"request": "make the badge show a happy face", "allow": ["internet"]}))))
        out["by_program"] = await asyncio.create_task(in_origin("program", jgrants.PERMS, lambda: execute(
            hv, "badge_program", json.dumps({"request": "make the badge show a happy face", "allow": ["internet"]}))))
        out["gen_note"] = "does NOT have permission" in (fake["program_requests"][0]["system"] if fake["program_requests"] else "")
        # an app: what its app.json declares, once the wearer said yes (their next words, decided by
        # Jarvis's code, not its model); a no grants nothing; a standing instruction's turn asks nobody
        async def wearer_says(text):
            seq = ctx["turn_seq"]
            async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": text}):
                pass
            for _ in range(100):
                if ctx["turn_seq"] > seq:
                    break
                await asyncio.sleep(0.05)
            await asyncio.sleep(0.2)
        out["app_ask"] = await asyncio.create_task(in_origin("wearer", jgrants.PERMS, lambda: execute(
            hv, "badge_app", json.dumps({"action": "run", "name": "netapp"}))))
        await wearer_says("不行")
        out["after_no"] = sorted(jgrants.app_allowed(ctx, "netapp"))
        ctx.pop("pending_grants", None)
        out["app_standing"] = await asyncio.create_task(in_origin("standing", jgrants.PERMS, lambda: execute(
            hv, "badge_app", json.dumps({"action": "run", "name": "netapp"}))))
        out["standing_pending"] = bool(ctx.get("pending_grants"))
        await asyncio.create_task(in_origin("wearer", jgrants.PERMS, lambda: execute(
            hv, "badge_app", json.dumps({"action": "run", "name": "netapp"}))))
        await wearer_says("可以")
        out["app_yes"] = await asyncio.create_task(in_origin("wearer", jgrants.PERMS, lambda: execute(
            hv, "badge_app", json.dumps({"action": "run", "name": "netapp"}))))
        ctx["script_events"].clear()
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg", json={"helmet": "main", "node": "left-badge",
                                                                          "data": {}}) as r:
            pass
        await asyncio.sleep(0.8)
        out["app_denied"] = denied()
        out["list"] = await execute(hv, "badge_permissions", json.dumps({"action": "list"}))
        out["revoke"] = await execute(hv, "badge_permissions", json.dumps({"action": "revoke", "permissions": ["internet"]}))
        ctx["script_events"].clear()
        async with http.post(f"http://127.0.0.1:{JV}/api/script-msg", json={"helmet": "main", "node": "left-badge",
                                                                          "data": {}}) as r:
            pass
        await asyncio.sleep(0.8)
        out["revoked_denied"] = denied()
        out["grant_by_program"] = await asyncio.create_task(in_origin("program", ["internet"], lambda: execute(
            hv, "badge_permissions", json.dumps({"action": "grant", "permissions": ["internet"]}))))
        out["grant_asked"] = await execute(hv, "badge_permissions", json.dumps({"action": "grant", "permissions": ["internet"]}))
        out["grant_pending"] = sorted(jgrants.app_allowed(ctx, "netapp"))
        await wearer_says("yes, go ahead")
        out["grant_back"] = sorted(jgrants.app_allowed(ctx, "netapp"))
        out["mem"] = sorted(p.name for p in (sdir / "main").glob("*.memory.json"))
        # badge_show's spoken end is Jarvis's own words: said even for a program without speak
        shutil.copytree(ROOT / "badge_scripts" / "lib", sdir / "lib")
        async with http.post(f"http://127.0.0.1:{JV}/api/script", json={"helmet": "main", "node": "left-badge",
                                                                       "code": "x = 1\n", "allow": []}) as r:
            out["home_push"] = r.status
        ctx["script_events"].clear()
        out["show"] = await execute(hv, "badge_show", json.dumps({"kind": "countdown", "seconds": 1,
                                                                  "say_at_end": "Tea is ready"}))
        await asyncio.sleep(2.5)
        out["show_denied"] = denied()
        out["show_said"] = (next((e["data"] for e in ctx["script_events"] if e["name"] == "call:say"), {}) or {}).get("args")
        shutil.rmtree(sdir / "lib")
        # an app removed takes its grants with it: another app may come under its name
        out["removed"] = await execute(hv, "badge_app", json.dumps({"action": "remove", "name": "netapp"}))
        out["grants_left"] = jgrants._load(ctx)["apps"].get("netapp")
        return out
    netapp = adir / "netapp"
    netapp.mkdir(parents=True)
    (netapp / "app.json").write_text('{"permissions": ["internet", "speak"]}')
    (netapp / "main.lua").write_text("on('message', function() fetch('https://example.com/y', function() end) "
                                     "remember('mine', 1) end)\n")
    (sdir / "main" / "left-badge.lua").unlink(missing_ok=True)
    pr, pout, perr = await script_run(45, perms_run, env=dict(aenv, JV_FILES_DIR=str(tmp / 'perm_files')))
    check("a program granted nothing (the admin API naming none): say, fetch, visor, tell, the camera and "
          "commands are refused; ask() and remember() are free",
          pr.get("none_push") == 200 and pr.get("none") == ["camera", "commands", "converse", "internet", "move", "speak"]
          and (pr.get("none_asked") or {}).get("a") and "may use: nothing beyond the badge" in pr.get("none_note", ""),
          {k: pr.get(k) for k in ("none_push", "none", "none_asked")})
    check("granted everything (the admin API's default): nothing refused, its voice command is Jarvis's",
          pr.get("all") == [] and pr.get("all_cmds") == ["cmd_ping"] and pr.get("none_cmds") == []
          and "may use: camera, move, internet, speak, converse, commands" in pr.get("all_note", ""),
          {k: pr.get(k) for k in ("all", "all_cmds", "none_cmds")})
    check("a conversation a program starts offers only the tools its permissions allow: never badge_program, "
          "badge_app or standing_add; its own commands only with the commands permission",
          pr.get("talk") and "badge_show" in pr["talk"] and not {"badge_program", "badge_app", "badge_permissions",
                                                                    "standing_add", "cmd_ping"} & set(pr["talk"])
          and "cmd_ping" in (pr.get("talkcmd") or []) and "badge_program" not in (pr.get("talkcmd") or []),
          (pr.get("talk"), pr.get("talkcmd")))
    check("badge_program grants what the wearer asked for in the wearer's turn; not in a standing "
          "instruction's turn; a program's turn may not call it; the program writer is told what is missing",
          pr.get("by_wearer", {}).get("ok") and pr["by_wearer"].get("permissions") == ["camera"]
          and pr.get("by_standing", {}).get("permissions") == ["camera"]
          and not pr.get("by_program", {}).get("ok") and pr.get("gen_note"),
          {k: pr.get(k) for k in ("by_wearer", "by_standing", "by_program", "gen_note")})
    check("an app asks for what it declares; the wearer's next words decide: a no grants nothing, a "
          "standing instruction's turn asks nobody, a yes grants what it declared",
          pr.get("app_ask", {}).get("needs_permission") == ["internet", "speak"] and pr.get("after_no") == []
          and pr.get("app_standing", {}).get("needs_permission") == ["internet", "speak"] and not pr.get("standing_pending")
          and pr.get("app_yes", {}).get("ok") and pr["app_yes"].get("permissions") == ["internet", "speak"]
          and pr.get("app_denied") == [] and pr.get("list", {}).get("granted") == ["internet", "speak"],
          {k: pr.get(k) for k in ("app_ask", "after_no", "app_standing", "standing_pending", "app_yes", "app_denied", "list")})
    check("the wearer takes internet back: refused again; a program cannot grant it back; asked again, "
          "it comes back only with the wearer's yes",
          pr.get("revoke", {}).get("granted") == ["speak"] and pr.get("revoked_denied") == ["internet"]
          and not pr.get("grant_by_program", {}).get("ok") and pr.get("grant_asked", {}).get("asked") == ["internet"]
          and pr.get("grant_pending") == ["speak"] and pr.get("grant_back") == ["internet", "speak"],
          {k: pr.get(k) for k in ("revoke", "revoked_denied", "grant_by_program", "grant_asked", "grant_pending", "grant_back")})
    check("removing an app drops its grants", pr.get("removed", {}).get("ok") and pr.get("grants_left") is None,
          (pr.get("removed"), pr.get("grants_left")))
    check("an app keeps its own memory, apart from the badge's programs'",
          "left-badge.app-netapp.memory.json" in pr.get("mem", []) and "left-badge.memory.json" in pr.get("mem", []),
          pr.get("mem"))
    check("badge_show's spoken end (Jarvis's own words) is said even when the program has no speak",
          pr.get("home_push") == 200 and pr.get("show", {}).get("ok") and pr.get("show_denied") == []
          and (pr.get("show_said") or {}).get("text") == "Tea is ready",
          {k: pr.get(k) for k in ("home_push", "show", "show_denied", "show_said")})
    check("no memory errors with permissions", "ERROR: AddressSanitizer" not in perr and "runtime error" not in perr,
          perr[-400:])
    shutil.rmtree(netapp)
    (sdir / "main" / "left-badge.lua").unlink(missing_ok=True)

    # The left badge's IMU (head.c): imu() for programs; a nod goes to the program and to Jarvis,
    # where a standing instruction on "nod" runs
    (sdir / "main" / "left-badge.lua").write_text(
        "on('start', function() local p, r, y, gx, gy, gz, ax, ay, az, still = imu() "
        "  send('imu', {ok = p ~= nil, az = az, still = still}) end)\n"
        "on('gesture', function(g) send('gesture', g) end)\n")
    from jarvis import standing as jstanding

    async def nod_run(sess):
        hv = Helmet(ctx, sess)
        added = await execute(hv, "standing_add", json.dumps({"instruction": "Say: nodded.", "on": "nod"}))
        seq = ctx["turn_seq"]
        for _ in range(120):                                       # the nod comes at 2 s
            if ctx["turn_seq"] > seq:
                break
            await asyncio.sleep(0.05)
        turn = ctx["turns"][0] if ctx["turn_seq"] > seq else {}
        evs = {e["name"]: e["data"] for e in list(ctx["script_events"])[:20][::-1]}
        jstanding.store(ctx).items.clear()
        return {"added": added, "turn": turn, "events": evs}
    nr, outn, errn = await script_run(8, nod_run, env={"JV_NOD_AT": "2000"})
    ev = nr.get("events", {})
    check("the left badge's IMU: imu() for programs (level and still: 1 g down)",
          (ev.get("imu") or {}).get("ok") is True and abs((ev.get("imu") or {}).get("az", 0) - 1) < 0.01
          and (ev.get("imu") or {}).get("still") is True, ev.get("imu"))
    check("a nod (the badge's own detector) reaches the program and Jarvis, and a standing instruction on "
          "'nod' runs", "GESTURE nod" in outn and ev.get("gesture") == "nod" and nr.get("added", {}).get("ok")
          and "Say: nodded." in (nr.get("turn") or {}).get("transcript", ""),
          ([l for l in outn if "GESTURE" in l], ev.get("gesture"), (nr.get("turn") or {}).get("transcript")))
    (sdir / "main" / "left-badge.lua").unlink()

    # Jarvis writes the program itself (badge_program): the LLM's tool call, the programmer prompt,
    # the badge's check, a fix after an error, giving up and keeping the old one, and reset
    async def programmed(sess):
        await asyncio.sleep(0.5)
        out = {}
        for key, text in [("happy", "make the badge show a happy face"),
                          ("broken", "badge: broken first, then love while speaking"),
                          ("fails", "a badge program that fails"),
                          ("reset", "badge back to normal")]:
            n0, t0 = len(fake["program_requests"]), ctx["turn_seq"]
            async with http.post(f"http://127.0.0.1:{JV}/api/say", json={"session": sess.id, "text": text}) as r:
                assert r.status == 200
            for _ in range(600):
                if ctx["turn_seq"] > t0:
                    break
                await asyncio.sleep(0.05)
            f = sdir / "main" / "left-badge.lua"
            out[key] = {"tools": ctx["turns"][0].get("tools") if ctx["turn_seq"] > t0 else None,
                        "reply": ctx["turns"][0].get("reply") if ctx["turn_seq"] > t0 else None,
                        "attempts": len(fake["program_requests"]) - n0,
                        "file": f.read_text() if f.exists() else None, "hash": sess.script_hash}
        return out
    fake["program_requests"].clear()
    pg, soutp, serrp = await script_run(60, programmed)
    hp, br, fl, rs = (pg.get(k, {}) for k in ("happy", "broken", "fails", "reset"))
    check("'make the badge show a happy face': Jarvis calls badge_program, its LLM writes the Lua, the badge runs it",
          hp.get("tools") and hp["tools"][0]["name"] == "badge_program" and hp["tools"][0]["ok"]
          and hp["attempts"] == 1 and "happy face and arcs" in (hp.get("file") or "")
          and "SCRIPT_FACE happy" in soutp and "SCRIPT_LIGHT 2 99" in soutp
          and hp["hash"] == hashlib.sha256(hp["file"].encode()).hexdigest(), (hp, soutp[-6:]))
    check("a program the badge refuses goes back to the LLM with the error, and the fixed one runs; the "
          "programmer sees the current program", br.get("attempts") == 2 and "love while speaking" in (br.get("file") or "")
          and "syntax error" in fake["program_requests"][2]["last"]
          and "happy face and arcs" in fake["program_requests"][1]["system"], (br, [r["attempt"] for r in fake["program_requests"]]))
    check("a program that keeps failing: three tries, then the old one stays (file and badge) and Jarvis says so",
          fl.get("attempts") == 3 and fl.get("file") == br.get("file") and fl.get("hash") == br.get("hash")
          and fl["tools"][0]["ok"] is False and "did not work" in (fl.get("reply") or ""), fl)
    hist = sorted((sdir / "main" / ".history").glob("left-badge-*.lua")) if (sdir / "main" / ".history").exists() else []
    check("'back to normal': the program is removed; the ones before are kept in .history",
          rs.get("tools") and rs["tools"][0]["ok"] and rs.get("file") is None and rs.get("hash") == ""
          and len(hist) >= 1, (rs, [h.name for h in hist]))
    check("no memory errors with scripts", all("ERROR: AddressSanitizer" not in e and "runtime error" not in e
                                               for e in (serr1, serr2, serr3, serrc, serrp, serrr, serrw)), (serr1 + serr2 + serr3 + serrc + serrp + serrr + serrw)[-600:])

    # revoked on the admin page: the badge says so, keeps its key and does not pair by itself
    async with http.post(f"http://127.0.0.1:{JV}/api/device", json={"device": dev, "revoke": True}) as r:
        assert r.status == 200
    out2, _ = await run_badge(4)
    check("revoked: the badge reports it, keeps its key and does not pair again by itself",
          any("does not know this badge" in l for l in out2) and not any(l.startswith("LINK PAIRING") for l in out2)
          and key_file.read_text() == stored, out2[:5])
    out3, _ = await run_badge(12, approve=True, env={"JV_AUTO_FORGET": "1"})
    dev3, _, key3 = key_file.read_text().partition(":")
    check("holding the dot forgets the pairing; the badge pairs again and comes back online",
          any(l.startswith("LINK PAIRING") for l in out3) and any(l.startswith("LINK ONLINE") for l in out3)
          and dev3 != dev and ctx["devices"].key_for(dev3) == key3, out3[:8])

    # the visor receiver (ESP32-C3) behind the badge: jv_visor_link + a fake receiver in badge_sim
    async def visor_run(mode, seconds):
        task = asyncio.create_task(run_badge(seconds, env={"JV_FAKE_VISOR": mode}))
        got = {"caps": None, "results": [], "states": []}
        t_end = time.monotonic() + seconds
        while time.monotonic() < t_end and not task.done():
            sess = next((s for s in ctx["sessions"].values() if s.node == "left-badge"), None)
            if sess and "visor" in sess.caps and not got["results"]:
                got["caps"] = sorted(sess.caps)
                got["states"].append(sess.state.get("visor"))
                t1 = time.monotonic()
                r1 = await tools.execute(sess, "visor_set", '{"open": true}')
                got["ms"] = round((time.monotonic() - t1) * 1000)
                await asyncio.sleep(0.5)
                got["mid_open"] = sess.state.get("visor")           # 0.83 s to open
                await asyncio.sleep(1.1)                            # (+ up to 0.5 s to the next poll)
                got["states"].append(sess.state.get("visor"))
                r2 = await tools.execute(sess, "visor_set", '{"open": false}')
                r3 = await tools.execute(sess, "visor_set", '{"open": "maybe"}')
                await asyncio.sleep(1.0)
                got["mid_close"] = sess.state.get("visor")          # 1.4 s to close
                await asyncio.sleep(1.4)
                got["states"].append(sess.state.get("visor"))
                got["results"] = [r1, r2, r3]
            elif sess and got["caps"] is None and mode == "dead":
                got["caps"] = sorted(sess.caps)
            await asyncio.sleep(0.05)
        out, err = await task
        return got, out, err

    vis, vout, verr = await visor_run("1", 10)
    r = vis["results"]
    check("visor receiver answering: the badge adds the visor to its caps and reports it closed",
          vis["caps"] == ["battery", "face", "visor"] and vis["states"][:1] == ["closed"], (vis, vout[:6]))
    check("visor_set(open) is acknowledged once the receiver confirms, within a few ticks",
          r and r[0].get("ok") is True and r[0].get("result", {}).get("visor") == "opening" and vis["ms"] < 300
          and "RECEIVER open" in vout, (r, vis.get("ms")))
    check("the badge's visor state follows the receiver: open after the move, closed after closing",
          vis["states"][1:] == ["open", "closed"] and r[1].get("ok") is True and "RECEIVER close" in vout, vis["states"])
    check("a malformed visor argument is refused before it reaches the badge", r[2].get("ok") is False, r[2:])
    rx_lines = [l for l in vout if l.startswith("RECEIVER")]
    check("the visor moves slowly: speed 12 before opening (0.83 s), 7 before closing (1.4 s)",
          rx_lines[:4] == ["RECEIVER speed 12", "RECEIVER open", "RECEIVER speed 7", "RECEIVER close"]
          and vis.get("mid_open") == "opening" and vis.get("mid_close") == "closing", (rx_lines[:5], vis.get("mid_open"), vis.get("mid_close")))
    vis_s, vout_s, _ = await visor_run("stock", 10)
    rx_s = [l for l in vout_s if l.startswith("RECEIVER")]
    check("a stock receiver (speeds 10-50) refuses 7: the badge closes at 10 instead, and the command succeeds",
          rx_s[:4] == ["RECEIVER speed 12", "RECEIVER open", "RECEIVER speed 10", "RECEIVER close"]
          and vis_s["results"] and vis_s["results"][1].get("ok") is True, (rx_s[:5], vis_s.get("results", [])[:2]))
    vis2, vout2, verr2 = await visor_run("dead", 4)
    check("visor receiver silent (unpaired or off): no visor in caps, so Jarvis offers no visor tool",
          vis2["caps"] == ["battery", "face"], (vis2, vout2[:4]))
    task = asyncio.create_task(run_badge(11, env={"JV_FAKE_VISOR": "vanish"}))
    lost, caps_seen = None, None
    for _ in range(200):
        sess = next((s for s in ctx["sessions"].values() if s.node == "left-badge"), None)
        if sess and "visor" in sess.caps:
            caps_seen = True
            await asyncio.sleep(1.6)                     # the receiver loses power
            t1 = time.monotonic()
            lost = await tools.execute(sess, "visor_set", '{"open": true}')
            lost["s"] = round(time.monotonic() - t1, 1)
            await asyncio.sleep(2.5)
            lost["caps_after"] = sorted(sess.caps)
            break
        await asyncio.sleep(0.05)
    vout3, verr3 = await task
    check("receiver lost: the command fails with a reason before Jarvis's own timeout, then the visor leaves the caps",
          caps_seen and lost and lost.get("ok") is False and "receiver" in lost.get("error", "")
          and "timeout" not in lost.get("error", "") and 5.0 <= lost["s"] <= 6.0
          and lost["caps_after"] == ["battery", "face"], lost)
    # a reconnect while a visor command is in flight: Jarvis numbers commands per connection, so
    # the badge must not answer the new connection's command 1 with the old command 1's result
    task = asyncio.create_task(run_badge(14, env={"JV_FAKE_VISOR": "slow"}))
    stale = {}
    for _ in range(200):
        sess = next((s for s in ctx["sessions"].values() if s.node == "left-badge"), None)
        if sess and "visor" in sess.caps:
            first = asyncio.create_task(tools.execute(sess, "visor_set", '{"open": true}'))
            await asyncio.sleep(0.3)
            await sess.ws.close()                             # the Wi-Fi drops mid-command
            for _ in range(100):                              # the badge comes back
                s2 = next((s for s in ctx["sessions"].values() if s.node == "left-badge" and s is not sess), None)
                if s2 and "visor" in s2.caps:
                    break
                await asyncio.sleep(0.05)
            stale["second"] = await tools.execute(s2, "visor_set", '{"open": false}')   # replaces the first
            stale["first"] = await first
            break
        await asyncio.sleep(0.05)
    vout4, verr4 = await task
    check("after a reconnect the new connection's command gets its own answer, not the old command's",
          stale.get("second", {}).get("ok") is True and stale["second"].get("result", {}).get("visor") in ("closed", "closing")
          and stale.get("first", {}).get("ok") is False, stale)
    verr3 += verr4
    check("no memory errors in the visor runs", all("ERROR: AddressSanitizer" not in e and "runtime error" not in e
                                                    for e in (verr, verr2, verr3)), (verr + verr2 + verr3)[-400:])

    # a rogue "Jarvis": answers discovery first (its own WebSocket port), then the real one's
    seen = {"hello": None, "after": []}

    async def rogue_ws(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        first = True
        async for m in ws:                    # every connection: hello, then anything else
            if m.type == WSMsgType.TEXT and first:
                first = False
                seen["hello"] = json.loads(m.data)
                await ws.send_str(json.dumps({"v": 1, "type": "challenge", "snonce": auth.new_nonce(),
                                              "proof": "0" * 64}))
            else:
                seen["after"].append(json.loads(m.data).get("type") if m.type == WSMsgType.TEXT else m.type.name)
        return ws
    rapp = web.Application()
    rapp.router.add_get("/helmet", rogue_ws)
    rr = await start(rapp, ROGUE_WS)
    loop = asyncio.get_running_loop()

    class RogueDiscovery(asyncio.DatagramProtocol):
        def connection_made(self, tr):
            self.tr = tr

        def datagram_received(self, data, addr):
            self.tr.sendto(json.dumps({"v": 1, "type": "here", "port": ROGUE_WS}).encode(), addr)
            if self.real:
                self.tr.sendto(json.dumps({"v": 1, "type": "here", "port": JV}).encode(), addr)
    rd_tr, rd = await loop.create_datagram_endpoint(RogueDiscovery, local_addr=("127.0.0.1", ROGUE_UDP))
    rd.real = False
    out4, err4 = await run_badge(3, port=ROGUE_UDP)
    hello = seen["hello"] or {}
    check("a rogue answering discovery gets no key: the hello carries only an id and a nonce",
          hello.get("type") == "hello" and "key" not in hello and hello.get("device") == dev3
          and len(hello.get("cnonce", "")) == 32, hello)
    check("its fake proof is refused: no auth, no audio, nothing more is sent to it",
          not [t for t in seen["after"] if t not in ("CLOSE", "CLOSED", "CLOSING")]
          and any("pretends to be Jarvis" in l for l in out4)
          and not any(l.startswith("LINK ONLINE") for l in out4), (seen["after"], out4[:5]))
    seen.update(hello=None, after=[])
    rd.real = True
    out5, err5 = await run_badge(4, port=ROGUE_UDP)
    check("with the real Jarvis answering too, the badge skips the rogue and connects to the one that proves the key",
          seen["hello"] is not None and any(l == "LINK ONLINE 127.0.0.1" for l in out5), out5[:6])
    check("no memory errors in these runs either", all("ERROR: AddressSanitizer" not in e and "runtime error" not in e
                                                     for e in (err4, err5)), (err4 + err5)[-400:])
    rd_tr.close()
    await rr.cleanup()

    disc.close()
    await http.close()
    await jr.cleanup()
    await fr.cleanup()


if __name__ == "__main__":
    t = time.time()
    asyncio.run(main())
    ok = sum(r for _, r in results)
    print(f"\n{ok}/{len(results)} passed in {time.time() - t:.1f}s")
    sys.exit(0 if ok == len(results) else 1)
