-- home: the badge's own screen under every program; shows what Jarvis puts on it (badge_show), and
-- the questions it asks (badge_ask: a tap on an option answers; the wearer may say it instead)
local core, ui, sfx = use 'core', use 'ui', use 'sfx'
local w, timer, gone                       -- the widget showing, its every(), its auto-close

local function stop()
  if timer then cancel(timer) timer = nil end
  if gone then cancel(gone) gone = nil end
end

local function render()
  if not w then return end
  if w.kind == 'countdown' then w.left = w.ends and math.max(0, w.ends - now()) or 0 end
  if core.app_screen then                  -- the program holds the screen: a line of text instead
    show(ui.line(w), 0, w.color)
  else
    core.draw(ui[w.kind](w))
  end
end

local function close(why)
  if not w then return end
  local id = w.id
  stop()
  w = nil
  if core.app_screen then show(nil) else core.draw(nil) end
  send('widget_closed', {id = id, why = why})
end

local KINDS = {card = true, countdown = true, counter = true, list = true, progress = true, ask = true}

-- a tap on the question (badge_ask): an option answers it (multi: ticks it; "ok" answers)
local function ask_tap(x, y)
  if w.answered then return end
  for _, h in ipairs(w.hits or {}) do
    if x >= h[1] - 10 and x < h[1] + h[3] + 10 and y >= h[2] - 2 and y < h[2] + h[4] + 2 then
      local picked
      if h[5] == 0 then
        picked = {}
        for i, o in ipairs(w.options) do if w.checked[i] then picked[#picked + 1] = o end end
      elseif w.multi then
        w.checked[h[5]] = not w.checked[h[5]] or nil
        return render()
      else
        picked = {w.options[h[5]]}
      end
      w.answered = true                          -- (Jarvis sends the next question, or takes it away)
      return send('ask_answer', {id = w.id, picked = picked})
    end
  end
end

local function open(d)
  if d.kind == 'clear' then return close('jarvis') end
  if not KINDS[d.kind] then return end
  stop()
  w = d
  if w.kind == 'ask' then w.checked = {} end
  if w.kind == 'countdown' then
    w.total = (d.total or d.seconds or 0) * 1000
    w.ends = now() + (d.seconds or 0) * 1000
    timer = every(1000, function()
      render()
      if w.left <= 0 then
        cancel(timer) timer = nil
        w.done = d.done or 'Done'
        render()
        sfx.play('chime')
        if d.say and d.say ~= '' then say(d.say) end
        send('widget_done', {id = w.id, kind = 'countdown', title = w.title})
        gone = after(60000, function() gone = nil close('timeout') end)
      end
    end)
  end
  if d.for_seconds and d.for_seconds > 0 then
    gone = after(d.for_seconds * 1000, function() gone = nil close('timeout') end)
  end
  render()
end

core.listen('message', function(d)
  if type(d) == 'table' and type(d.widget) == 'table' then open(d.widget) end
end)
core.listen('touch', function(kind, x, y)    -- a tap on the widget closes it; on a question, answers
  if not w or core.app_screen then return end
  if w.kind ~= 'ask' then return close('tap') end
  if x and y then ask_tap(x, y) end
end)
core.on_release(render)

-- A face style (the library "face", which Jarvis writes on request and keeps on the badge): it
-- draws the face in the frame buffer while nothing else holds the screen, in every phase.
-- face.draw(s, dt): s.mood, s.phase, s.level (Jarvis's voice, 0..100), s.t (ms). A style that
-- fails is reported once and the built-in face comes back.
local okf, style = pcall(use, 'face')
if okf and type(style) == 'table' and type(style.draw) == 'function' then
  local st = {mood = 'neutral', phase = 'idle', level = 0, t = 0}
  local acc, showing, failed = 0, false, false
  -- First, every mood in every phase once (one a frame, not shown): a style that
  -- fails in a mood it was not tried in is caught now, while Jarvis waits for face_ok or
  -- face_error. A facekit style (style.kit) needs only each mood once: its phases only move what
  -- every mood draws, and facekit's own tests try them all (about 0.25 s instead of 1 s).
  local MOODS = {'neutral', 'happy', 'sad', 'angry', 'surprised', 'sleepy', 'thinking', 'love'}
  local PHASES = {'idle', 'listening', 'thinking', 'speaking'}
  local tries = style.kit and #MOODS or #MOODS * #PHASES
  local tried, told = 0, false              -- (told: face_ok sent)
  core.listen('mood', function(m) st.mood = m end)
  core.listen('phase', function(p) st.phase = p end)
  core.listen('frame', function(dt)
    if failed then return end
    if w or core.app_screen then                 -- a widget, or the program's own screen
      if showing then showing = false gfx.face(false) end
      if not told then told = true send('face_ok', 0) end   -- (Jarvis need not wait: tried later)
      return
    end
    acc = acc + (dt or 16)
    if showing and acc < 33 then return end      -- about 30 frames a second
    st.t, st.level, st.dt = now(), voice_level(), acc
    acc = 0
    local ok, err, trying = true, nil, tried < tries
    if trying then                               -- (a frame of the trial draws only that: a frame's budget)
      local m, p = MOODS[tried % #MOODS + 1], style.kit and 'speaking' or PHASES[tried // #MOODS + 1]
      tried = tried + 1
      ok, err = pcall(style.draw, {mood = m, phase = p, level = p == 'speaking' and 60 or 0, t = st.t, dt = 33, trial = true}, 33)
      if not ok then err = 'in mood ' .. m .. ', phase ' .. p .. ': ' .. tostring(err) end
    else
      ok, err = pcall(style.draw, st, st.dt)
    end
    if not ok then
      failed = true
      send('face_error', tostring(err))
      gfx.face(false)
      core.release()
      return
    end
    if tried == tries and not told then told = true send('face_ok', tries) end
    if trying then return end
    gfx.face(true)
    showing = true
    core.present()
  end)
elseif not okf and not tostring(style):find('no library', 1, true) then
  send('face_error', tostring(style))
end

return {open = open, close = close, showing = function() return w end}
