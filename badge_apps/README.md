# Badge apps

An app is a folder here: a program for the ear badge that is bigger than one script, with Lua
modules, pictures, sounds, videos and data. Jarvis puts it on the badge and keeps it up to date
(`server/jarvis/apps.py`; the protocol is in `protocol/PROTOCOL.md`, "Apps").

```
badge_apps/<name>/          name: a-z, 0-9 and _ (24 at most)
    main.lua                the program
    enemies.lua, lib/*.lua  modules: use "enemies", use "lib/path"
    img/ship.png ...        pictures (.png .jpg .gif .bmp .webp): gfx.image("img/ship.png", x, y)
    snd/boom.mp3 ...        sounds (.wav .mp3 .m4a .aac .ogg .opus .flac .aiff .caf): sound.play("snd/boom.mp3")
    vid/intro.mp4 ...       videos (.mp4 .mov .m4v .webm .mkv .avi): video.play("vid/intro.mp4")
    level.txt ...           data: readfile("level.txt")
    app.json                optional: {"memory_kb": 1024, "version": "2", "max_side": 240,
                            "video_fps": 15, "permissions": ["internet", "speak"]}
```

- Run it: ask Jarvis ("run the demo on the badge": the `badge_app` tool), or
  `POST /api/app {"helmet": "main", "node": "left-badge", "name": "demo", "action": "run"}`.
  The badge's program then is `app "demo"`. To stop it, ask Jarvis to put the badge back to normal.
- The first install sends everything (a few seconds for a few hundred KB); an update sends only
  the files that changed. Changing a file here is enough: the next time the badge connects, or the
  next run, it gets the new version and the program starts again.
- Pictures are converted on the Mac and keep their names (a phone photo is turned upright first): an opaque one becomes a JPEG, one with
  transparent parts the badge's sprite format (RGB565 with alpha). One larger than `max_side`
  (default 240, the screen) on both sides is scaled down to fit; a strip or sprite sheet with one
  short side keeps its size (up to 1024 a side). gfx.image draws a part of one with
  `gfx.image(path, x, y, sx, sy, sw, sh)`; transparent parts let what is below show. Pictures stay
  decoded once drawn (2 MB of them); `gfx.load(path)` at the start avoids a pause later.
- Permissions (`server/jarvis/grants.py`): an app may do through Jarvis only what `permissions`
  declares and the wearer agreed to: `camera` (look, camera pictures), `move` (visor, turret),
  `internet` (fetch, web pictures), `speak` (say), `converse` (tell), `commands` (new voice
  commands). The first run, or an update that declares more, has Jarvis ask the wearer, and only
  their next words grant it, if they are a plain yes ("yes", "可以", "好的"...; decided by Jarvis's
  code, not its model). A call without the permission fails (its callback gets nil and an error).
  Removing the app drops its grants. The screen, lights, sound,
  touch, head motion, timers, ask() and remember() need none; an app's remember() is its own.
  The admin API's run grants what the app declares.
- Sounds are converted on the Mac and keep their names: IMA ADPCM, 16 kHz mono (8 KB a second;
  4 minutes at most a sound). A 16-bit WAV converts with nothing installed; MP3, M4A and the others
  need macOS's afconvert (always there) or ffmpeg. `sound.play(path, {volume = 0..100, loop =
  true})` returns an id; up to 4 play at once, mixed with melody(); `sound.stop([id])`,
  `sound.playing([id])`, `on("sound_done", function(id) ... end)`. They pause while the wearer
  talks or Jarvis speaks, and stop when the program goes. The speaker's queue is kept about a
  quarter of a second ahead while sounds play, so an effect starts within about that.
- Videos are converted on the Mac with ffmpeg (`brew install ffmpeg`, or the copy in the
  imageio-ffmpeg package: `pip install imageio-ffmpeg` in Jarvis's .venv) and keep their
  names: JPEG frames that fit in 240 x 240 (or `max_side`), at most `video_fps` a second (default
  15, up to 30), with the sound as IMA ADPCM, about 100 KB a second in all (12 MB, a file's limit,
  is about 2 minutes). The badge reads a video from flash a frame at a time:
  ```lua
  local v, w, h = video.play("vid/intro.mp4")          -- {loop = true, volume = 0..100, sound = false}
  on("frame", function() gfx.video(v, (240 - w) // 2, (240 - h) // 2) gfx.present() end)
  on("video_done", function(id) ... end)               -- not when it loops
  ```
  `gfx.video` draws the frame due now (decoding it only when it changed), so the program can draw
  over it; the last frame stays once it ended. One video at a time (the next replaces it); its
  sound is one of the 4 sounds and the video's clock: it pauses with the sound while the wearer
  talks or Jarvis speaks (a silent one runs on). `video.stop([id])`, `video.playing([id])`.
- Memory: Lua gets `memory_kb` (default 256 KB, at most 2048); pictures have their own 2 MB; a video takes
  its frame (up to 113 KB) and its largest JPEG.
- Limits: 256 files, 12 MB a file, 14 MB an app, 32 apps on a badge. The badge keeps apps in its 16 MB appdata partition.
- The folders here are local data and not in git (like `badge_scripts/<helmet>/`), except `demo`.

`demo/` is a small game with music and a crash sound: drag the ship (or tilt your head) to dodge the rocks.
