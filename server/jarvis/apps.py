"""Apps for the badges: programs bigger than one script, with modules, pictures and data.

An app is a folder on this machine (server.apps_dir, default badge_apps/):

    badge_apps/<name>/          name: a-z, 0-9 and _ (24 at most)
        main.lua                the program: a badge's program `app "<name>"` runs it
        *.lua, lib/*.lua        modules: use("enemies") loads enemies.lua, use("lib/path") lib/path.lua
        pictures                .png .jpg .jpeg .gif .bmp .webp: converted for the badge, keeping
                                their names: JPEG when opaque, the badge's sprite format (RGB565 and
                                alpha, firmware/common/media) when they have transparent parts.
                                gfx.image("ship.png", x, y) draws one.
        sounds                  .wav .mp3 .m4a .aac .ogg .opus .flac .aiff .caf: converted to IMA
                                ADPCM, 16 kHz mono (WAV, keeping their names; 4 minutes at most).
                                sound.play("boom.mp3") plays one. A 16-bit WAV converts here; the
                                others need ffmpeg (as for videos) or macOS's afconvert.
        videos                  .mp4 .mov .m4v .webm .mkv .avi: converted to the badge's video
                                format (media_video.h: JPEG frames, at most 240 x 240 and 15 a
                                second, and the sound as IMA ADPCM), keeping their names.
                                video.play("intro.mp4") starts one, gfx.video(id, x, y) draws it.
                                Needs ffmpeg: on the PATH (brew install ffmpeg), or the copy in
                                the imageio-ffmpeg package (pip install imageio-ffmpeg).
        anything else           data the app reads with readfile(path)
        app.json                optional: {"memory_kb": 1024, "version": "2", "max_side": 240,
                                "video_fps": 15, "permissions": ["internet", "speak"]}
                                memory_kb: the Lua memory it needs (default 256, at most 2048);
                                max_side: a picture larger than this on both sides is scaled down to
                                fit max_side x max_side (default 240, the screen); a strip or sheet
                                with one short side keeps its size (up to the badge's 1024 a side);
                                video_fps: the most frames a second a video keeps (1 to 30;
                                default 15: each frame is a JPEG the badge decodes, 240 x 240 in
                                about 30 ms);
                                permissions: what it may do through Jarvis (grants.py), once the
                                wearer agreed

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

NAME = re.compile(r"^[a-z][a-z0-9_]{0,23}$")                   # badge_script_name_ok
PATH = re.compile(r"^(?!/)(?!.*//)(?!.*/$)(?!\.)(?!.*/\.)[A-Za-z0-9_.\-/]{1,63}$")    # badge_script_path_ok
_LUA_TOKEN = re.compile(r"""
      --\[(?P<ce>=*)\[.*?\](?P=ce)\]          # a long comment
    | --[^\n]*                               # a comment
    | \[(?P<se>=*)\[.*?\](?P=se)\]            # a long string
    | "(?:\\.|[^"\\\n])*" | '(?:\\.|[^'\\\n])*'   # a string
    | [A-Za-z_][A-Za-z0-9_]*                 # a name
    | \S                                     # anything else
    """, re.S | re.X)
PICTURES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
SOUNDS = {".wav", ".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".flac", ".aif", ".aiff", ".caf"}
VIDEOS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
VIDEO_SIDE, VIDEO_QUALITY, VIDEO_FPS, MAX_VIDEO_FPS = 240, 75, 15, 30     # media_video.h
MAX_VIDEO_FRAMES, MAX_VIDEO_FRAME = 30 * 600, 128 * 1024
MAX_SOUND_S = 240               # badge_script.h: a sound is at most 2 MB (IMA ADPCM, 16 kHz: 4 min 22 s)
MAX_FILES, MAX_FILE, MAX_APP, MAX_MANIFEST = 256, 12 * 1024 * 1024, 14 * 1024 * 1024, 48 * 1024   # apps.c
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


def lua_tokens(code):
    """Lua source as tokens: names, strings (with their quotes), comments, single characters."""
    return [m.group(0) for m in _LUA_TOKEN.finditer(code or "")]


def uses(code):
    """The apps a program runs: calls app "name" / app("name") / app 'name', not words in its
    comments or strings, nor a field or a function of its own called app."""
    toks = [t for t in lua_tokens(code) if not t.startswith("--")]
    found = set()
    for i, t in enumerate(toks):
        if t != "app" or (i and toks[i - 1] in (".", ":", "function", "local")):
            continue
        arg = toks[i + 2] if i + 2 < len(toks) and toks[i + 1] == "(" else toks[i + 1] if i + 1 < len(toks) else ""
        if len(arg) >= 2 and arg[0] in "'\"" and arg[-1] == arg[0] and NAME.match(arg[1:-1]):
            found.add(arg[1:-1])
    return sorted(found)


# ---------------------------------------------------------------- building
class Built:
    def __init__(self, name):
        self.name = name
        self.manifest = ""          # the text the badge keeps and Jarvis signs
        self.hash = ""              # its SHA-256
        self.blobs = {}             # sha256 -> bytes
        self.files = {}             # path -> {size, sha256}
        self.notes = []             # what was converted
        self.permissions = []       # what app.json asks for (grants.py)
        self.error = None


def _sprite(im):
    """An RGBA picture -> the badge's sprite format (media_image.h): a header, RGB565 (little
    endian; black where nothing shows), then the alpha bytes."""
    import numpy as np
    w, h = im.size
    px = np.asarray(im, dtype=np.uint16).reshape(-1, 4)
    r, g, b, a = px[:, 0], px[:, 1], px[:, 2], px[:, 3]
    color = ((r & 0xf8) << 8) | ((g & 0xfc) << 3) | (b >> 3)
    color[a == 0] = 0
    head = b"SPR1" + w.to_bytes(2, "little") + h.to_bytes(2, "little") + bytes([1, 0, 0, 0])
    return head + color.astype("<u2").tobytes() + a.astype(np.uint8).tobytes()


def _picture(data, max_side):
    """A picture file -> (bytes for the badge, note). Raises ValueError when it is not one."""
    from PIL import Image                   # (the server needs Pillow for pictures anyway: scripts.picture)
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:                  # noqa: BLE001 (Pillow raises many kinds)
        raise ValueError(f"not a picture Pillow reads ({e})") from None
    turned = im.getexif().get(0x0112, 1) not in (0, 1)      # a phone photo's orientation
    if turned:
        from PIL import ImageOps
        im = ImageOps.exif_transpose(im)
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
    if im.format == "JPEG" and size == (w, h) and not turned and not im.info.get("progressive") \
            and not im.info.get("progression") and im.mode in ("RGB", "L"):
        return data, f"JPEG {w}x{h} (as it is)"
    rgb = im.convert("RGB")
    if size != (w, h):
        rgb = rgb.resize(size, Image.LANCZOS)
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=JPEG_QUALITY, progressive=False, optimize=False)
    return buf.getvalue(), f"JPEG {size[0]}x{size[1]}"


# ---------------------------------------------------------------- sounds (media_sound.h)
RATE, BLOCK = 16000, 256                 # IMA ADPCM blocks of 256 bytes: 505 samples
_STEP = [7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66, 73, 80, 88, 97,
         107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
         876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871,
         5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623,
         27086, 29794, 32767]
_INDEX = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8]


def ima_encode(pcm):
    """16 kHz mono int16 samples -> a WAV file, IMA ADPCM (format 0x11, mono, blocks of 256 bytes)."""
    per = (BLOCK - 4) * 2 + 1
    out = bytearray()
    index = 0
    samples = [int(x) for x in pcm]
    for start in range(0, len(samples), per):
        block = samples[start:start + per]
        pred = block[0]
        out += pred.to_bytes(2, "little", signed=True) + bytes([index, 0])
        codes = []
        for x in block[1:]:
            step = _STEP[index]
            diff = x - pred
            code = 0
            if diff < 0:
                code, diff = 8, -diff
            if diff >= step:
                code |= 4
                diff -= step
            if diff >= step >> 1:
                code |= 2
                diff -= step >> 1
            if diff >= step >> 2:
                code |= 1
            d = step >> 3                             # decode it, as the badge will
            if code & 4:
                d += step
            if code & 2:
                d += step >> 1
            if code & 1:
                d += step >> 2
            pred = max(-32768, min(32767, pred - d if code & 8 else pred + d))
            index = max(0, min(88, index + _INDEX[code]))
            codes.append(code)
        codes += [0] * (per - 1 - len(codes))         # (the last block padded: fact says how much plays)
        out += bytes(codes[i] | codes[i + 1] << 4 for i in range(0, len(codes), 2))
    fmt = (0x11).to_bytes(2, "little") + (1).to_bytes(2, "little") + RATE.to_bytes(4, "little") \
        + (RATE * BLOCK // per).to_bytes(4, "little") + BLOCK.to_bytes(2, "little") + (4).to_bytes(2, "little") \
        + (2).to_bytes(2, "little") + per.to_bytes(2, "little")
    body = b"WAVE" + b"fmt " + len(fmt).to_bytes(4, "little") + fmt \
        + b"fact" + (4).to_bytes(4, "little") + len(samples).to_bytes(4, "little") \
        + b"data" + len(out).to_bytes(4, "little") + bytes(out)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def _wav_info(data):
    """(format, channels, rate, bits) of a WAV file, or None."""
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    at = 12
    while at + 8 <= len(data):
        size = int.from_bytes(data[at + 4:at + 8], "little")
        if data[at:at + 4] == b"fmt " and size >= 16:
            f = data[at + 8:at + 24]
            return (int.from_bytes(f[0:2], "little"), int.from_bytes(f[2:4], "little"),
                    int.from_bytes(f[4:8], "little"), int.from_bytes(f[14:16], "little"))
        at += 8 + size + (size & 1)
    return None


def _decoded(data, suffix):
    """Any sound file -> 16 kHz mono int16 samples (numpy). A 16-bit PCM WAV is read here; anything
    else needs ffmpeg or macOS's afconvert. Raises ValueError."""
    import numpy as np
    import shutil
    import subprocess
    import tempfile
    import wave
    info = _wav_info(data)
    if info and info[0] == 1 and info[3] == 16:
        with wave.open(io.BytesIO(data)) as w:
            ch, rate = w.getnchannels(), w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float64)
        x = x.reshape(-1, ch).mean(axis=1)
        if rate != RATE:
            if rate > RATE:                            # a crude low-pass before taking fewer samples
                k = max(1, int(round(rate / RATE)))
                x = np.convolve(x, np.ones(k) / k, mode="same")
            n = int(len(x) * RATE / rate)
            x = np.interp(np.arange(n) * rate / RATE, np.arange(len(x)), x)
        return np.clip(np.round(x), -32768, 32767).astype(np.int16)
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / f"in{suffix}", Path(d) / "out.wav"
        src.write_bytes(data)
        if ffmpeg_path():
            cmd = [ffmpeg_path(), "-v", "error", "-y", "-i", str(src), "-ac", "1", "-ar", str(RATE), "-c:a", "pcm_s16le", str(dst)]
        elif shutil.which("afconvert"):
            cmd = ["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(src), str(dst)]
        else:
            raise ValueError("converting this sound needs ffmpeg (or macOS's afconvert); a 16-bit WAV needs neither")
        r = subprocess.run(cmd, capture_output=True, timeout=120)
        if r.returncode or not dst.is_file():
            raise ValueError(f"not a sound {Path(cmd[0]).name} reads ({r.stderr.decode(errors='replace').strip()[:120]})")
        with wave.open(str(dst)) as w:
            if w.getnchannels() != 1 or w.getframerate() != RATE or w.getsampwidth() != 2:
                raise ValueError(f"{Path(cmd[0]).name} did not make 16 kHz mono")
            return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").copy()


def _sound(data, suffix):
    """A sound file -> (IMA ADPCM WAV bytes for the badge, note). Raises ValueError."""
    info = _wav_info(data)
    if info and info[:3] == (0x11, 1, RATE):           # already what the badge plays
        return data, "IMA ADPCM (as it is)"
    pcm = _decoded(data, suffix)
    secs = len(pcm) / RATE
    if not len(pcm):
        raise ValueError("a sound with no samples")
    if secs > MAX_SOUND_S:
        raise ValueError(f"{secs:.0f} s: a sound is at most {MAX_SOUND_S} s")
    return ima_encode(pcm), f"IMA ADPCM {secs:.1f} s"


# ---------------------------------------------------------------- videos (media_video.h)
def ffmpeg_path():
    """ffmpeg: the one on the PATH, else the copy that comes with the imageio-ffmpeg package (if
    installed); None when there is neither."""
    import shutil
    found = shutil.which("ffmpeg")
    if not found:
        try:
            import imageio_ffmpeg
            found = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:                   # noqa: BLE001 (not installed, or no binary for this machine)
            found = None
    return found


def _ffmpeg():
    found = ffmpeg_path()
    if not found:
        raise ValueError("converting a video needs ffmpeg (pip install imageio-ffmpeg, or brew install ffmpeg)")
    return found


def _source_fps(src):
    """The video's frame rate as ffmpeg reports it, None when it does not say."""
    import subprocess
    r = subprocess.run([_ffmpeg(), "-hide_banner", "-i", str(src)], capture_output=True, timeout=60)
    text = r.stderr.decode(errors="replace")
    if not re.search(r"Stream #\S+.*Video:", text):
        raise ValueError("not a video ffmpeg reads")
    m = re.search(r"Video:.*?([\d.]+) fps", text) or re.search(r"Video:.*?([\d.]+) tbr", text)
    return float(m.group(1)) if m and float(m.group(1)) > 0 else None


def _png_frames(stream):
    """The PNG pictures in a stream of them, one after another, as they come."""
    end = b"IEND\xaeB`\x82"
    buf = b""
    while True:
        chunk = stream.read(1 << 16)
        if chunk:
            buf += chunk
        while (i := buf.find(end)) >= 0:
            yield buf[:i + len(end)]
            buf = buf[i + len(end):]
        if not chunk:
            return


def _video(data, suffix, max_side, fps_max):
    """A video file -> (the badge's video format, note). Frames fit in max_side x max_side (at
    most 240 x 240), at the video's rate or fps_max a second, whichever is less; the sound is
    made as long as the frames. Raises ValueError."""
    import subprocess
    import tempfile
    import numpy as np
    from PIL import Image
    side = min(max_side, VIDEO_SIDE)
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / f"in{suffix}"
        src.write_bytes(data)
        fps = min(fps_max, _source_fps(src) or fps_max)
        frame_us = int(round(1e6 / fps))
        vf = f"fps={1e6 / frame_us:.6f},scale='min(iw,{side})':'min(ih,{side})':force_original_aspect_ratio=decrease"
        cmd = [_ffmpeg(), "-v", "error", "-i", str(src), "-an", "-vf", vf, "-f", "image2pipe", "-c:v", "png", "-"]
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        frames, size, total = [], None, 0
        try:
            for png in _png_frames(proc.stdout):
                im = Image.open(io.BytesIO(png)).convert("RGB")
                size = size or im.size
                if im.size != size:
                    im = im.resize(size)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=VIDEO_QUALITY, progressive=False, optimize=False)
                frames.append(buf.getvalue())
                total += len(frames[-1])
                if len(frames) > MAX_VIDEO_FRAMES or total > MAX_FILE:
                    raise ValueError(f"too long for the badge: over {len(frames) * frame_us / 1e6:.0f} s, "
                                     f"{total // 1024} KB (a file is at most {MAX_FILE // 1024 // 1024} MB)")
                if len(frames[-1]) > MAX_VIDEO_FRAME:
                    raise ValueError("a frame over 128 KB")
        finally:
            proc.kill()
            err = proc.stderr.read().decode(errors="replace").strip()
            proc.wait()
        if not frames:
            raise ValueError(f"no frames ({err[:120] or 'ffmpeg made none'})")
        dst = Path(d) / "sound.wav"
        r = subprocess.run([_ffmpeg(), "-v", "error", "-y", "-i", str(src), "-vn", "-ac", "1", "-ar", str(RATE),
                            "-c:a", "pcm_s16le", str(dst)], capture_output=True, timeout=600)
        pcm = None
        if not r.returncode and dst.is_file():
            import wave
            with wave.open(str(dst)) as w:
                pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    n = len(frames) * frame_us * RATE // 1000000
    audio = b""
    if pcm is not None and len(pcm) and np.abs(pcm).max() > 0:
        pcm = np.concatenate([pcm[:n], np.zeros(max(0, n - len(pcm)), dtype=np.int16)])
        audio = ima_encode(pcm)
    w, h = size
    secs = len(frames) * frame_us / 1e6
    return video_file(frames, w, h, frame_us, audio), \
        f"video {w}x{h}, {1e6 / frame_us:.3g} fps, {secs:.1f} s, {'with sound' if audio else 'silent'}"


