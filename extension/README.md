# Helmet Motion (Chrome / Edge extension)

Makes web motion games that expect a phone's tilt sensors playable with the helmet: head pose from the right-ear badge (Web Bluetooth) becomes `deviceorientation` and `devicemotion` events, 60 times a second.

## Install (once)

Double-click `install-extension.command` in the repo: it opens `chrome://extensions` and shows this folder in Finder. Then:

1. Turn on **Developer mode** (top right of the extensions page).
2. Drag the `extension` folder onto the page (or **Load unpacked** → choose it).
3. Optional: pin it (puzzle-piece menu → pin) so its ON/OFF button is visible.

Chrome only lets a person do these steps; no script or automation can install an unpacked extension.

## Use

1. Open a motion game, e.g. **Cyber Orb**: https://orb.enclavegames.com/ (tilt maze, reads `deviceorientation`). This site is enabled out of the box.
2. On any other site, click the extension button: the page reloads and the badge shows **ON** for that site only. Click again to turn it off. Games embedded in an iframe from another origin (itch.io and most portals) are covered automatically once the page that embeds them is enabled; that other origin gets motion events only inside an enabled page, not when it is opened by itself or embedded elsewhere.
3. A small "Helmet Motion" panel appears bottom-right:
   - **Connect helmet**: pick the right-ear badge in Chrome's Bluetooth picker. Until then, the **test pad** stands in for your head: drag to tilt, shift-drag to turn, release to level.
   - **Recenter**: makes the current head pose "level" (also a long press on the badge).
   - **Phone held**: how the game expects the phone to be held: `flat` (screen up, ball/maze games), `upright` (held up in front of you), `landscape` (sideways; also reports a 90° screen angle).
   - **Gain**: head degrees → phone degrees (×1.5 default: 20° of head tilt acts like 30° of phone tilt).
   - **invert L/R / U/D**: if a game moves the wrong way.
   - **Nod presses** / **Shake presses**: map a head nod or shake to a key (Space, Enter, ↑, Esc) for games that need a button.
4. Settings are remembered per site.

## Limits

- Chrome and Edge only (Safari and Firefox have no Web Bluetooth).
- Games that only enable tilt on phones (user-agent or touch checks) may ignore the events.
- Events are synthetic (`isTrusted` is false); the rare game that checks this will ignore them.
- The Generic Sensor API (`Gyroscope`, `Accelerometer`…) is not emulated yet; only the classic events.

## Test

`python tests/test_extension.py` loads this extension into Chrome and runs a local copy of Cyber Orb (same code as orb.enclavegames.com), both as a page of its own and embedded in a cross-origin iframe. It checks that tilting the head moves the orb the right way, the BLE packet path, recenter, presets, that the pose, settings and nod key presses reach a game inside the iframe, and that the iframe's origin stays untouched outside an enabled page.
