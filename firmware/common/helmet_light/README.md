# helmet_light: the side lighting on the ear badges

An ESP-IDF component used by both ear badges (`../../ear-voice`, `../../ear-motion`): the Sugarat
Reactor's side art on the badge screens. The left badge leads.

- `helmet_light.c` (portable, host-tested): who sends the lighting and what it shows.
  The left badge leads from the visor state, with the reactor's brightness rule, and follows no
  one; the other badge follows one sender; a badge without its own Wi-Fi channel (the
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
reactor's side display code accepts, the leader ignoring other senders, channel search,
staying on a channel for 3 s after the sender stops, ignoring its own frames and other groups).

Limits: one helmet per lighting group (a right badge in range of two helmets with the same group
follows whichever it binds to first: build the second helmet with another `HELMET_LIGHT_GROUP`). The frames
are not authenticated: a nearby sender can change what the ears show (only the display).