def video_file(frames, w, h, frame_us, audio=b""):
    """The badge's video format (media_video.h) from JPEG frames (bytes, each w x h) and a sound
    (a WAV the badge plays, b"" for none)."""
    index, at = [], 32 + (len(frames) + 1) * 4
    for f in frames:
        index.append(at)
        at += len(f)
    index.append(at)
    head = b"VID1" + w.to_bytes(2, "little") + h.to_bytes(2, "little") + len(frames).to_bytes(4, "little") \
        + frame_us.to_bytes(4, "little") + (at if audio else 0).to_bytes(4, "little") \
        + len(audio).to_bytes(4, "little") + bytes(8)
    return head + b"".join(i.to_bytes(4, "little") for i in index) + b"".join(frames) + audio


def _settings(folder):
    """app.json: (settings, memory_kb, max_side). Raises ValueError."""
    p = folder / "app.json"
    s = {}
    if p.is_file():
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except (ValueError, UnicodeDecodeError) as e:
            raise ValueError(f"app.json: {e}") from None
        if not isinstance(s, dict):
            raise ValueError("app.json is not an object")
    try:
        memory_kb, max_side = int(s.get("memory_kb", 0)), int(s.get("max_side", 240))
    except (ValueError, TypeError):
        raise ValueError("app.json: memory_kb and max_side are numbers") from None
    if not 0 <= memory_kb <= MAX_MEMORY_KB:
        raise ValueError(f"app.json: memory_kb is 0 to {MAX_MEMORY_KB}")
    if not 16 <= max_side <= MAX_SIDE:
        raise ValueError(f"app.json: max_side is 16 to {MAX_SIDE}")
    try:
        fps = int(s.get("video_fps", VIDEO_FPS))
    except (ValueError, TypeError):
        raise ValueError("app.json: video_fps is a number") from None
    if not 1 <= fps <= MAX_VIDEO_FPS:
        raise ValueError(f"app.json: video_fps is 1 to {MAX_VIDEO_FPS}")
    from .grants import PERMS
    perms = s.get("permissions", [])
    if not isinstance(perms, list) or any(p not in PERMS for p in perms):
        raise ValueError(f"app.json: permissions is a list of {', '.join(PERMS)}")
    return s, memory_kb, max_side


