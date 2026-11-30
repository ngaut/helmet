"""Load config.toml; anything missing falls back to these defaults."""
import copy
import os
import tomllib
from pathlib import Path

DEFAULTS = {
    "standing": {
        "quiet": "",                # "23:00-07:00": timed standing instructions wait (or are skipped) then
    },
    "scripts": {
        "fetch": True,              # badge scripts may GET public web pages and APIs (never the Mac or the LAN)
        "home": True,               # programs run on the home library (badge_scripts/lib/home.lua): badge_show
    },
    "server": {
        "host": "0.0.0.0",          # the helmet connects over the LAN
        "port": 8765,
        "discovery_port": 8766,     # UDP: badges find Jarvis on the LAN (0 = off)
        "device_key": "change-me",  # the shared key (simulator, mainboard); badges get their own
        "devices_file": "devices.json",   # paired badges and their keys (private; relative to the repo)
        "log_dir": "logs",
        "standing_file": "standing.json",  # standing instructions (standing.py; local data, relative to the repo)
        "grants_file": "grants.json",      # what badge programs and apps may do (grants.py; local data)
        "scripts_dir": "badge_scripts",   # Lua for the badges: <dir>/<helmet>/<node>.lua (scripts.py; relative to the repo)
        "face_dir": "face_styles",  # face styles Jarvis wrote for the badge, and the one in use (faces.py; local data)
        "apps_dir": "badge_apps",   # apps for the badges: <dir>/<name>/main.lua, pictures... (apps.py; relative to the repo)
        "admin_from_lan": False,    # admin page / API: localhost only by default
    },
    "llm": {
        # "local": Inkling on Splash on this Mac (15-splash-fast.command). "cloud": any OpenAI-compatible
        # service (url, model; the key in the environment variable JARVIS_LLM_API_KEY, or api_key):
        # Splash's own request fields (thought, priority, prewarm, extra) are then not sent.
        "provider": "local",
        "cloud_max_tokens": 4096,   # max_tokens with provider = "cloud" (services cap it; replies are short)
        "cloud_extra": {},          # merged into requests with provider = "cloud" (in place of extra)
        "url": "http://127.0.0.1:8000/v1",
        "model": "nokeepai/Inkling-2-Mini-Prime-GGUF:Q4_K_M",
        "api_key": "",
        "temperature": 0.6,
        "max_tokens": 16384,        # includes reasoning tokens
        "timeout": 120,
        # What Jarvis remembers of the conversation: about this many tokens (Splash serves Inkling with
        # a 1,010,000-token context). Past it the history drops to the newest half at once (the
        # prompt cache is lost once; the prewarm between turns usually refills it unnoticed).
        "history_tokens": 32000,
        "history_messages": 0,      # also at most this many messages; 0 = no count limit
        "extra": {},                # merged verbatim into the request body (e.g. reasoning switches)
        # A finished thought handed to Inkling 2 so it answers without reasoning first (needs Splash
        # started with server/jarvis/templates/inkling2_jarvis.jinja; config.example.toml). "" = off.
        "thought": "",
        "thought_zh": "",           # used when the wearer speaks Chinese; "" = use thought
        "prewarm": True,            # prefill the next prompt between turns (turn.prewarm)
        "late_system": "",          # "user": the status note goes as a user message, for chat templates
                                    # that allow a system message only at the start (Qwen3.5)
        "priority": "",             # Splash: "foreground" puts Jarvis's turns ahead of other apps'
                                    # requests, and its prewarm then runs as "background"; "" = not sent
    },
    "asr": {
        "backend": "mlx",           # mlx | mock
        "url": "http://127.0.0.1:8001/v1",
        "model": "mlx-community/Qwen3-ASR-0.6B-8bit",
        "language": "",             # empty = auto-detect
        "mock_text": "close the visor",
        "timeout": 30,
    },
    "tts": {
        "backend": "mlx",           # mlx | say | tone
        "url": "http://127.0.0.1:8001/v1",
        "model": "mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-bf16",
        "voice": "Ryan",
        "instruct": "",
        "lang_code": "auto",         # follows the reply language
        "streaming_interval": 0.32,
        "sample_rate": 0,           # 0 = probe at startup
        "say_voice": "Tingting",    # macOS voice used by backend = say (and as fallback)
        "timeout": 60,
    },
    "vision": {
        "enabled": True,
        "source": "0",              # camera index (0 = the Mac's built-in camera) or "file:/path/to/image.jpg"
        "width": 1280,
        "height": 720,
        "settle_s": 1.2,            # longest wait for auto-exposure to settle (usually much less)
        "keep_open": False,         # True = faster looks, but the camera light stays on
        "max_side": 1280,           # 1280x720: the camera's own size, and exactly 32x18 of Inkling's 40-px tokens (no padding)
        "jpeg_quality": 85,
        "save_last": False,         # True = keep the last picture in logs/last_look.jpg (debugging)
        # The vision model. Empty = the [llm] server and model: Inkling-2-Mini reads images itself.
        # A separate model (e.g. mlx-vlm via scripts/start_vision.sh) can be set here instead.
        "url": "",
        "model": "",
        "max_tokens": 0,            # 0 = same as [llm]
        "extra": None,              # None = same as [llm]
    },
    "jarvis": {
        "name": "Jarvis",
        "system_prompt": "",        # empty = built-in prompt
        "error_phrase": "Sorry, something went wrong on my end.",   # spoken to the wearer when a turn fails
    },
}


def _merge(base, over):
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def vision_llm(cfg):
    """The [llm] settings with the [vision] overrides applied."""
    v, out = cfg["vision"], dict(cfg["llm"])
    for k in ("url", "model", "max_tokens"):
        if v.get(k):
            out[k] = v[k]
    if v.get("extra") is not None:
        out["extra"] = v["extra"]
    return out


def apply_provider(cfg, env=None):
    """[llm] provider: "local" (Splash) or "cloud" (any OpenAI-compatible service). The key comes
    from the environment (JARVIS_LLM_API_KEY) when config.toml has none, so it need not be in a file."""
    env = os.environ if env is None else env
    llm = cfg["llm"]
    if not llm.get("api_key"):
        llm["api_key"] = env.get("JARVIS_LLM_API_KEY", "")
    if llm.get("provider", "local") == "cloud":
        llm.update(thought="", thought_zh="", prewarm=False, priority="",
                   extra=dict(llm.get("cloud_extra") or {}),
                   max_tokens=min(int(llm["max_tokens"]), int(llm.get("cloud_max_tokens") or 4096)))
    elif llm.get("provider", "local") != "local":
        raise ValueError(f"[llm] provider must be local or cloud, not {llm.get('provider')!r}")
    return cfg


def load(path):
    cfg = copy.deepcopy(DEFAULTS)
    p = Path(path)
    if p.exists():
        with open(p, "rb") as f:
            _merge(cfg, tomllib.load(f))
    return apply_provider(cfg)
