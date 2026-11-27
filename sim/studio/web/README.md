# The helmet film, shot in the web simulator

`helmet_film.mp4`: about 88 s, 1920x1080, 30 fps, English. It is filmed in the web simulator
(`server/jarvis/sim_web`) running as it does for the wearer. Nothing is recorded from a microphone
or a screen: every frame is rendered, and the voices are generated.

## What is real and what is simulated

| Part | In the film |
| --- | --- |
| Badge screens, hold-to-talk, the link to the assistant (voice.c, jv_client.c), visor link and receiver, side lighting | The firmware compiled to WebAssembly, as in the simulator |
| Turret moves, tracking with head-motion feed-forward, camera view | `firmware/common/turret_ctl` in WebAssembly; the camera renders the simulated room |
| The assistant's answers | Its real answers to these questions, from the models on the Mac (`logs/turns.jsonl`, 2026-11-27), with "Jarvis" renamed "Vega" |
| Response times | Measured there: the time to first audio of each answer, plus speech recognition (140 ms, the median of spoken turns on the Mac). The chip next to each answer shows the sum |
| Voices | Qwen3-TTS-12Hz-0.6B-CustomVoice, the helmet's own speech model: Vega = Ryan, the wearer = Aiden; checked with Whisper |
| Helmet | The CAD model (`sim/web/build_model.py`) |

The film says this on screen (bottom right, and on the end card).

## How it is shot

- `sim/web/virtual.js` (the simulator's virtual mode, also used by the deterministic tests) and
  `overlay.js` run before the page's own scripts:
  - It puts the page on a virtual clock (timers, animation frames, `performance.now`). The film
    advances it one frame at a time, so the result does not depend on the machine's speed.
  - It stands in for the assistant's server. It speaks the real protocol (handshake, status,
    transcript, reply, cmd/ack, pcm16 audio) with the recorded answers and timings. The badge
    firmware and the mainboard stand-in carry out the commands themselves: the visor moves when the
    receiver answers, and the turret turns at its servo speed.
  - It draws the film's layout, captions and cards.
- `sim/web/virtual_audio.js` stands in for the page's audio while filming. It logs when each sentence would play,
  for the soundtrack, and the badge's face follows the same levels.
- `film.py` does the rest:
  - plans the timeline from the voice lengths;
  - presses the badge's pad (Space) for each question;
  - moves the 3D camera;
  - pipes JPEG frames from headless Chrome to ffmpeg, one file per scene;
  - mixes the voices, the visor servo, cues and music at -16 LUFS.

## Make it

```sh
mkdir work && cp sim/studio/web/lines.json work/ && (cd work && python ../sim/studio/gen_tts.py)   # audio/<id>.wav (trim silence)
cp helmet_model.bin work/
python3 sim/studio/web/film.py work                    # work/render/helmet_film.mp4 (~30 min on 2 CPUs)
STILLS=12,34,60 python3 sim/studio/web/film.py work    # stills only, in about a minute
```

Needs Google Chrome + Playwright, ffmpeg, numpy, soundfile.