def _files(folder):
    """(path in the app, file) for every file it sends: not app.json, not hidden ones (.DS_Store, .git)."""
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        if p.is_file() and rel != "app.json" and not any(part.startswith(".") for part in rel.split("/")):
            yield rel, p


def _converted(ctx, rel, p, max_side, fps=VIDEO_FPS):
    """The bytes the badge gets for one file, and a note on what was converted (cached by the
    file's time and size). Raises ValueError."""
    cache = ctx.setdefault("app_build_cache", {})            # path -> (signature, bytes, note)
    st = p.stat()
    sig = (st.st_mtime_ns, st.st_size, max_side, fps)
    if cache.get(str(p), (None,))[0] != sig:
        data, note = p.read_bytes(), None
        if p.suffix.lower() in PICTURES:
            data, note = _picture(data, max_side)
        elif p.suffix.lower() in SOUNDS:
            data, note = _sound(data, p.suffix.lower())
        elif p.suffix.lower() in VIDEOS:
            data, note = _video(data, p.suffix.lower(), max_side, fps)
        elif p.suffix == ".lua":
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("Lua source is UTF-8 text") from None
        cache[str(p)] = (sig, data, note)
    return cache[str(p)][1:]


def build(ctx, name):
    """The app `name` from its folder, ready to send (Built; .error when it cannot be)."""
    b = Built(name)
    folder = apps_dir(ctx) / str(name)
    if not NAME.match(name or ""):
        b.error = "an app name is a-z, 0-9 and _ (24 at most), starting with a letter"
        return b
    if not (folder / "main.lua").is_file():
        b.error = f"no app {name} (no {folder}/main.lua)"
        return b
    try:
        settings, memory_kb, max_side = _settings(folder)
        b.permissions = list(dict.fromkeys(settings.get("permissions", [])))
        for rel, p in _files(folder):
            if not PATH.match(rel):
                raise ValueError(f"{rel}: a path in an app is letters, digits, _ - . and / (63 at most)")
            try:
                data, note = _converted(ctx, rel, p, max_side, int(settings.get("video_fps", VIDEO_FPS)))
            except ValueError as e:
                raise ValueError(f"{rel}: {e}") from None
            if len(data) > MAX_FILE:
                raise ValueError(f"{rel}: {len(data) // 1024} KB, a file is at most {MAX_FILE // 1024 // 1024} MB")
            sha = hashlib.sha256(data).hexdigest()
            b.blobs[sha] = data
            b.files[rel] = {"size": len(data), "sha256": sha}
            if note:
                b.notes.append(f"{rel}: {note}")
        total = sum(f["size"] for f in b.files.values())
        if len(b.files) > MAX_FILES:
            raise ValueError(f"{len(b.files)} files, an app has at most {MAX_FILES}")
        if total > MAX_APP:
            raise ValueError(f"{total // 1024} KB, an app is at most {MAX_APP // 1024 // 1024} MB")
        m = {"name": name, "version": str(settings.get("version", "")), "memory_kb": memory_kb, "files": b.files}
        b.manifest = json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        if len(b.manifest.encode()) > MAX_MANIFEST:
            raise ValueError("the manifest is over 48 KB (fewer or shorter file names)")
    except ValueError as e:
        b.error = str(e)
        return b
    b.hash = hashlib.sha256(b.manifest.encode()).hexdigest()
    return b


