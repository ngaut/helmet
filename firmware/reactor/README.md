# Reactor controller: helmet patch (optional)

The helmet works without the reactor controller: the left ear badge drives the visor and leads
the side lighting. With the reactor, the original app (sugarat-hardware-kit, branch
`codex/reactor-standalone`, commit `fc1ac17`, reactor 0.2.0) stays on channel 6, which the
badges cannot reach when the home Wi-Fi uses another channel. `helmet-follow-channel.patch`
changes that:

- **Channel**: the reactor starts on channel 6 as before and listens on the other channels in
  turn (0.62 s each; every 0.7 s during the first sweep, then every 3 s; never while a swipe,
  command or cue is running). When it hears the left badge's lighting heartbeat on a channel, it
  moves there (after any command or cue in progress). The visor receiver follows by itself; the ear badges then follow the reactor's
  lighting. Without badges it stays on channel 6, as before.
- **Cue**: when the visor moves without a swipe (Jarvis through the left badge), the reactor
  plays its ignition or discharge sound and animation too.
- `servo_radio` gets a hook for packets that are not from the receiver (the lighting frames);
  the lighting broadcast uses the current channel instead of a fixed 6.

`build.sh` builds the patched app image (ESP-IDF 5.5.4) into `dist/sugarat_reactor.bin`, installed
into a launcher slot like the original `firmware/sugarat_reactor.bin` of that branch. The image is
not kept in git: it carries the receiver's address from the branch's configuration. Not tested on the hardware yet.
