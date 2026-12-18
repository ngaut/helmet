-- core: more than one handler per event (libraries listen too), and who holds the screen
local core = {}
local raw_on, raw_draw = on, draw
local libs, app, installed = {}, {}, {}

local function install(ev)
  if installed[ev] then return end
  installed[ev] = true
  libs[ev] = libs[ev] or {}
  raw_on(ev, function(...)
    local err
    for _, f in ipairs(libs[ev]) do                  -- a library's error does not stop the others
      local ok, e = pcall(f, ...)
      if not ok and not err then err = e end
    end
    local a = app[ev]
    if a then a(...) end
    if err then error(err, 0) end
  end)
end

-- for libraries: f(...) on every `ev`, before the program's own handler
function core.listen(ev, f)
  install(ev)
  table.insert(libs[ev], f)
end

-- the program's on(event, fn): one handler per event, as before
function on(ev, f)
  if type(ev) ~= 'string' or (f ~= nil and type(f) ~= 'function') then error('on(event, function)', 2) end
  install(ev)
  app[ev] = f
end

-- The program holds the screen from its draw(shapes) until draw(nil); then the libraries that
-- drew before (home) get it back.
core.app_screen = false
local released = {}
function draw(shapes)
  core.app_screen = shapes ~= nil
  raw_draw(shapes)
  if shapes == nil then
    for _, f in ipairs(released) do f() end
  end
end
function core.on_release(f) table.insert(released, f) end
core.draw = raw_draw                                 -- libraries draw through this

-- gfx (the frame buffer) holds the screen the same way: from gfx.present() to gfx.release()
local raw_present, raw_release = gfx.present, gfx.release
core.present, core.release = raw_present, raw_release     -- libraries (home's face style) present through these
function gfx.present()
  core.app_screen = true
  return raw_present()
end
function gfx.release()
  core.app_screen = false
  raw_release()
  for _, f in ipairs(released) do f() end
end

return core
