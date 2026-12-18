-- Falling star streaks over the background (a module of the app: use "stars").
local M = {}
local streaks = {}
for i = 1, 12 do streaks[i] = {x = math.random(0, 239), y = math.random(0, 239), v = math.random(40, 120)} end

function M.draw(s)
  for _, p in ipairs(streaks) do
    p.y = p.y + p.v * s
    if p.y > 240 then p.y, p.x = -4, math.random(0, 239) end
    gfx.rect(p.x, math.floor(p.y), 1, 4, 0x8899cc)
  end
end

return M
