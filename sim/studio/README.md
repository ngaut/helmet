# Helmet studio: simulator and product film

Everything to make the Vega film (`vega_film.mp4`, 73 s, 1920x1080, 30 fps) and to run the
helmet in simulation.

## What is real and what is simulated

| Part | In the film |
| --- | --- |
| Vega's replies | The assistant's own answers (Inkling-2-Mini on Splash, this repo's prompt), taken from `logs/turns.jsonl` and the vision check of 26 Nov 2026; the name "Jarvis" replaced by "Vega" |
| Response times | Measured on the Mac (M4 Max) with the simulated helmet: visor commands 0.10 s, battery 0.52 s, time (Mandarin) 0.38 s, introduction 1.22 s, "halfway" 0.88 s, camera question 0.6 s |
| Voices | Generated with the helmet's own speech model, Qwen3-TTS-12Hz-0.6B-CustomVoice: Vega = Ryan, the wearer = Aiden (English) and Vivian (Mandarin); checked with Whisper |
| Ear badge screens | Rendered frame by frame by the firmware's own UI code (ear-voice and ear-motion `ui_helloapp.c`, `ui_face.c`, `common/helmet_light` with the real art) |
| Visor, receiver light, side lighting | Simulated with the hardware's rules: 0.45 s servo travel, light on only while closed and still, the left badge's lighting leader rule |
| Helmet drawing | Original artwork (SVG in `stage/stage.html`), not a real product photo |
| Camera picture | `jarvis.camera.test_picture()`, the picture the vision check uses |

The film says this on screen (top right, and on the end card).

## Files

| File | What |
| --- | --- |
| `lines.json`, `gen_tts.py` | The script and the voice generation (CPU is fine: about 6x real time) |
| `badges/` | `left_film.c`, `right_film.c` and stubs: the badge UIs on a PC; `build.sh` makes `/tmp/left_film`, `/tmp/right_film` |
| `stage/stage.html` | The stage: helmet, conversation, badge screens, camera inset, title cards; `render(frame)` draws one frame |
| `film.py` | Timeline, badge frames, filming with headless Chrome, sound (voices, servo, cues and a synthesized music bed), final mix at -16 LUFS |
| `record.py`, `scene.py` | Live recorder: a virtual helmet talking to a second assistant server (port 8775, named Vega) through ASR, LLM and TTS; `tools/18-studio-record.command` runs it on the Mac |

## Make the film

```sh
sim/studio/badges/build.sh
mkdir work && cp sim/studio/lines.json work/ && (cd work && python ../sim/studio/gen_tts.py)   # audio/<id>.wav
python sim/studio/film.py work            # work/render/vega_film.mp4
FRAMES=420,1230 python sim/studio/film.py work   # stills only, to check a moment
```

Needs ffmpeg, Google Chrome + Playwright, numpy, soundfile, Pillow, and `qwen-tts` for the voices.
Fonts: Sora and Orbitron (stage/fonts), Caveat (scene.py), all SIL Open Font License.
