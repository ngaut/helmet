-- ui: cards, countdowns, counters, lists and progress bars, as shape lists for draw()
local ui = {}

-- "m:ss" (or "h:mm:ss") for ms
function ui.clock(ms)
  local s = math.max(0, (ms + 999) // 1000)
  if s >= 3600 then return string.format('%d:%02d:%02d', s // 3600, s // 60 % 60, s % 60) end
  return string.format('%d:%02d', s // 60, s % 60)
end

-- text in lines of at most n characters, broken at spaces where it can
function ui.lines(text, n)
  local out, line = {}, ''
  for word in tostring(text or ''):gmatch('%S+') do
    while utf8.len(word) and utf8.len(word) > n do       -- a word longer than a line
      if line ~= '' then out[#out + 1] = line line = '' end
      local cut = utf8.offset(word, n + 1)
      out[#out + 1] = word:sub(1, cut - 1)
      word = word:sub(cut)
    end
    local try = line == '' and word or line .. ' ' .. word
    if (utf8.len(try) or #try) > n then
      out[#out + 1] = line
      line = word
    else
      line = try
    end
  end
  if line ~= '' then out[#out + 1] = line end
  return out
end

local function frame(color)
  return {{'fill', 'black'}, {'circle', 120, 120, 117, color or 'cyan', false}}
end

local function title(s, text, color, y)
  if text and text ~= '' then s[#s + 1] = {'text', 120, y or 40, text, color or 'cyan', 16, 'center'} end
end

-- {title, text, color}
function ui.card(t)
  local s = frame(t.color)
  title(s, t.title, t.color)
  local y = t.title and t.title ~= '' and 76 or 60
  for _, line in ipairs(ui.lines(t.text, 18)) do
    if y > 186 then break end
    s[#s + 1] = {'text', 120, y, line, 'white', 16, 'center'}
    y = y + 22
  end
  return s
end

-- {title, left (ms), total (ms), color}: the time left in large digits inside a ring
function ui.countdown(t)
  local color = t.color or 'orange'
  local s = {{'fill', 'black'}, {'arc', 120, 120, 112, 0, 360, 'gray', 6}}
  local frac = t.total and t.total > 0 and math.max(0, math.min(1, t.left / t.total)) or 0
  if frac > 0 then s[#s + 1] = {'arc', 120, 120, 112, 270, 270 + math.floor(360 * frac + 0.5), color, 10} end
  s[#s + 1] = {'text', 120, 98, t.left > 0 and ui.clock(t.left) or (t.done or '0:00'), color, 32, 'center'}
  title(s, t.title, 'white', 150)
  return s
end

-- {title, value, color}
function ui.counter(t)
  local s = frame(t.color)
  title(s, t.title, t.color, 60)
  s[#s + 1] = {'text', 120, 100, tostring(t.value or 0), 'white', 32, 'center'}
  return s
end

-- {title, items, color}: at most 6 lines
function ui.list(t)
  local s = frame(t.color)
  title(s, t.title, t.color)
  for i, item in ipairs(t.items or {}) do
    if i > 6 then break end
    s[#s + 1] = {'circle', 46, 78 + (i - 1) * 24, 3, t.color or 'cyan', true}
    s[#s + 1] = {'text', 56, 69 + (i - 1) * 24, tostring(item):sub(1, 60), 'white', 16}
  end
  return s
end

-- {title, value, max, color}: a bar and "value / max"
function ui.progress(t)
  local s = frame(t.color)
  local max = t.max and t.max > 0 and t.max or 100
  local v = math.max(0, math.min(max, t.value or 0))
  title(s, t.title, t.color, 70)
  s[#s + 1] = {'rect', 40, 112, 160, 16, 'gray', false}
  if v > 0 then s[#s + 1] = {'rect', 42, 114, math.max(1, math.floor(156 * v / max)), 12, t.color or 'cyan', true} end
  s[#s + 1] = {'text', 120, 140, string.format('%s / %s', v, max), 'white', 16, 'center'}
  return s
end

-- one line of text for a widget, when the screen is not free (the program holds it)
function ui.line(t)
  if t.kind == 'countdown' then return (t.title and t.title .. ' ' or '') .. ui.clock(t.left or 0) end
  if t.kind == 'counter' then return (t.title and t.title .. ': ' or '') .. tostring(t.value or 0) end
  if t.kind == 'progress' then return (t.title and t.title .. ' ' or '') .. tostring(t.value or 0) .. '/' .. tostring(t.max or 100) end
  return t.title or t.text or ''
end

return ui
