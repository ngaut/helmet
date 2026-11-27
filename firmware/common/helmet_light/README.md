# helmet_light: the reactor side lighting on the ear badges

An ESP-IDF component used by both ear badges (`../../ear-voice`, `../../ear-motion`). It makes
the Sugarat Reactor's side displays work without the reactor controller, and together with it.

- `helmet_light.c` (portable, host-tested): who sends the lighting and what it shows.
  The left badge leads from the visor state while no reactor is heard, with the reactor's
  brightness rule; every badge follows one sender; a badge without its own Wi-Fi channel (the
  right one) searches the channels. Details in `include/helmet_light.h`.
- `helmet_light_draw.c`: draws it on a badge screen (LVGL), hidden while the glow is 0.
- From the Sugarat Reactor (sugarat-hardware-kit, branch `codex/reactor-standalone`, commit
  `fc1ac17`, Apache-2.0, © Deotaland): `lighting_sync.c` (the 16-byte frame and its binding
  rule), `reactor_transition.c` (brightness steps), `light_pixels.c` and `lighting_art.c`
  (rendering; `lighting_art.c` changed to be shown and hidden), and `assets/` (the three styles'
  art and phase maps, copied unchanged; the code licence does not cover separate media rights).

The frames are the reactor's own, so the original side display app also follows the left badge
when the helmet's channel is 6 (the app listens on channel 6 only).

Test on a PC: `tests/run.sh` (20 checks: leading, heartbeat and animation rates, frames the
reactor's side display code accepts, yielding to a reactor and taking over again, channel search,
staying on a channel for 3 s after the sender stops, ignoring its own frames and other groups).

Limits: one helmet per lighting group (two left badges in range of each other with the same group
would keep yielding to each other: build the second with another `HELMET_LIGHT_GROUP`). The frames
are not authenticated: a nearby sender can change what the ears show (only the display).
