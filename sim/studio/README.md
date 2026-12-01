# Helmet studio: the films

The films are shot in the web simulator (`sim/web`): the helmet, its firmware and a scripted
Jarvis (`sim/web/virtual.js`) on a virtual clock. How to make them: `web/README.md`.

| File | What |
| --- | --- |
| `web/` | The films: `film.py` (the product film), `concept.py` (the concept film), their lines and overlays |
| `gen_tts.py` | The voices for a film's lines, with the helmet's own speech model (CPU is fine: about 6x real time) |
| `sound.py` | The films' sound made here: interface tones, the visor servo, the music bed |
| `fonts/` | Sora and Orbitron (SIL Open Font License) |
| `record.py`, `scene.py`, `scene.jpg`, `Caveat.ttf` | Live recorder: a virtual helmet talking to a second assistant server (port 8775, named Vega) through ASR, LLM and TTS, for the films' lines and response times; `tools/18-studio-record.command` runs it on the Mac. Caveat (SIL Open Font License) draws the camera scene |
