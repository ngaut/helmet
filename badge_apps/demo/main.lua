-- Rocks: an app with pictures and sound. Drag the ship left and right (or tilt your head); dodge the rocks.
local stars = use "stars"
local settings = readfile("settings.txt") or ""
local speed = tonumber(settings:match("speed=(%d+)")) or 90

gfx.load("img/space.jpg")
gfx.load("img/ship.png")
gfx.load("img/rocks.png")
sound.play("snd/music.mp3", {loop = true, volume = 40})

local ship_x, score, best = 104, 0, 0
local rocks = {}

local function new_rock()
  return {x = math.random(0, 216), y = -24 - math.random(0, 120), v = speed + math.random(0, 60), f = math.random(0, 3)}
end
for i = 1, 4 do rocks[i] = new_rock() end

on("frame", function(dt)
  local s = dt / 1000
  local down, x = touch()
  if down then
    ship_x = math.max(0, math.min(208, x - 16))
  else
    local _, roll = imu()
    if roll then ship_x = math.max(0, math.min(208, ship_x + roll * 4 * s)) end
  end
  gfx.image("img/space.jpg", 0, 0)
  stars.draw(s)
  for _, r in ipairs(rocks) do
    r.y = r.y + r.v * s
    r.f = (r.f + s * 8) % 4
    gfx.image("img/rocks.png", math.floor(r.x), math.floor(r.y), math.floor(r.f) * 24, 0, 24, 24)
    if r.y > 240 then
      score = score + 1
      for k, v in pairs(new_rock()) do r[k] = v end
    elseif r.y > 176 and r.y < 216 and math.abs(r.x + 12 - (ship_x + 16)) < 22 then
      best = math.max(best, score)
      score = 0
      sound.play("snd/hit.wav")
      for k, v in pairs(new_rock()) do r[k] = v end
    end
  end
  gfx.image("img/ship.png", math.floor(ship_x), 192)
  gfx.text(120, 36, tostring(score), "white", 32, "center")
  if best > 0 then gfx.text(120, 72, "best " .. best, "gray", 16, "center") end
  gfx.present()
end)
