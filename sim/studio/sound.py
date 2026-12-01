"""The films' sound, made here (no samples): interface tones, the visor servo, the music bed.

Used by sim/studio/web/film.py and concept.py.
"""
import numpy as np

SR = 48000


def tone(freq, dur, amp, attack=0.01, release=0.2, kind="sine"):
    t = np.arange(int(dur * SR)) / SR
    if kind == "sine":
        x = np.sin(2 * np.pi * freq * t)
    else:                                          # soft saw (few harmonics)
        x = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, 7))
    env = np.minimum(1, t / attack) * np.clip((dur - t) / release, 0, 1)
    return (amp * x * env).astype("float32")


def servo(dur):
    """The visor servo: a filtered buzz with a little pitch glide, and a soft end stop."""
    t = np.arange(int(dur * SR)) / SR
    f = 150 + 60 * np.sin(np.pi * t / dur)
    ph = 2 * np.pi * np.cumsum(f) / SR
    buzz = np.sign(np.sin(ph)) * 0.5 + np.sin(2 * ph) * 0.3
    rng = np.random.default_rng(3)
    noise = rng.normal(0, 0.25, len(t))
    x = (buzz + noise).astype("float32")
    x = np.convolve(x, np.ones(24) / 24, mode="same")
    env = np.minimum(1, t / 0.04) * np.clip((dur - t) / 0.06, 0, 1)
    click = np.zeros(int(0.08 * SR), "float32")
    click[:200] = rng.normal(0, 0.6, 200) * np.linspace(1, 0, 200)
    return np.concatenate([(0.10 * x * env).astype("float32"), 0.25 * click])


def music(total):
    """An ambient pad: four slow chords (A minor feel), a gentle pulse, swells at the start and end."""
    n = int(total * SR)
    mix = np.zeros(n, "float32")
    chords = [[110, 164.81, 220, 261.63, 329.63], [87.31, 130.81, 174.61, 220, 261.63],
              [130.81, 196, 261.63, 329.63, 392], [98, 146.83, 196, 246.94, 293.66]]
    bar = 4.0
    k = 0
    t = 0.0
    while t < total:
        dur = min(bar + 1.5, total - t)
        seg = sum(tone(fr, dur, 0.05 / (1 + i * 0.4), attack=1.2, release=1.4, kind="saw") for i, fr in enumerate(chords[k % 4]))
        a = int(t * SR)
        mix[a:a + len(seg)] += seg[: n - a]
        t += bar
        k += 1
    # gentle pulse on the beat (sub sine)
    for b in np.arange(0, total, 0.5):
        p = tone(55, 0.35, 0.05, attack=0.005, release=0.3)
        a = int(b * SR)
        mix[a:a + len(p)] += p[: n - a]
    mix = np.convolve(mix, np.ones(12) / 12, mode="same").astype("float32")   # soften the saws
    return mix
