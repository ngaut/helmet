"""scripts/badge.py's pure parts: the ear-voice image carries a placeholder for the visor
receiver's MAC, and flash writes this helmet's (local/hardware.json, private) in its place with the
image's checksum and SHA-256 recomputed; the receiver's controllers come from that file too.

    python3 tests/test_badge_tool.py
"""
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import badge                              # noqa: E402

results = []


def check(name, cond, info=""):
    results.append(bool(cond))
    print(("  ✓ " if cond else "  ✗ ") + name + (f"  [{info}]" if info and not cond else ""))


img = (ROOT / "firmware/ear-voice/dist/helmet_ear_voice.bin").read_bytes()
check("the published ear-voice image is valid and holds the placeholder once, no real receiver MAC",
      badge.image_ok(img) and img.count(badge.RECEIVER_PLACEHOLDER) == 1)
mac = b"12:34:56:78:9A:BC"                 # (made up)
out = badge.patch_image(img, badge.RECEIVER_PLACEHOLDER, mac)
check("patched: same size, the MAC in, checksum and SHA-256 right again",
      len(out) == len(img) and out.count(mac) == 1 and badge.image_ok(out) and not badge.image_ok(
          out[:100] + bytes([out[100] ^ 1]) + out[101:]))
try:
    badge.patch_image(img, b"no such text here", b"x" * 17)
    check("a placeholder that is not there is refused", False)
except ValueError:
    check("a placeholder that is not there is refused", True)

with tempfile.TemporaryDirectory() as d:
    path = str(Path(d) / "local" / "hardware.json")
    got = badge.receiver_mac(path, ask=lambda _: "12:34:56:78:9a:bc")
    kept = json.loads(Path(path).read_text())
    again = badge.receiver_mac(path, ask=lambda _: (_ for _ in ()).throw(AssertionError("asked twice")))
    check("the receiver's MAC is asked once and kept in local/hardware.json",
          got == again == "12:34:56:78:9A:BC" and kept == {"visor_receiver": "12:34:56:78:9A:BC"})
    check("without one the badge is flashed without the visor", badge.receiver_mac(
        str(Path(d) / "none.json"), ask=lambda _: "") is None)
    badge.save_local_hw({"visor_controllers": {"AA:BB:CC:DD:EE:01": "left badge"}}, path)
    check("the receiver's controllers come from local/hardware.json",
          badge.visor_paired(path) == {"aa:bb:cc:dd:ee:01": "left badge"} and badge.visor_paired(d + "/x") == {})

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
