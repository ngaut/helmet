-- Tap with the beat: notes fall in three lanes; tap a lane as its note crosses the line.
-- (The film's "make me a rhythm game": a program for the ear badge, run by its firmware.)
local BEAT, FALL, LINE = 600, 1400, 186
local LANES, COL = {64, 120, 176}, {0x34d2f5, 0xff9f0a, 0xff2d92}
local SEQ = {1, 2, 3, 2, 1, 3, 2, 2, 1, 3, 3, 1, 2, 3, 1, 2}
local t0 = now()
local notes, nextBeat, score, combo, word, wordAt, was = {}, 1, 0, 0, '', -9999, false
send('rhythm', {beat = BEAT, fall = FALL, seq = SEQ})          -- (the film taps along)

gfx.clear('black')
gfx.present()
on('frame', function()
  local t = now() - t0
  while nextBeat * BEAT - FALL < t do
    notes[#notes + 1] = {lane = SEQ[(nextBeat - 1) % #SEQ + 1], at = nextBeat * BEAT}
    nextBeat = nextBeat + 1
  end
  local down, x = touch()
  if down and not was then
    local lane = x < 92 and 1 or x < 148 and 2 or 3
    local hit
    for _, n in ipairs(notes) do
      if n.lane == lane and not n.hit and math.abs(n.at - t) < 220 then hit = n break end
    end
    if hit then
      local good = math.abs(hit.at - t) < 90
      hit.hit = t
      combo = combo + 1
      score = score + (good and 100 or 50) * math.min(combo, 8)
      word = good and 'PERFECT' or 'GOOD'
    else
      combo, word = 0, 'MISS'
    end
    wordAt = t
  end
  was = down

  gfx.clear(0x05070a)
  local p = (t % BEAT) / BEAT
  for i = 1, 3 do gfx.rect(LANES[i] - 1, 30, 2, LINE - 30, 0x14202a) end
  gfx.rect(24, LINE, 192, p < 0.12 and 4 or 2, p < 0.12 and 0xffffff or 0x34d2f5)
  local keep = {}
  for _, n in ipairs(notes) do
    local y = LINE - (n.at - t) / FALL * (LINE - 30)
    if n.hit then
      local a = t - n.hit
      if a < 260 then
        local r = 16 + a // 12
        gfx.rect(LANES[n.lane] - r, LINE - 2, r * 2, 6, COL[n.lane])
        keep[#keep + 1] = n
      end
    elseif t - n.at < 300 then
      gfx.rect(LANES[n.lane] - 16, math.floor(y) - 6, 32, 12, COL[n.lane])
      keep[#keep + 1] = n
    end
  end
  notes = keep
  gfx.text(120, 34, tostring(score), 'white', 32, 'center')
  if combo > 1 then gfx.text(120, 70, combo .. ' combo', 0x8a99a8, 16, 'center') end
  if t - wordAt < 450 then
    gfx.text(120, 206, word, word == 'MISS' and 0xff3b30 or word == 'PERFECT' and 0x34d2f5 or 'white', 16, 'center')
  end
  gfx.present()
end)
