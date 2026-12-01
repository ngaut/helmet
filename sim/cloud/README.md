# The web simulator on Vercel

The same simulator page the Mac's Jarvis serves (`server/jarvis/sim_web`): both ear badges and the
crown turret running their firmware in WebAssembly, the helmet in 3D. On Vercel there is no Mac,
so the page brings its own Jarvis, and the model is a cloud service behind Vercel functions.

| Piece | Where |
| --- | --- |
| Badges, turret, visor receiver, side lighting (firmware) | the browser, unchanged (WebAssembly) |
| Jarvis: the protocol (handshake, turns, commands and acks, voice down to the badge) | the browser: `cloud.js` on `sim/web/jarvis_link.js`, in place of the WebSocket to the Mac |
| Its system prompt, vision prompt and tools | `jarvis.json`, exported from `server/jarvis` (`python3 sim/cloud/export.py`) |
| The model (chat with tool calls; images for the camera) | `api/llm.mjs` -> any OpenAI-compatible service |
| Its voice | `api/tts.mjs` -> the service's `/audio/speech` if `TTS_MODEL` is set; else the browser's own voice |
| Hearing the wearer | `api/asr.mjs` -> the service's `/audio/transcriptions` if `ASR_MODEL` is set (the badge's microphone); else the browser's speech recognition (Chrome, Edge, Safari); typing always works |
| The access code | `api/config.mjs`; every function checks it |

What the web version cannot do (they need the Mac's Jarvis, its files and signing key): badge
programs, face styles, apps, widgets and questions on the badge, standing instructions. The model
is offered only the tools it can carry out here: the visor, the face's mood, the turret, the camera
(`look`), the status and the time.

## Deploy

1. On vercel.com: Add New > Project > import this GitHub repository. Leave the settings as they
   are: `vercel.json` sets the build (`sim/cloud/build.py` into `dist/`) and the functions (`api/`).
2. In the project's Settings > Environment Variables, add (never commit them):

   | Variable | |
   | --- | --- |
   | `ACCESS_CODE` | what visitors type to use the assistant. Required: without it nobody gets in |
   | `LLM_URL` | the service's OpenAI-compatible base URL, ending in `/v1` |
   | `LLM_MODEL` | a model there that does tool calls (and reads images, for the camera) |
   | `LLM_API_KEY` | its key |
   | `TTS_MODEL`, `TTS_VOICE` | optional: the service's speech model and voice |
   | `ASR_MODEL` | optional: the service's transcription model |
   | `TTS_URL`, `TTS_API_KEY`, `ASR_URL`, `ASR_API_KEY` | optional: other services for speech (default: the `LLM_` ones) |
   | `LLM_MAX_TOKENS` | optional: the most a reply may use (default 1024) |

3. Deploy (or redeploy after changing a variable). Open the site, type the access code once
   (the browser keeps it), then type to Jarvis or hold the left badge to talk.

The keys stay in Vercel's environment and are used only by the functions; the page never sees
them. Anyone with the access code can spend the service's credit: share it like a password, and
set a spending limit at the service.

## Try it locally

```sh
python3 sim/cloud/build.py dist
ACCESS_CODE=... LLM_URL=... LLM_MODEL=... LLM_API_KEY=... node sim/cloud/devserver.mjs dist 3000
```

`tests/test_cloud.py` does this with fake model services, end to end in headless Chrome.
