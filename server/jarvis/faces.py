"""Face styles: the ear badge's face in a look the wearer asks for ("Matrix style, green code
rain", "a TiDB face"). Nothing is preset: Jarvis's language model writes each style from the
wearer's words as a small Lua library (face.draw), checks it on the badge, and keeps it on the Mac
by name (face_styles/<name>.lua, local data). The style in use goes to the badge as the library
"face" (scripts.libs); home.lua draws it in the frame buffer in every phase, and the firmware
shows it while Jarvis listens, thinks and speaks too (gfx.face, on("mood"), voice_level()).

The badge_face_style tool: make (write a style and use it), use (a kept one, or "normal"),
list, remove. The current choice is face_styles/current.txt, so it stays after a restart."""
import asyncio
import json
import logging
import re
import time
from pathlib import Path

from . import scripts

log = logging.getLogger("jarvis.faces")
NAME = re.compile(r"^[a-z0-9_]{1,24}$")
NORMAL = {"normal", "default", "none", "builtin", "built_in", "off"}
ERROR_WAIT = 3.0                 # a style that fails says so within this (home.lua tries every mood
                                 # in every phase first, one a frame: about 1.1 s; face_error)
GEN_TRIES = 3
# Handed to the model as a finished thought (as Jarvis's turns do: needs Splash on our chat template),
# so it writes the library at once: measured 2026-11-30 on Prime v1.1, its own reasoning before a
# style was 3000-4900 characters, as long as the code itself (~45% of the 3100-3500 tokens). "" = off.
THOUGHT = "Thought done. Reply with the whole library in one lua code block, nothing else."
# The model's recommended sampling (Inkling-2-Mini-Prime's card: temperature 0.6, top_p 1.0; not
# greedy: this family can loop at 0). [llm] face_sampling in config.toml replaces it (A/B tests).
SAMPLING = {"temperature": 0.6, "top_p": 1.0}
MAX_STYLES = 32


def _dir(ctx):
    return Path(ctx["cfg"]["server"].get("face_dir") or "face_styles")


def slug(name):
    """A style's file name from what the model calls it: a-z, 0-9, _."""
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").lower()).strip("_")[:24]
    return s


def names(ctx):
    d = _dir(ctx)
    return sorted(p.stem for p in d.glob("*.lua") if NAME.match(p.stem)) if d.is_dir() else []


def _titles(ctx):
    try:
        t = json.loads((_dir(ctx) / "titles.json").read_text(encoding="utf-8"))
        return t if isinstance(t, dict) else {}
    except (OSError, ValueError):
        return {}


def title(ctx, n):
    """A style's name as the wearer said it ("TiDB Hex"); its file is the slug (tidb_hex)."""
    return str(_titles(ctx).get(n) or n)