def declared(ctx, name):
    """The permissions the app `name` declares (app.json), none when it has no valid one. Read
    only app.json (on every program call: no build)."""
    folder = apps_dir(ctx) / str(name)
    if not NAME.match(str(name)) or not (folder / "main.lua").is_file():
        return set()
    try:
        return set(_settings(folder)[0].get("permissions", []))
    except ValueError:
        return set()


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


async def _send(sess, ctx, name, manifest):
    key = ctx["devices"].key_for(sess.device)
    cnonce, snonce = sess.nonces
    await sess.send(P.APP, name=name, manifest=manifest, sig=auth.app_sig(key, snonce, cnonce, name, manifest))


async def _send_file(sess, name, sha, data, at, progress):
    """app_data from `at` until the file is in. The last answer: app_ack, or app_status (the
    install ended: the last file, or a refusal)."""
    m = {"type": P.APP_ACK}
    while at < len(data):
        await sess.send(P.APP_DATA, name=name, sha=sha, offset=at, b64=base64.b64encode(data[at:at + CHUNK]).decode())
        m = await _answer(sess, name)
        if m.get("type") != P.APP_ACK:
            break
        if m.get("sha") == sha:                 # (out of step: it says where to go on)
            have = int(m.get("have") or 0)
            progress(max(0, have - at))
            at = have
    return m


