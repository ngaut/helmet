-- facekit: draws a face style from a short description (a spec) instead of a program. Jarvis's
-- model writes the spec for "make my face ..." (server/jarvis/faces.py); the face library is then
-- just `return use 'facekit'.new{...}`. The moods, blinking, listening, thinking and speaking come
-- from the rules here, so a style is a few lines of data: quick to write, and nothing to debug.
--
-- spec (every field optional):
--   palette    {bg, main, accent, dim}           colours: "#rrggbb" or a name
--   background {kind, color, color2, glyphs, text, density, speed, scanlines}
--              kind: solid, rain, grid, dots, stripes, honeycomb, stars, plasma, radar, terminal
--   eyes       {shape, size, gap, y, glyph, letters, color, highlight}
--              shape: round, oval, rect, rounded, hex, diamond, heart, glyph, letter
--   mouth      {shape, width, y, letter, color}   shape: line, curve, wave, dots, letter, none
--   brows      "mood" (default: only when a mood needs them), "always" or "none"
--   motion     {blink, bob, bob_speed, voice_pulse, jitter, morph}
--              morph 0-2: how much letters and glyphs bend, slant and stretch with the mood (1)
--   moods      {<mood> = {color, eyes, glyph, letters, mouth, background_color}}
--   extras     {{kind = "letter" | "glyph" | "text", value, x, y, size, color}, ...}
local K = {}
local floor, sin, abs, max, min, sqrt = math.floor, math.sin, math.abs, math.max, math.min, math.sqrt

local NAMED = {white = 0xffffff, black = 0, red = 0xff3b30, green = 0x34c759, blue = 0x0a84ff,
  yellow = 0xffd60a, orange = 0xff9f0a, cyan = 0x35c7e8, magenta = 0xff2d92, purple = 0xbf5af2,
  pink = 0xff5fa2, gray = 0x8e8e93, grey = 0x8e8e93}
local function col(c, d)
  if type(c) == 'number' then return floor(c) & 0xffffff end
  if type(c) == 'string' then
    local h = c:match('^#(%x%x%x%x%x%x)$')
    if h then return tonumber(h, 16) end
    if NAMED[c:lower()] then return NAMED[c:lower()] end
  end
  return d
end
local function mix(a, b, t)
  t = max(0, min(1, t))
  local function ch(s) return floor(((a >> s) & 255) * (1 - t) + ((b >> s) & 255) * t) end
  return ch(16) << 16 | ch(8) << 8 | ch(0)
end
local function num(v, d, lo, hi)
  v = tonumber(v) or d
  if lo then v = max(lo, v) end
  if hi then v = min(hi, v) end
  return v
end

