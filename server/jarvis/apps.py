"""Apps for the badges: programs bigger than one script, with modules, pictures and data.

An app is a folder on this machine (server.apps_dir, default badge_apps/):

    badge_apps/<name>/          name: a-z, 0-9 and _ (24 at most)
        main.lua                the program: a badge's program `app "<name>"` runs it
        *.lua, lib/*.lua        modules: use("enemies") loads enemies.lua, use("lib/path") lib/path.lua
        pictures                .png .jpg .jpeg .gif .bmp .webp: converted for the badge, keeping
                                their names: JPEG when opaque, the badge's sprite format (RGB565 and
                                alpha, firmware/common/media) when they have transparent parts.
                                gfx.image("ship.png", x, y) draws one.
        anything else           data the app reads with readfile(path)
        app.json                optional: {"memory_kb": 1024, "version": "2", "max_side": 240}
                                memory_kb: the Lua memory it needs (default 256, at most 2048);
                                max_side: a picture larger than this on both sides is scaled down to
                                fit max_side x max_side (default 240, the screen); a strip or sheet
                                with one short side keeps its size (up to the badge's 1024 a side)

build() turns the folder into a manifest {name, version, memory_kb, files: {path: {size, sha256}}}
and the files' bytes. install() sends them (PROTOCOL.md "app"): the manifest signed with the
badge's key over this connection's nonces (auth.app_sig), the badge answers app_need with the files
it lacks (it keeps files by their SHA-256, so an update sends only what changed), then app_data
pieces of 32 KB, each answered with app_ack, and app_status at the end. The badge says what it
keeps in hello ("apps": {name: SHA-256 of the manifest}).

The folder is the truth: when a badge connects (sync), an app it keeps is updated if its folder
changed and removed if its folder is gone; scripts.push installs an app before sending a program
that runs it. Nothing else is installed by itself.
"""
import asyncio
import base64
import hashlib
import io
import json
import logging
import re
import time
from pathlib import Path

from . import auth
from . import protocol as P

log = logging.getLogger("jarvis.apps")

NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
PATH = re.compile(r"^(?!/)(?!.*//)(?!.*/$)(?!\.)(?!.*/\.)[A-Za-z0-9_.\-/]{1,63}$")    # apps.c path_ok
APP_IN_CODE = re.compile(r"""\bapp\s*\(?\s*["']([a-z][a-z0-9_]{0,23})["']""")
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
MAX_FILES, MAX_FILE, MAX_APP = 256, 12 * 1024 * 1024, 14 * 1024 * 1024
MAX_MEMORY_KB, MAX_SIDE, MAX_PIXELS = 2048, 1024, 256 * 1024     # badge_script.h, media_image.h
CHUNK = 32 * 1024               # raw bytes per app_data (44 KB once in base64: the badge's frames are 64 KB)
ANSWER_WAIT = 30.0              # for each answer (a piece written to flash, the manifest checked)
JPEG_QUALITY = 85


def apps_dir(ctx):
    return Path(ctx["cfg"]["server"].get("apps_dir") or "badge_apps")


def names(ctx):
    d = apps_dir(ctx)
    return sorted(p.name for p in d.iterdir() if p.is_dir() and NAME.match(p.name) and (p / "main.lua").is_file()) \
        if d.is_dir() else []


def uses(code):
    """The apps a program runs (app "name")."""
    return sorted(set(APP_IN_CODE.findall(code or "")))


# ---------------------------------------------------------------- building
class Built:
    def __init__(self, name):
        self.name = name
        self.manifest = ""          # the text the badge keeps and Jarvis signs
        self.hash = ""              # its SHA-256
        self.blobs = {}             # sha256 -> bytes
        self.files = {}             # path -> {size, sha256}
        self.notes = []             # what was converted
        self.error = None


def _sprite(im):
    """RGBA picture -> the badge's sprite format (media_image.h)."""
    w, h = im.size
    px = im.tobytes()                       # RGBA
    out = bytearray(b"SPR1" + w.to_bytes(2, "little") + h.to_bytes(2, "little") + bytes([1, 0, 0, 0]))
    color = bytearray(w * h * 2)
    alpha = bytearray(w * h)
    for i in range(w * h):
        r, g, b, a = px[4 * i], px[4 * i + 1], px[4 * i + 2], px[4 * i + 3]
        v = ((r & 0xf8) << 8) | ((g & 0xfc) << 3) | (b >> 3) if a else 0
        color[2 * i] = v & 0xff
        color[2 * i + 1] = v >> 8
        alpha[i] = a
    return bytes(out + color + alpha)