async def install(sess, ctx, name, built=None):
    """Make the badge keep the app `name` as its folder has it. None when it does, else why not."""
    if sess.apps is None:
        return "this badge takes no apps"
    async with sess.apps_lock:
        b = built or await build_async(ctx, name)
        if b.error:
            return b.error
        if sess.apps.get(name) == b.hash:
            return None
        sess.app_inbox = asyncio.Queue()
        t0, sent = time.monotonic(), 0
        try:
            await _send(sess, ctx, name, b.manifest)
            m = await _answer(sess, name)
            if m.get("type") == P.APP_NEED:
                need = [f for f in m.get("files") or [] if isinstance(f, dict) and f.get("sha") in b.blobs]
                total = sum(len(b.blobs[f["sha"]]) - int(f.get("have") or 0) for f in need)
                log.info("%s/%s: installing %s: %d of %d files, %d KB", sess.helmet, sess.node, name, len(need),
                         len(b.files), total // 1024)

                def progress(n):
                    nonlocal sent
                    sent += n
                    sess.app_progress = {"name": name, "done": sent, "total": total, "t": time.time()}
                for f in need:
                    m = await _send_file(sess, name, f["sha"], b.blobs[f["sha"]], int(f.get("have") or 0), progress)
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
            if not why:
                from . import grants
                grants.drop_app(ctx, name)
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
