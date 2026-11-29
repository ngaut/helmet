-- The web simulator's left badge runs this (helmet "sim"). A copy of examples/thinking-pulse.lua.
-- Side lighting while Jarvis thinks: the arcs breathe on both ears (1.6 s a breath), then the
-- lighting goes back to the visor (dark while it is open, full while it is closed).
--
-- To use it on the helmet, copy it to badge_scripts/main/left-badge.lua (Jarvis sends it when
-- the badge connects), or POST it to /api/script.

local PERIOD = 1600         -- ms per breath
local LOW, HIGH = 40, 255   -- glow range

local phase, since = "idle", 0
local timer

local function breathe()
  local x = ((now() - since) % PERIOD) / PERIOD
  light("arcs", math.floor(LOW + (HIGH - LOW) * (0.5 - 0.5 * math.cos(2 * math.pi * x))))
end

on("phase", function(p)
  phase, since = p, now()
  if p == "thinking" then
    breathe()
    if not timer then timer = every(40, breathe) end
  else
    if timer then cancel(timer); timer = nil end
    light(nil)              -- the visor's lighting again
  end
  send("phase", p)          -- shows in Jarvis's log and /api/scripts
end)

on("start", function() print("thinking-pulse ready") end)