def _picture(data, max_side):
    """A picture file -> (bytes for the badge, note). Raises ValueError when it is not one."""
    from PIL import Image                   # (the server needs Pillow for pictures anyway: scripts.picture)
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:                  # noqa: BLE001 (Pillow raises many kinds)
        raise ValueError(f"not a picture Pillow reads ({e})") from None
    w, h = im.size
    scale = 1.0
    if w > max_side and h > max_side:
        scale = min(max_side / w, max_side / h)
    if w * scale > MAX_SIDE or h * scale > MAX_SIDE:
        scale = min(scale, MAX_SIDE / w, MAX_SIDE / h)
    if w * h * scale * scale > MAX_PIXELS:
        scale = min(scale, (MAX_PIXELS / (w * h)) ** 0.5)
    has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    rgba = im.convert("RGBA") if has_alpha else None
    if rgba is not None and rgba.getextrema()[3][0] == 255:
        rgba = None                         # an alpha channel with nothing transparent: opaque
    size = (max(1, int(w * scale)), max(1, int(h * scale)))
    if rgba is not None:
        if size != (w, h):
            rgba = rgba.resize(size, Image.LANCZOS)
        return _sprite(rgba), f"sprite {size[0]}x{size[1]}"
    if im.format == "JPEG" and size == (w, h) and not im.info.get("progressive") and not im.info.get("progression") \
            and im.mode in ("RGB", "L"):
        return data, f"JPEG {w}x{h} (as it is)"
    rgb = im.convert("RGB")
    if size != (w, h):
        rgb = rgb.resize(size, Image.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=JPEG_QUALITY, progressive=False, optimize=False)
    return buf.getvalue(), f"JPEG {size[0]}x{size[1]}"


def _settings(folder):
    p = folder / "app.json"
    if not p.is_file():
        return {}
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"app.json: {e}") from None
    if not isinstance(s, dict):
        raise ValueError("app.json is not an object")
    return s


def build(ctx, name):
    """The app `name` from its folder, ready to send (Built; .error when it cannot be)."""
    b = Built(name)
    folder = apps_dir(ctx) / name
    if not NAME.match(name or ""):
        b.error = "an app name is a-z, 0-9 and _ (24 at most), starting with a letter"
        return b
    if not (folder / "main.lua").is_file():
        b.error = f"no app {name} (no {folder}/main.lua)"
        return b
    try:
        settings = _settings(folder)
        memory_kb = int(settings.get("memory_kb", 0))
        max_side = int(settings.get("max_side", 240))
        if not 0 <= memory_kb <= MAX_MEMORY_KB:
            raise ValueError(f"app.json: memory_kb is 0 to {MAX_MEMORY_KB}")
        if not 16 <= max_side <= MAX_SIDE:
            raise ValueError(f"app.json: max_side is 16 to {MAX_SIDE}")
    except (ValueError, TypeError) as e:
        b.error = str(e)
        return b
    cache = ctx.setdefault("app_build_cache", {})
    total = 0
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.name == "app.json" and p.parent == folder:
            continue
        rel = p.relative_to(folder).as_posix()
        if any(part.startswith(".") for part in rel.split("/")):
            continue                                        # hidden files (.DS_Store, .git)
        if not PATH.match(rel):
            b.error = f"{rel}: a path in an app is letters, digits, _ - . and / (63 at most)"
            return b
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size, max_side)
        if key in cache:
            data, note = cache[key]
        else:
            data, note = p.read_bytes(), None
            if p.suffix.lower() in PICTURES:
                try:
                    data, note = _picture(data, max_side)
                except ValueError as e:
                    b.error = f"{rel}: {e}"
                    return b
            elif p.suffix == ".lua":
                try:
                    data.decode("utf-8")
                except UnicodeDecodeError:
                    b.error = f"{rel}: Lua source is UTF-8 text"
                    return b
            cache[key] = (data, note)
        if len(data) > MAX_FILE:
            b.error = f"{rel}: {len(data) // 1024} KB, a file is at most {MAX_FILE // 1024 // 1024} MB"
            return b
        sha = hashlib.sha256(data).hexdigest()
        b.blobs[sha] = data
        b.files[rel] = {"size": len(data), "sha256": sha}
        total += len(data)
        if note:
            b.notes.append(f"{rel}: {note}")
    if len(b.files) > MAX_FILES:
        b.error = f"{len(b.files)} files, an app has at most {MAX_FILES}"
    elif total > MAX_APP:
        b.error = f"{total // 1024} KB, an app is at most {MAX_APP // 1024 // 1024} MB"
    if b.error:
        return b
    m = {"name": name, "version": str(settings.get("version", "")), "memory_kb": memory_kb, "files": b.files}
    b.manifest = json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if len(b.manifest.encode()) > 48 * 1024:
        b.error = "the manifest is over 48 KB (fewer or shorter file names)"
    b.hash = hashlib.sha256(b.manifest.encode()).hexdigest()
    return b


async def build_async(ctx, name):
    return await asyncio.get_running_loop().run_in_executor(None, build, ctx, name)


# ---------------------------------------------------------------- installing
def handle(sess, ctx, m):
    """app_need / app_ack / app_status from the badge: for the install going on."""
    if m.get("type") == P.APP_STATUS and m.get("ok") and sess.apps is not None and NAME.match(str(m.get("name"))):
        if m.get("hash"):
            sess.apps[m["name"]] = str(m["hash"])
        else:
            sess.apps.pop(m["name"], None)
    if sess.app_inbox is not None:
        sess.app_inbox.put_nowait(m)


