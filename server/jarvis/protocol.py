"""Messages between the helmet and the Jarvis server (WebSocket).

Text frames: JSON with at least {"v": 1, "type": ...}.
Binary frames: first byte is the frame kind, the rest is audio.

Audio (M0): pcm16 -- 16 kHz, mono, 16-bit little-endian. Opus comes later.
"""

VERSION = 1

AUDIO_RATE = 16000
FRAME_MS = 20
FRAME_BYTES = AUDIO_RATE * FRAME_MS // 1000 * 2      # 640

# Binary frame kinds
AUDIO_UP = 0x01        # helmet -> server: microphone
AUDIO_DOWN = 0x02      # server -> helmet: Jarvis's voice

# Helmet -> server
HELLO = "hello"        # {node, fw, caps:[...], device, cnonce, codec}  (auth.py: the key is never sent)
AUTH = "auth"          # {mac}  answer to challenge
STATE = "state"        # {battery, visor, ...} any fields, merged into the session state
TURN = "turn"          # {action: "start" | "end" | "cancel"}
TEXT = "text"          # {text}  typed input (simulator / debugging, skips speech recognition)
ACK = "ack"            # {id, ok, result | error}
GESTURE = "gesture"    # {name}
PAIR = "pair"          # {node, code}  first message of a badge without a key (instead of hello)
DISCOVER = "discover"  # UDP broadcast to server.discovery_port: {node}

# Server -> helmet
CHALLENGE = "challenge"    # {snonce, proof}  after hello: the server proves it knows the key
WELCOME = "welcome"        # {session, tools:[...]}  after a correct auth
STATUS = "status"          # {phase: idle | listening | thinking | speaking}
TRANSCRIPT = "transcript"  # {text}
REPLY = "reply"            # {text}  one sentence at a time
CMD = "cmd"                # {id, name, args}
AUDIO_END = "audio_end"    # all audio for this turn has been sent
AUDIO_FLUSH = "audio_flush"  # barge-in: drop audio that has not been played yet
FACE = "face"              # {mood}
METRICS = "metrics"        # per-stage latency of this turn (ms)
SCRIPT = "script"          # {name, code, sig}  a Lua script for the badge (scripts.py); code "" removes it
SCRIPT_MSG = "script_msg"  # {data}  for the running script's on("message")
SCRIPT_REPLY = "script_reply"  # {id, ok, result | error}  the answer to a script_call
SCRIPT_PICTURE = "script_picture"  # {w, h, data}  RGB565 (little endian, base64) for the script's screen
FILE = "file"              # {name, data | b64, sig}  a file kept on the badge (the scripts' libraries); empty removes it
SCRIPT_INVOKE = "script_invoke"  # {id, name, args}  run a command the script registered (it answers script_call "result")
APP = "app"                # {name, manifest, sig}  install an app (apps.py); manifest "" removes it
APP_DATA = "app_data"      # {name, sha, offset, b64}  a piece of one of its files (32 KB at most)

# helmet -> server, scripts
SCRIPT_STATUS = "script_status"  # {name, ok, error?, hash}  answer to SCRIPT
SCRIPT_EVENT = "script_event"    # {name, data}  the script's send(); name "script_error" = it failed
FILE_STATUS = "file_status"      # {name, ok, error?, hash}  answer to FILE ("" hash: removed)
SCRIPT_CALL = "script_call"      # {id, op, args}  a request from the script (scripts.CALLS): say, ask, tool, ...
APP_NEED = "app_need"            # {name, files: [{sha, size, have}]}  answer to APP: the files it lacks
APP_ACK = "app_ack"              # {name, sha, have}  answer to APP_DATA: the bytes of that file it has
APP_STATUS = "app_status"        # {name, ok, error?, hash}  the install's end ("" hash: removed)
ERROR = "error"            # {message}
PAIRING = "pairing"        # {state: "waiting"}  the request is on the admin page
PAIRED = "paired"          # {device, key}  approved; the badge stores both and reconnects with hello
HERE = "here"              # UDP answer to discover: {port, name}

PHASES = ("idle", "listening", "thinking", "speaking")
