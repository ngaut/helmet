# Badge apps

An app is a folder here: a program for the ear badge that is bigger than one script, with Lua
modules, pictures and data. Jarvis puts it on the badge and keeps it up to date
(`server/jarvis/apps.py`; the protocol is in `protocol/PROTOCOL.md`, "Apps").

```
badge_apps/<name>/          name: a-z, 0-9 and _ (24 at most)
    main.lua                the program
    enemies.lua, lib/*.lua  modules: use "enemies", use "lib/path"
    img/ship.png ...        pictures (.png .jpg .gif .bmp .webp): gfx.image("img/ship.png", x, y)
    level.txt ...           data: readfile("level.txt")
    app.json                optional: {"memory_kb": 1024, "version": "2", "max_side": 240,
                            "permissions": ["internet", "speak"]}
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
- Memory: Lua gets `memory_kb` (default 256 KB, at most 2048); pictures have their own 2 MB.
- Limits: 256 files, 12 MB a file, 14 MB an app, 32 apps on a badge. The badge keeps apps in its 16 MB appdata partition.
- The folders here are local data and not in git (like `badge_scripts/<helmet>/`), except `demo`.

`demo/` is a small game: drag the ship (or tilt your head) to dodge the rocks.