async def _answer(sess, name):
    while True:
        m = await asyncio.wait_for(sess.app_inbox.get(), ANSWER_WAIT)
        if m.get("name") == name:
            return m


def _progress(sess, name, done, total):
    sess.app_progress = {"name": name, "done": done, "total": total, "t": time.time()}


async def _send(sess, ctx, name, manifest):
    key = ctx["devices"].key_for(sess.device)
    cnonce, snonce = sess.nonces
    await sess.send(P.APP, name=name, manifest=manifest, sig=auth.app_sig(key, snonce, cnonce, name, manifest))


async def install(sess, ctx, name, built=None):
    """Make the badge keep the app `name` as its folder has it. None when it does, else why not."""
    if sess.apps is None:
        return "this badge takes no apps"
    if sess.apps_lock is None:
        sess.apps_lock = asyncio.Lock()
    async with sess.apps_lock:
        b = built or await build_async(ctx, name)
        if b.error:
            return b.error
        if sess.apps.get(name) == b.hash:
            return None
        sess.app_inbox = asyncio.Queue()
        t0 = time.monotonic()
        try:
            await _send(sess, ctx, name, b.manifest)
            m = await _answer(sess, name)
            sent = 0
            if m.get("type") == P.APP_NEED:
                need = [f for f in m.get("files") or [] if isinstance(f, dict) and f.get("sha") in b.blobs]
                total = sum(len(b.blobs[f["sha"]]) - int(f.get("have") or 0) for f in need)
                log.info("%s/%s: installing %s: %d of %d files, %d KB", sess.helmet, sess.node, name, len(need),
                         len(b.files), total // 1024)
                for f in need:
                    data, at = b.blobs[f["sha"]], int(f.get("have") or 0)
                    while at < len(data):
                        piece = data[at:at + CHUNK]
                        await sess.send(P.APP_DATA, name=name, sha=f["sha"], offset=at,
                                        b64=base64.b64encode(piece).decode())
                        m = await _answer(sess, name)
                        if m.get("type") != P.APP_ACK:
                            break
                        if m.get("sha") == f["sha"]:
                            sent += max(0, int(m.get("have") or 0) - at)
                            at = int(m.get("have") or 0)
                        _progress(sess, name, sent, total)
                    if m.get("type") != P.APP_ACK:
                        break
            if m.get("type") != P.APP_STATUS:
                return f"the badge stopped answering the install of {name}"
            if not m.get("ok"):
                log.warning("%s/%s: app %s refused: %s", sess.helmet, sess.node, name, m.get("error"))
                return f"the badge refused the app {name}: {m.get('error')}"
            log.info("%s/%s: app %s installed (%d KB sent, %.1f s)", sess.helmet, sess.node, name, sent // 1024,
                     time.monotonic() - t0)
            return None
        except asyncio.TimeoutError:
            return f"the badge did not answer during the install of {name}"
        finally:
            sess.app_inbox = None
            sess.app_progress = None


async def remove(sess, ctx, name):
    if sess.apps is None:
        return "this badge takes no apps"
    if sess.apps_lock is None:
        sess.apps_lock = asyncio.Lock()
    async with sess.apps_lock:
        if name not in sess.apps:
            return None
        sess.app_inbox = asyncio.Queue()
        try:
            await _send(sess, ctx, name, "")
            m = await _answer(sess, name)
            return None if m.get("type") == P.APP_STATUS and m.get("ok") else f"could not remove {name}: {m.get('error')}"
        except asyncio.TimeoutError:
            return "the badge did not answer"
        finally:
            sess.app_inbox = None


async def sync(sess, ctx):
    """On connect: update the apps the badge keeps whose folders changed, remove those whose folders
    are gone. Returns the names updated."""
    if not sess.apps:
        return set()
    updated = set()
    for name in sorted(sess.apps):
        if not (apps_dir(ctx) / name / "main.lua").is_file():
            why = await remove(sess, ctx, name)
            log.info("%s/%s: app %s removed (its folder is gone)%s", sess.helmet, sess.node, name,
                     f": {why}" if why else "")
            continue
        b = await build_async(ctx, name)
        if b.error or sess.apps.get(name) == b.hash:
            if b.error:
                log.warning("%s/%s: app %s not updated: %s", sess.helmet, sess.node, name, b.error)
            continue
        why = await install(sess, ctx, name, b)
        if why:
            log.warning("%s/%s: %s", sess.helmet, sess.node, why)
        else:
            updated.add(name)
    return updated


def describe(ctx, sessions=()):
    """For the admin API and the LLM: the apps here and on each badge."""
    here = []
    for n in names(ctx):
        b = build(ctx, n)
        here.append({"name": n, "files": len(b.files), "kb": sum(f["size"] for f in b.files.values()) // 1024,
                     "hash": b.hash, "error": b.error})
    badges = [{"helmet": s.helmet, "node": s.node, "apps": dict(s.apps), "installing": s.app_progress}
              for s in sessions if getattr(s, "apps", None) is not None]
    return {"apps": here, "badges": badges}
