"""Decodes the host test's pose packets exactly like extension/inject.js (onPose + headAngles)
and checks the head angles. Run: python3 tests/check_packets.py <host_test output>"""
import math
import struct
import sys

EXPECT = {  # label: (pitch, roll, yaw) in the extension's convention, degrees
    "level": (0, 0, 0), "pitch_down_30": (30, 0, 0), "yaw_right_40": (0, 0, 40),
    "roll_right_20": (0, 20, 0), "mixed_25_m15_10": (-15, 10, 25), "bias_30s": (0, 0, None),
}
TOL = {"bias_30s": 3.0}


def head_angles(q):          # same maths as headAngles() in extension/inject.js
    w, x, y, z = q
    r01, r11 = 2 * (x * y - w * z), 1 - 2 * (x * x + z * z)
    r20, r21, r22 = 2 * (x * z - w * y), 2 * (y * z + w * x), 1 - 2 * (x * x + y * y)
    pitch_up = math.asin(max(-1, min(1, r21)))
    roll_right = math.atan2(-r20, r22)
    yaw_left = math.atan2(-r01, r11)
    return -math.degrees(pitch_up), math.degrees(roll_right), -math.degrees(yaw_left)


def main(path):
    fails, q0 = 0, None
    for line in open(path):
        if not line.startswith("PKT "):
            continue
        _, label, hexs = line.split()
        raw = bytes.fromhex(hexs)
        assert len(raw) == 22, len(raw)
        seq, *v = struct.unpack("<H10h", raw)
        q = [c / 16384 for c in v[:4]]
        n = math.sqrt(sum(c * c for c in q))
        q = [c / n for c in q]
        if q0 is None:
            q0 = q                                   # the extension's "straight ahead"
        # relative to q0: conj(q0) * q
        a, b = [q0[0], -q0[1], -q0[2], -q0[3]], q
        rel = [a[0]*b[0]-a[1]*b[1]-a[2]*b[2]-a[3]*b[3], a[0]*b[1]+a[1]*b[0]+a[2]*b[3]-a[3]*b[2],
               a[0]*b[2]-a[1]*b[3]+a[2]*b[0]+a[3]*b[1], a[0]*b[3]+a[1]*b[2]-a[2]*b[1]+a[3]*b[0]]
        got = head_angles(rel if label != "bias_30s" else q)
        want, tol = EXPECT[label], TOL.get(label, 2.0)
        ok = all(w is None or abs(g - w) <= tol for g, w in zip(got, want))
        fails += not ok
        print(f"  {'ok ' if ok else 'FAIL'} {label:16} pitch {got[0]:6.1f} roll {got[1]:6.1f} yaw {got[2]:6.1f}"
              f"   accel mg {v[7:10]}")
    sys.exit(1 if fails else 0)


main(sys.argv[1])