-- a 5 x 7 block font for big letters (gfx.text stops at 32 px)
local FONT = {}
for ch, hex in ([[A0e11111f111111 B1e11111e11111e C0e11101010110e D1e11111111111e E1f10101e10101f F1f10101e101010
G0e11101711110f H1111111f111111 I0e04040404040e J0702020202120c K11121418141211 L1010101010101f
M111b1515111111 N11111915131111 O0e11111111110e P1e11111e101010 Q0e11111115120d R1e11111e141211
S0f10100e01011e T1f040404040404 U1111111111110e V11111111110a04 W1111111515150a X11110a040a1111
Y1111110a040404 Z1f01020408101f 00e11131519110e 1040c040404040e 20e11010204081f 31f02040201110e
402060a121f0202 51f101e0101110e 60608101e11110e 71f010204080808 80e11110e11110e 90e11110f01020c
?0e110102040004 !04040404040004 <02040810080402 >08040201020408 *0004150e150400 +0004041f040400
-0000001f000000 =00001f001f0000 ^040a1100000000 _0000000000001f #0a0a1f0a1f0a0a .00000000000c0c]]):gsub('%s', ''):gmatch('(.)(' .. ('%x'):rep(14) .. ')') do
  local rows = {}
  for i = 1, 7 do rows[i] = tonumber(hex:sub(i * 2 - 1, i * 2), 16) end
  FONT[ch] = rows
end
-- draw a block letter centred at cx, cy, h pixels tall; sy squashes it (blink, moods)
local function letter(ch, cx, cy, h, color, sy)
  local rows = FONT[(ch or '?'):upper()] or FONT['?']
  local p = max(1, floor(h / 7))
  local py = max(1, floor(p * (sy or 1)))
  local x0, y0 = floor(cx - p * 5 / 2), floor(cy - py * 7 / 2)
  for r = 1, 7 do
    local bits, c = rows[r], 0
    while c < 5 do
      if bits & (16 >> c) ~= 0 then
        local s = c
        while c < 5 and bits & (16 >> c) ~= 0 do c = c + 1 end
        gfx.rect(x0 + s * p, y0 + (r - 1) * py, (c - s) * p, py, color)
      else
        c = c + 1
      end
    end
  end
end
K.letter = letter

-- a block letter bent by a warp (moods, the voice): each block of the 5 x 7 font moves on its own.
-- w = {sx, sy, shear, bend, lean, wave, ph, dx, dy}: sx, sy stretch; shear slants it (the top moves by
-- shear blocks); bend arches it (the outer columns move bend blocks down, up when negative); lean tilts
-- it (the right side moves lean blocks down); wave ripples the columns (wave blocks, at phase ph)
local function wletter(ch, cx, cy, h, color, w)
  local rows = FONT[(ch or '?'):upper()] or FONT['?']
  local p = max(1, floor(h / 7))
  local pw, ph = max(1, floor(p * w.sx + 0.5)), max(1, floor(p * w.sy + 0.5))
  local ox, oy = cx + (w.dx or 0), cy + (w.dy or 0)
  for c = 0, 4 do
    local u = (c - 2) / 2
    local yc = (w.bend * u * u + w.lean * u + w.wave * sin(c * 1.3 + w.ph)) * p
    local x = ox + (c - 2.5) * pw
    local bit = 16 >> c
    local r = 1
    while r <= 7 do
      if rows[r] & bit ~= 0 then                -- a run down the column, slanted by shear
        local s = r
        while r <= 7 and rows[r] & bit ~= 0 do r = r + 1 end
        if w.shear == 0 then
          gfx.rect(floor(x), floor(oy + (s - 4.5) * ph + yc), pw, (r - s) * ph, color)
        else
          for q = s, r - 1 do
            gfx.rect(floor(x - w.shear * (q - 4) / 3 * p), floor(oy + (q - 4.5) * ph + yc), pw, ph, color)
          end
        end
      else
        r = r + 1
      end
    end
  end
end
K.wletter = wletter

-- how letters bend for a mood and phase; side: 1 the left eye, -1 the right one, 0 the middle
-- (the inner side, toward the nose, is +x for the left eye); amount: the spec's motion.morph
local function warp(mood, phase, level, t, side, amount)
  local sx, sy, shear, bend, lean, wave, dx, dy = 1, 1, 0, 0, 0, 0, 0, 0
  if mood == 'happy' then
    sx, sy, bend, dy = 1.1, 0.85, -0.6, -floor(abs(sin(t / 260)) * 4)
  elseif mood == 'sad' then
    sy, bend, lean, dy = 0.9, 0.6, -0.5 * side, 4
  elseif mood == 'angry' then
    sx, sy, shear, lean, dx = 1.12, 0.9, -0.6 * side, 0.5 * side, ((t // 70) % 2) * 2 - 1
  elseif mood == 'surprised' then
    sx, sy, dy = 0.85, 1.3, -6
  elseif mood == 'sleepy' then
    sy, lean, dy = 0.3, 0.4, 6
  elseif mood == 'thinking' then
    sx, shear, dy = 0.95, 0.7, side == -1 and -6 or 0
  else
    sy = 1 + 0.04 * sin(t / 600)                  -- neutral: breathing
  end
  if phase == 'speaking' then
    wave = 0.2 + level / 120
    sy = sy * (1 + level / 400)
  elseif phase == 'listening' then
    local b = 1 + 0.06 * sin(t / 200)
    sx, sy = sx * b, sy * b
  end
  local a = amount
  return {sx = 1 + (sx - 1) * a, sy = 1 + (sy - 1) * a, shear = shear * a, bend = bend * a, lean = lean * a,
    wave = wave * a, ph = t / 90, dx = floor(dx * a), dy = floor(dy * a)}
end

-- shapes on the unit square (x, y in -1..1, y down)
local function heart(x, y)
  x, y = x * 1.25, -y * 1.25 + 0.3
  local a = x * x + y * y - 1
  return a * a * a - x * x * y * y * y <= 0
end
local SHAPES = {
  round = function(x, y) return x * x + y * y <= 1 end,
  oval = function(x, y) return x * x + y * y <= 1 end,
  rect = function(x, y) return abs(x) <= 1 and abs(y) <= 1 end,
  rounded = function(x, y)
    local a, b = max(0, abs(x) - 0.55), max(0, abs(y) - 0.55)
    return a * a + b * b <= 0.2025
  end,
  hex = function(x, y) return abs(y) <= 0.87 and abs(x) <= 1 - abs(y) * 0.577 end,
  diamond = function(x, y) return abs(x) + abs(y) <= 1 end,
  heart = heart,
}
-- what of the shape a mood keeps; u = x toward the nose
local MOODS = {
  neutral = function(f, x, y) return f(x, y) end,
  happy = function(f, x, y) return f(x, y) and not f(x * 0.9, y - 0.85) and y < 0.35 end,
  sad = function(f, x, y, u) return f(x, y) and y >= -0.15 - 0.55 * u end,
  angry = function(f, x, y, u) return f(x, y) and y >= -0.15 + 0.55 * u end,
  surprised = function(f, x, y) return f(x, y) and (not f(x / 0.62, y / 0.62) or f(x / 0.3, y / 0.3)) end,
  sleepy = function(f, x, y) return f(x, y * 5.5) and y > 0 end,
  thinking = function(f, x, y) return f(x, y) end,
  love = function(_, x, y) return heart(x, y) end,
}

-- one eye's rows for a mood: {dy, x0, x1, ...} in pixels from its centre (left eye; the right
-- one is mirrored), sampled every few pixels; computed once per mood
local function runs(shape, mood, w, h, side, squint)
  local f = SHAPES[shape] or SHAPES.round
  if mood == 'love' then f = heart end
  local keep = MOODS[mood] or MOODS.neutral
  local step = max(3, floor(max(w, h) / 12))
  local out = {}
  for py = -floor(h / 2), floor(h / 2), step do
    local y = py / (h / 2)
    local row, inside, start = {}, false, 0
    for px = -floor(w / 2), floor(w / 2) + step, step do
      local x = px / (w / 2)
      local yy = squint and (y + 0.3) * 1.8 or y
      local on = px <= floor(w / 2) and keep(f, x, yy, x * side) and true or false
      if on and not inside then start, inside = px, true
      elseif not on and inside then row[#row + 1] = start; row[#row + 1] = px; inside = false end
    end
    if #row > 0 then out[#out + 1] = {py, row} end
  end
  out.step = step
  return out
end

local function draw_runs(rs, cx, cy, k, scale, mirror, color)
  local step = rs.step
  local hgt = max(1, floor(step * k * scale + 0.999))
  for i = 1, #rs do
    local r = rs[i]
    local y = floor(cy + r[1] * k * scale)
    local row = r[2]
    for j = 1, #row, 2 do
      local a, b = row[j] * scale, row[j + 1] * scale
      if mirror then a, b = -b, -a end
      gfx.rect(floor(cx + a), y, max(1, floor(b - a)), hgt, color)
    end
  end
end

-- ------------------------------------------------------------ backgrounds
local BG = {}
function BG.solid(S) gfx.clear(S.bg) end
function BG.grid(S, t)
  gfx.clear(S.bg)
  local g = S.gap or 20
  local off = floor(t * S.speed / 60) % g
  for x = 0, 239, g do gfx.rect(x, 0, 1, 240, S.dim) end
  for y = off, 239, g do gfx.rect(0, y, 240, 1, S.dim) end
end
function BG.dots(S, t)
  gfx.clear(S.bg)
  local g = S.gap or 24
  local off = floor(t * S.speed / 80) % g
  for x = g // 2, 239, g do
    for y = (g // 2 + off) % g, 239, g do gfx.rect(x, y, 2, 2, S.dim) end
  end
end
function BG.stripes(S, t)
  local off = floor(t * S.speed / 50) % 30
  for i = -1, 7 do gfx.rect(0, i * 30 + off, 240, 30, S.bands[i % 8 + 1]) end
end
function BG.plasma(S, t)
  local tt = t * S.speed / 900
  for y = 0, 239, 12 do
    local a = 0.5 + 0.5 * sin(y / 31 + tt) * sin(y / 53 - tt * 0.7 + 1)
    gfx.rect(0, y, 240, 12, mix(S.color, S.color2, a))
  end
end
function BG.stars(S, t)
  gfx.clear(S.bg)
  for i = 1, S.count do
    local p = S.pts[i]
    local x = floor((p[1] + t * S.speed * p[3] / 40) % 240)
    gfx.rect(x, p[2], p[3], p[3], p[3] > 1 and S.color or S.dim)
  end
end
function BG.rain(S, t)
  gfx.clear(S.bg)
  local G, n = S.glyphs, #S.glyphs
  for i = 1, #S.cols do
    local c = S.cols[i]
    local head = floor((c.y0 + t * c.v * S.speed / 1000) % 300) - 30
    for k = 0, 7 do
      local y = head - k * 15
      if y > -15 and y < 240 then
        local g = G[(c.seed + (y // 15) * 7 + (t // 180) * (k == 0 and 1 or 0)) % n + 1]
        gfx.text(c.x, y, g, k == 0 and S.head or S.trail[k], 16)
      end
    end
  end
end
function BG.honeycomb(S, t)
  gfx.clear(S.bg)
  local cells, n = S.cells, #S.cells
  for i = 1, n do local c = cells[i] gfx.rect(c[1] - 7, c[2] - 6, 14, 12, S.dim) end
  local hot = (t // 260) % n                      -- three cells light up in turn (copies of the data)
  for _, k in ipairs({hot, (hot * 7) % n, (hot * 13) % n}) do
    local c = cells[k + 1]
    gfx.rect(c[1] - 7, c[2] - 6, 14, 12, S.color)
  end
end
function BG.radar(S, t)
  gfx.clear(S.bg)
  for i = 1, #S.ring do local p = S.ring[i] gfx.rect(p[1], p[2], 2, 2, S.dim) end
  gfx.rect(0, 119, 240, 1, S.dim)
  gfx.rect(119, 0, 1, 240, S.dim)
  local a = t * S.speed / 700
  for r = 8, 116, 6 do
    gfx.rect(floor(120 + r * sin(a)), floor(120 - r * math.cos(a)), 3, 3, S.color)
  end
end
function BG.terminal(S, t)
  gfx.clear(S.bg)
  local lines, n = S.text, #S.text
  local off = floor(t * S.speed / 90) % 22
  for i = 0, 11 do
    local s = lines[(i + floor(t * S.speed / 1980)) % n + 1]
    gfx.text(6, 238 - i * 22 - off, s, S.dim, 16)
  end
end

local function setup_bg(spec, pal)
  local b = spec.background or {}
  local S = {kind = BG[b.kind] and b.kind or 'solid', bg = pal.bg, dim = col(b.dim, pal.dim),
             color = col(b.color, mix(pal.bg, pal.main, 0.55)), color2 = col(b.color2, pal.accent),
             speed = num(b.speed, 1, 0, 4), density = num(b.density, 0.7, 0.1, 1), scanlines = b.scanlines,
             gap = b.gap and floor(num(b.gap, 20, 10, 48)) or nil}
  if S.kind == 'rain' then
    S.glyphs = {}
    for _, c in utf8.codes(tostring(b.glyphs or '01')) do S.glyphs[#S.glyphs + 1] = utf8.char(c) end
    if #S.glyphs == 0 then S.glyphs = {'0', '1'} end
    S.head = col(b.head, mix(pal.main, 0xffffff, 0.6))
    S.trail = {}
    for k = 1, 7 do S.trail[k] = mix(S.color, pal.bg, k / 8) end
    S.cols = {}
    local n = floor(6 + 12 * S.density)
    for i = 1, n do
      S.cols[i] = {x = floor((i - 0.5) * 240 / n) - 4, y0 = (i * 97) % 300, v = 50 + (i * 37) % 70, seed = i * 5}
    end
  elseif S.kind == 'stars' then
    S.count, S.pts = floor(15 + 35 * S.density), {}
    for i = 1, S.count do S.pts[i] = {(i * 71) % 240, (i * 113) % 240, 1 + (i % 3 == 0 and 1 or 0)} end
    S.color = col(b.color, pal.accent)
  elseif S.kind == 'honeycomb' then
    S.cells = {}
    for row = 0, 8 do
      for c = 0, 7 do
        S.cells[#S.cells + 1] = {14 + c * 30 + (row % 2) * 15, 12 + row * 27}
      end
    end
    S.color = col(b.color, pal.main)
  elseif S.kind == 'radar' then
    S.ring = {}
    for _, r in ipairs({40, 80, 114}) do
      for i = 0, r // 4 do
        local a = i / (r // 4) * 6.2832
        S.ring[#S.ring + 1] = {floor(120 + r * sin(a)), floor(120 + r * math.cos(a))}
      end
    end
    S.color = col(b.color, pal.main)
  elseif S.kind == 'terminal' then
    S.text = {}
    for _, s in ipairs(type(b.text) == 'table' and b.text or {}) do S.text[#S.text + 1] = tostring(s):sub(1, 40) end
    if #S.text == 0 then S.text = {'> ready', '> _'} end
  elseif S.kind == 'stripes' or S.kind == 'plasma' then
    S.color = col(b.color, mix(pal.bg, pal.main, 0.4))
    S.bands = {}
    for i = 1, 8 do S.bands[i] = mix(S.color, S.color2, (i - 1) / 7) end
  end
  S.scan = mix(pal.bg, 0, 0.5)
  return S
end

-- ------------------------------------------------------------ the style
function K.new(spec)
  spec = type(spec) == 'table' and spec or {}
  local p = spec.palette or {}
  local pal = {bg = col(p.bg, 0x000000), main = col(p.main, 0x35c7e8)}
  pal.accent = col(p.accent, mix(pal.main, 0xffffff, 0.5))
  pal.dim = col(p.dim, mix(pal.bg, pal.main, 0.22))
  local S = setup_bg(spec, pal)
  local e = spec.eyes or {}
  local shape = (SHAPES[e.shape] or e.shape == 'glyph' or e.shape == 'letter') and e.shape or 'round'
  local size = floor(num(e.size, 48, 16, 90))
  local gap = floor(num(e.gap, 76, 30, 120))
  local ey = floor(num(e.y, 104, 60, 150))
  local ew, eh = size, shape == 'oval' and floor(size * 1.35) or (shape == 'hex' and floor(size * 0.87) or size)
  local m = spec.mouth or {}
  local mshape = m.shape or 'line'
  local mw = floor(num(m.width, 44, 10, 140))
  local my = floor(num(m.y, ey + 66, 120, 225))
  local mo = spec.motion or {}
  local blink = floor(num(mo.blink, 4200, 0, 20000))
  local bob, bob_speed = num(mo.bob, 0, 0, 20), num(mo.bob_speed, 1, 0.1, 5)
  local pulse, jitter = mo.voice_pulse ~= false, num(mo.jitter, 0, 0, 8)
  local morph = num(mo.morph, 1, 0, 2)               -- how much letters bend with the mood
  local brows = spec.brows or 'mood'
  local moods = type(spec.moods) == 'table' and spec.moods or {}
  local extras = type(spec.extras) == 'table' and spec.extras or {}
  local cache = {}

  local function eye_runs(mood, eshape, side, squint)
    local key = mood .. eshape .. side .. (squint and 's' or '')
    local r = cache[key]
    if not r then
      r = runs(eshape, mood, ew, eh, side, squint)
      cache[key] = r
    end
    return r
  end

  local function draw_eye(i, cx, cy, mood, mm, color, k, scale, t, phase, level)
    local eshape = mm.eyes or shape
    if eshape == 'glyph' or eshape == 'letter' then
      if mood == 'love' and not mm.eyes then
        draw_runs(eye_runs('love', 'heart', 1, false), cx, cy, 1, scale, i == 2, color)
        return
      end
      local w = warp(mood, phase, level, t, i == 1 and 1 or -1, morph)
      w.sy = w.sy * k
      if morph == 0 and mood == 'sleepy' then w.sy = 0.25 * k elseif morph == 0 and mood == 'happy' then w.sy = 0.6 * k end
      local sy = w.sy
      if eshape == 'letter' then
        local L = mm.letters or e.letters or {'O', 'O'}
        wletter(tostring(L[i] or L[1] or 'O'), cx, cy, floor(size * scale), color, w)
      else
        local g = tostring(mm.glyph or e.glyph or 'O')
        if FONT[g:upper()] then                         -- big and bold, in the block font
          wletter(g, cx, cy, floor(size * scale), color, w)
        elseif sy < 0.5 then gfx.rect(cx - 14, cy, 28, 4, color)
        else
          local big = not g:find('[\128-\255]')     -- (size 32 has English letters and digits only)
          gfx.text(cx, cy - (big and 16 or 8), g, color, big and 32 or 16, 'center')
        end
      end
      return
    end
    local squint = mood == 'thinking' and i == 2
    local rs = eye_runs(mood, eshape, 1, squint)
    draw_runs(rs, cx, cy, k, scale, i == 2, color)
    if e.highlight ~= false and k > 0.6 and (mood == 'neutral' or mood == 'surprised' or mood == 'thinking') then
      local hs = max(3, floor(size * 0.16 * scale))
      local hx = i == 1 and cx - floor(ew * 0.28 * scale) or cx - floor(ew * 0.28 * scale)
      gfx.rect(hx, cy - floor(eh * 0.3 * scale), hs, hs, pal.accent)
    end
  end

  local function draw_brow(i, cx, cy, mood, color)
    local show = brows == 'always' or (brows == 'mood' and (mood == 'angry' or mood == 'sad' or mood == 'surprised'
      or mood == 'thinking'))
    if not show or brows == 'none' then return end
    local bw, th = floor(ew * 0.9), max(3, floor(size / 12))
    local by = cy - floor(eh / 2) - 12 - (mood == 'surprised' and 8 or 0)
    local inner = i == 1 and 1 or -1              -- toward the nose
    local tilt = mood == 'angry' and 6 or mood == 'sad' and -6 or 0
    if mood == 'thinking' and i == 1 then by = by - 6 end
    for s = 0, 2 do                               -- three steps make the slant
      local x = cx - bw // 2 + s * bw // 3
      local f = (s - 1) * inner                   -- -1 outer .. 1 inner
      gfx.rect(x, by + floor(f * tilt / 2), bw // 3 + 1, th, color)
    end
  end

  local function curve(cx, cy, w, bend, color, th)
    local n = 9
    for i = 0, n - 1 do
      local u = i / (n - 1) * 2 - 1
      gfx.rect(floor(cx - w / 2 + i * w / n), floor(cy - bend * (u * u - 0.5)), floor(w / n) + 1, th, color)
    end
  end

  local function draw_mouth(mood, phase, level, color, t, mm)
    local ms = mm.mouth or mshape
    if phase == 'speaking' then
      local o = 4 + floor(level * 0.32)
      if ms == 'letter' then
        local w = warp(mood, phase, level, t, 0, max(morph, 0.5))
        wletter(tostring(m.letter or 'O'), 120, my, 28 + floor(level * 0.25), color, w)
      else
        gfx.rect(120 - floor(mw * 0.3), my - o // 2, floor(mw * 0.6), o, color)
      end
      return
    end
    if ms == 'none' then return end
    if ms == 'letter' then
      local w = warp(mood, phase, level, t, 0, morph)
      if morph == 0 then w.sy = mood == 'surprised' and 1.3 or mood == 'sleepy' and 0.4 or 1 end
      wletter(tostring(m.letter or 'I'), 120, my, 28, color, w)
      return
    end
    local th = max(3, floor(mw / 14))
    if mood == 'thinking' or ms == 'dots' then
      local k = (t // 300) % 3
      for i = 0, 2 do gfx.rect(106 + i * 12, my - 3, 7, 7, (i == k or ms == 'dots' and mood ~= 'thinking') and color or S.dim) end
    elseif mood == 'surprised' then
      gfx.rect(114, my - 9, 12, 3, color) gfx.rect(114, my + 6, 12, 3, color)
      gfx.rect(111, my - 6, 3, 12, color) gfx.rect(126, my - 6, 3, 12, color)
    elseif mood == 'love' then
      draw_runs(eye_runs('love', 'heart', 1, false), 120, my, 1, 0.35, false, color)
    elseif ms == 'wave' then
      for i = 0, 10 do
        gfx.rect(floor(120 - mw / 2 + i * mw / 11), floor(my + 4 * sin(i * 0.9 + t / 220)), floor(mw / 11) + 1, th, color)
      end
    else
      local bend = mood == 'happy' and 14 or mood == 'sad' and -12 or 0
      local w = mood == 'sleepy' and floor(mw * 0.5) or mw
      if mood == 'angry' then th = th + 2 end
      if ms == 'curve' and bend == 0 then bend = 4 end
      curve(120, my, w, bend, color, th)
    end
  end

  local function draw_extras(color, mood, phase, level, t)
    for _, x in ipairs(extras) do
      local c = col(x.color, color)
      local px, py = floor(num(x.x, 120, 0, 239)), floor(num(x.y, 120, 0, 239))
      if x.kind == 'letter' then
        local side = px < 100 and 1 or px > 140 and -1 or 0
        wletter(tostring(x.value or 'T'), px, py, floor(num(x.size, 28, 7, 90)), c, warp(mood, phase, level, t, side, morph))
      elseif x.kind == 'glyph' then
        local g = tostring(x.value or '*')
        local big = not g:find('[\128-\255]')
        gfx.text(px, py - (big and 16 or 8), g, c, big and 32 or 16, 'center')
      elseif x.kind == 'text' then gfx.text(px, py - 8, tostring(x.value or ''):sub(1, 30), c, 16, 'center') end
    end
  end

  local style = {kit = true}                      -- (home.lua: a facekit style)
  function style.draw(s, dt)
    local t, mood, phase, level = s.t or 0, s.mood or 'neutral', s.phase or 'idle', s.level or 0
    local mm = type(moods[mood]) == 'table' and moods[mood] or {}
    local color = col(mm.color, pal.main)
    if mm.background_color then S.bg = col(mm.background_color, pal.bg) else S.bg = pal.bg end
    BG[S.kind](S, t)
    if S.scanlines then
      for y = 0, 239, 4 do gfx.rect(0, y, 240, 1, S.scan) end
    end
    draw_extras(color, mood, phase, level, t)
    local k = 1                                   -- blink: the eyes close for 150 ms
    if blink > 0 and mood ~= 'sleepy' then
      local b = t % blink
      if b < 150 then k = max(0.1, abs(b - 75) / 75) end
    end
    local scale = 1
    if pulse and phase == 'speaking' then scale = 1 + level / 400 end
    local dy = bob > 0 and floor(bob * sin(t * bob_speed / 400)) or 0
    local jx = jitter > 0 and (t // 90) % 11 == 0 and floor(jitter * sin(t)) or 0
    for i = 1, 2 do
      local cx, cy = 120 + (i == 1 and -1 or 1) * gap // 2 + jx, ey + dy
      draw_eye(i, cx, cy, mood, mm, color, k, scale, t, phase, level)
      draw_brow(i, cx, cy, mood, color)
    end
    draw_mouth(mood, phase, level, col(m.color, color), t, mm)
  end
  return style
end

return K
