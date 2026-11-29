-- home: the badge's own screen under every program; shows what Jarvis puts on it (badge_show)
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

local KINDS = {card = true, countdown = true, counter = true, list = true, progress = true}

local function open(d)
  if d.kind == 'clear' then return close('jarvis') end
  if not KINDS[d.kind] then return end
  stop()
  w = d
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
core.listen('touch', function(kind)          -- a tap on the widget closes it
  if w and not core.app_screen then close('tap') end
end)
core.on_release(render)

return {open = open, close = close, showing = function() return w end}