def _set_title(ctx, n, name):
    t = _titles(ctx)
    clean = " ".join(str(name or "").split())[:40]
    if clean and slug(clean) == n:
        t[n] = clean
    elif name is None:
        t.pop(n, None)
    _dir(ctx).mkdir(parents=True, exist_ok=True)
    (_dir(ctx) / "titles.json").write_text(json.dumps(t, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def titles(ctx):
    """The kept styles' names, as the wearer said them."""
    return [title(ctx, n) for n in names(ctx)]


def current(ctx):
    """The style in use, or None (the built-in face)."""
    try:
        n = (_dir(ctx) / "current.txt").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return n if n in names(ctx) else None


def code(ctx):
    """The Lua of the style in use (the badge's library "face"), or None."""
    n = current(ctx)
    if not n:
        return None
    try:
        data = (_dir(ctx) / f"{n}.lua").read_bytes()
    except OSError:
        return None
    return data if len(data) <= scripts.MAX_CODE else None


def _set_current(ctx, name):
    d = _dir(ctx)
    d.mkdir(parents=True, exist_ok=True)
    (d / "current.txt").write_text((name or "") + "\n", encoding="utf-8")


def _what(src):
    first = (src.lstrip().splitlines() or [""])[0]
    return first[2:].strip(" -") if first.startswith("--") else ""


def _node(hv):
    return scripts._home_node(hv) or scripts._target(hv)


async def apply(hv):
    """Put the current style on the badge (the library "face"; the program starts again on it).
    None when it runs, else why not."""
    sess = _node(hv)
    if sess is None:
        return "no badge that runs programs is online"
    if getattr(sess, "files", None) is None:
        return "this badge keeps no libraries (update its firmware)"
    await scripts.settled(sess)
    sess.face_error = None
    waiter = asyncio.get_running_loop().create_future()
    sess.face_waiter = waiter
    try:
        why = await scripts.sync_files(sess, hv.ctx)          # the library "face" (or none)
        if why:
            return why
        # The program starts again, so home.lua loads the new style.
        if not await scripts.push(sess, hv.ctx, scripts.wanted(hv.ctx, sess.helmet, sess.node)):
            return sess.script_error or "the badge did not take its program"
        try:
            return await asyncio.wait_for(waiter, ERROR_WAIT)    # (a face_error: home.lua)
        except asyncio.TimeoutError:
            return None
    finally:
        sess.face_waiter = None


def failed(sess, text):
    """home.lua says the style failed (from scripts.handle)."""
    sess.face_error = str(text)[:500]
    w = getattr(sess, "face_waiter", None)
    if w is not None and not w.done():
        w.set_result(sess.face_error)


SYSTEM = """You design a face style for a small round screen on a helmet's ear (the badge): how
its face looks in every mood. Write it as a Lua 5.4 library. Reply with one ```lua code block holding
the whole library, and nothing else. Its first line is a comment naming the style in a few words.

The library returns a table with draw(s, dt). The badge calls it about 30 times a second to draw
one frame of the face into a 240 x 240 frame buffer (it shows the frame itself afterwards):
  s.mood    "neutral", "happy", "sad", "angry", "surprised", "sleepy", "thinking" or "love"
            (while the wearer talks it is "surprised"; while Jarvis thinks, "thinking")
  s.phase   "idle", "listening" (the wearer talks), "thinking" or "speaking" (Jarvis talks)
  s.level   how loud Jarvis's voice is now, 0..100 (0 unless speaking): move a mouth or a part with it
  s.t       milliseconds (a clock for animation); dt: milliseconds since the last frame
Drawing (x, y from 0 to 239, whole numbers only; colours as 0xrrggbb, "#rrggbb" or names: white, red, green, blue,
yellow, orange, cyan, magenta, purple, pink, gray, black):
  gfx.clear(color)
  gfx.rect(x, y, w, h, color)                  filled; the main tool (no lines, circles or polygons:
                                               build curves from rows of rects)
  gfx.text(x, y, text, color [, size [, align]]) -> width   top-left at x, y; size 16 (letters,
                                               digits and common Chinese) or 32 (English letters
                                               and digits only); align "center" (x is the middle)
                                               or "right"
  gfx.pixels(x, y, w, h, rgb565_le_string)     raw pixels (rarely needed)
Also: now(), math, string, table, utf8. Nothing else: no gfx.present, on(), timers, draw(),
face(), print in a loop. Keep state in locals of the library (e.g. falling characters).

The frame buffer is the middle of the round screen; the ring around it is the side lighting.
Fill the whole 240 x 240 square with the style: a background motif across all of it (not a small
panel), and big eyes, each about 40 to 70 px, that read from a metre away. Black is off.

Requirements:
- Follow the wearer's description closely: its colours, motifs, letters, mood and feel. If it
  names a brand or a film, use its colours, shapes and atmosphere, not a copy of its logo.
- Rich, not sparse: e.g. a code rain wants 14 to 20 columns, each with a trail of 6 to 10
  characters fading from bright to dark; a pattern style wants the pattern over the whole square.
- Every mood looks clearly different (eyes and brows shaped differently, colour or motion), and
  the eyes blink now and then (except sleepy).
- listening: attentive; thinking: something keeps moving; speaking: a mouth or a part follows
  s.level frame by frame.
- Fast: each draw must stay under 15000 Lua steps: at most about 250 gfx calls, no per-pixel
  loops over the screen, precompute tables outside draw. Draw the whole frame each time (start
  with gfx.clear) unless you keep track of what changed.
- Under 150 lines.
- Every x, y, w and h passed to gfx.rect, gfx.text and gfx.pixels must be a whole number: a
  fraction is an error ("number has no integer representation"). Anything computed with /,
  math.sin, s.level * 0.3, dt and the like is a fraction: wrap it in math.floor(...) before
  drawing, or use // with whole numbers.

Example, "simple soft cyan eyes":
```lua
-- Soft eyes: two rounded eyes, a mouth that moves with the voice
local face = {}
local C = {neutral = 0x35c7e8, happy = 0x5fe39a, sad = 0x6f8cff, angry = 0xff5a4e, surprised = 0xffd34e,
           sleepy = 0x7a8aa0, thinking = 0xb48cff, love = 0xff5fa2}
local function blob(x, y, w, h, col)            -- a rounded block from three rects
  local r = math.min(w, h) // 4
  gfx.rect(x - w // 2 + r, y - h // 2, w - 2 * r, h, col)
  gfx.rect(x - w // 2, y - h // 2 + r, w, h - 2 * r, col)
end
function face.draw(s, dt)
  local m, col = s.mood, C[s.mood] or C.neutral
  gfx.clear('black')
  local h = ({happy = 16, sleepy = 6, surprised = 58})[m] or 44
  if m ~= 'sleepy' and s.t % 4200 < 130 then h = 4 end
  for i, x in ipairs({84, 156}) do
    if m == 'love' then
      blob(x - 9, 98, 22, 22, col) blob(x + 9, 98, 22, 22, col) blob(x, 114, 30, 18, col)
    else
      blob(x, 104, 32, h, col)
      if m == 'angry' then                      -- brows: low at the inner ends
        gfx.rect(x - 20, i == 1 and 70 or 76, 20, 8, col) gfx.rect(x, i == 1 and 76 or 70, 20, 8, col)
      end
      if m == 'sad' then gfx.rect(x - 18, 78, 36, 6, col) end
    end
  end
  if m == 'thinking' then
    local k = (s.t // 300) % 3
    for i = 0, 2 do gfx.rect(102 + i * 14, 168, 8, 8, i == k and col or 0x303840) end
  end
  if s.phase == 'speaking' then blob(120, 172, 46, 4 + s.level * 30 // 100, col) end
end
return face
```"""


async def make(hv, name, description):
    """Write a style for `description` with the language model, try it on the badge, keep it."""
    ctx = hv.ctx
    n = slug(name) or slug(description)[:24] or "style"
    if n in NORMAL:
        n = n + "_style"
    if n not in names(ctx) and len(names(ctx)) >= MAX_STYLES:
        return {"ok": False, "error": f"{MAX_STYLES} styles are kept already: remove one first"}
    before = current(ctx)
    path = _dir(ctx) / f"{n}.lua"
    old = path.read_bytes() if path.exists() else None
    system = SYSTEM
    if old is not None:                               # the same name again: change that style
        system += ("\n\nThe style '" + n + "' is now:\n```lua\n" + old.decode("utf-8", "replace")
                   + "\n```\nChange it as the wearer asks; keep what they did not ask to change.")
    messages = [{"role": "system", "content": system},
                {"role": "user", "content": f"The wearer wants: {str(description)[:2000]}"}]
    t0 = time.monotonic()
    err = None
    sampling = {**SAMPLING, **(ctx["cfg"]["llm"].get("face_sampling") or {})}
    for attempt in range(GEN_TRIES):
        stats, t1 = {}, time.monotonic()
        try:
            text, _ = await ctx["llm"].stream(messages, None, lambda s: None, stats=stats, thought=THOUGHT,
                                              overrides=sampling)
        except Exception as e:                                        # noqa: BLE001
            return {"ok": False, "error": f"could not write it: {e}"}
        llm_s = time.monotonic() - t1
        src = scripts._code_of(text)
        err = (scripts.check(src) if src else "the answer had no library in it") or (
            None if "draw" in src and "return" in src else "it must return a table with draw(s, dt)")
        t2 = time.monotonic()
        if not err:
            _dir(ctx).mkdir(parents=True, exist_ok=True)
            path.write_text(src, encoding="utf-8")
            if old is None or name:
                _set_title(ctx, n, name)
            _set_current(ctx, n)
            err = await apply(hv)
        # Where the time goes: the model's own reasoning, its answer, the code, the try on the badge
        tm = stats.get("timings") or {}
        log.info("face style %s, attempt %d: llm %.1f s (sampling %s, reasoning %d chars, answer %d chars, code %d "
                 "bytes, %s tokens at %.0f tok/s, draft accepted %s), try %.1f s", n, attempt + 1, llm_s, sampling,
                 stats.get("reasoning_chars", 0), len(text or ""), len(src.encode()), tm.get("predicted_n"),
                 tm.get("predicted_per_second") or 0,
                 f"{tm['draft_n_accepted'] / tm['draft_n']:.0%}" if tm.get("draft_n") else "?", time.monotonic() - t2)
        log.info("face style %s, attempt %d for %r: %s", n, attempt + 1, str(description)[:80], err or "running")
        scripts._events(ctx).appendleft({"name": "face_style", "data": {"name": n, "attempt": attempt + 1,
                                         "error": err}, "t": time.strftime("%H:%M:%S")})
        if not err:
            return {"ok": True, "done": f"the badge's face is now the style '{title(ctx, n)}'"
                    + (f" ({_what(src)})" if _what(src) else ""), "name": title(ctx, n),
                    "kept": titles(ctx), "seconds": round(time.monotonic() - t0, 1)}
        messages += [{"role": "assistant", "content": text},
                     {"role": "user", "content": f"The badge could not run it: {err}\n"
                                                 "Fix it and answer with the whole library again."}]
    if old is None:                                   # nothing worked: as before
        path.unlink(missing_ok=True)
        _set_title(ctx, n, None)
    else:
        path.write_bytes(old)
    _set_current(ctx, before)
    await apply(hv)
    return {"ok": False, "error": f"the style did not work: {err}"}


async def use(hv, name):
    ctx = hv.ctx
    n = slug(name)
    if n in NORMAL or not n:
        _set_current(ctx, None)
        err = await apply(hv)
        return {"ok": not err, "done": "the badge shows its built-in face"} if not err else {"ok": False, "error": err}
    if n not in names(ctx):
        return {"ok": False, "error": f"no style named {name}", "kept": titles(ctx)}
    before = current(ctx)
    _set_current(ctx, n)
    err = await apply(hv)
    if err:
        _set_current(ctx, before)
        await apply(hv)
        return {"ok": False, "error": f"the style {title(ctx, n)} did not run: {err}"}
    return {"ok": True, "done": f"the badge's face is now the style '{title(ctx, n)}'"}


def listing(ctx):
    d = _dir(ctx)
    out = []
    for n in names(ctx):
        try:
            what = _what((d / f"{n}.lua").read_text(encoding="utf-8"))
        except OSError:
            what = ""
        out.append({"name": title(ctx, n), "what": what})
    return {"ok": True, "styles": out, "in_use": title(ctx, current(ctx)) if current(ctx) else "normal"}


async def remove(hv, name):
    ctx = hv.ctx
    n = slug(name)
    if n not in names(ctx):
        return {"ok": False, "error": f"no style named {name}", "kept": titles(ctx)}
    was = current(ctx) == n
    shown = title(ctx, n)
    (_dir(ctx) / f"{n}.lua").unlink()
    _set_title(ctx, n, None)
    if was:
        _set_current(ctx, None)
        await apply(hv)
    return {"ok": True, "done": f"removed the style {shown}" + (" (the built-in face is back)" if was else "")}


async def tool(hv, args):
    """badge_face_style."""
    action = args.get("action")
    if action == "list":
        return listing(hv.ctx)
    if action == "make":
        if not str(args.get("request") or "").strip():
            return {"ok": False, "error": "make needs request: the look the wearer wants, in their words"}
        return await make(hv, args.get("name") or "", args["request"])
    if action == "use":
        return await use(hv, args.get("name") or "normal")
    if action == "remove":
        return await remove(hv, args.get("name") or "")
    return {"ok": False, "error": f"unknown action {action}"}
