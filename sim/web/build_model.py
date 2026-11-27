"""Builds the simulator's helmet model from the CAD parts (the parametric helmet project:
parts/*.stl, parts/turret/*.stl, helmet.py for the visor pivot and the drive):

    python3 sim/web/build_model.py <helmet CAD folder> [out.bin]     (default: helmet_model.bin)

Same parts, pivots and gearing as the CAD's own preview.py; the colours follow the reference
render (light shell, grey brow band, smoked shield, signal-orange rings). The head and torso
models are left out. Output format: see server/jarvis/sim_web/model.js.
"""
import glob
import json
import os
import struct
import sys

import numpy as np
import trimesh

GEAR = ("visor_gear_l", "visor_gear_r")
MOVING = ("visor", "visor_shield", "servo_hub_l", "servo_hub_r")
TURRET_PITCH = ("turret_head", "turret_lens", "turret_laser_ring", "turret_emitter", "turret_led")
MAX_FACES = 90000


def colour(n):
    if n in ("servo_hub_l", "servo_hub_r", "turret_ring", "turret_laser_ring"):
        return "#ff8a1f"
    if n == "visor_shield":
        return "#8fa6bb"
    if n == "visor":
        return "#6c7178"
    if n == "chin_bar":
        return "#8a8f96"
    if n in ("bezel_l", "bezel_r", "bezel_rear"):
        return "#2a2d31"
    if n in GEAR or n.startswith(("gear_cover", "servo_door")):
        return "#4a4e54"
    if n == "turret_lens":
        return "#08090b"
    if n == "turret_led":
        return "#34e0ff"
    if n == "turret_emitter":
        return "#ff3020"
    if n == "turret_slip":
        return "#c8a24a"
    return "#e4e6e9"            # shell, pod cover, covers, turret body


def main():
    src = sys.argv[1]
    dst = sys.argv[2] if len(sys.argv) > 2 else "helmet_model.bin"
    sys.path.insert(0, src)
    cwd = os.getcwd()
    os.chdir(src)
    import helmet as H
    P = H.P
    drive = H.ear_drive_frame(P)
    C, hc, _ = np.load("parts/turret/frame.npy")
    files = [(os.path.basename(f)[:-4], f) for f in sorted(glob.glob("parts/*.stl"))]
    files = [(n, f) for n, f in files if not n.startswith(("tool_", "option_"))]
    files += [("turret_" + os.path.basename(f)[:-4], f) for f in sorted(glob.glob("parts/turret/*.stl"))
              if not f.endswith("beam.stl")]                  # the laser is never on in the simulator
    parts, blobs, off = [], [], 0
    for n, f in files:
        m = trimesh.load(f)
        if len(m.faces) > MAX_FACES:
            m = m.simplify_quadric_decimation(face_count=MAX_FACES)
        v = m.vertices.astype("<f4").tobytes()
        i = m.faces.astype("<u4").tobytes()
        tur = "pitch" if n in TURRET_PITCH else "yaw" if n == "turret_stage" else ""
        parts.append({"name": n, "label": n, "color": colour(n), "moving": n in MOVING, "gear": n in GEAR,
                      "tur": tur, "v": [off, len(v) // 4], "i": [off + len(v), len(i) // 4]})
        blobs += [v, i]
        off += len(v) + len(i)
    os.chdir(cwd)
    cfg = {"pivot": list(P["pivot"]), "open": P["open_deg"], "ratio": P["visor_ratio"],
           "gear": [drive["py"], drive["pz"]], "C": [float(x) for x in C], "hy": float(hc[1]),
           "source": "helmet CAD parts/ (parametric project)"}
    head = json.dumps({"cfg": cfg, "parts": parts}).encode()
    start = (8 + len(head) + 3) & ~3
    with open(dst, "wb") as out:
        out.write(b"HLM1" + struct.pack("<I", len(head)) + head + b" " * (start - 8 - len(head)))
        for b in blobs:
            out.write(b)
    print(f"{len(parts)} parts, {os.path.getsize(dst) / 1e6:.1f} MB -> {dst}")


if __name__ == "__main__":
    main()
