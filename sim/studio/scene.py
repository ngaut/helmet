"""Draws the studio's camera picture: a sticky note on a workbench (what the helmet camera "sees"
in the reading demo). Original artwork made here; Caveat font (OFL) for the handwriting.
  python sim/studio/scene.py out.jpg [font.ttf]"""
import math
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 1280, 720
LINES = ["Ship 24 helmets", "to Berlin", "Friday, 3 pm"]


def wood(rng):
    """Horizontal planks: noise stretched along x, a seam every 180 px, a soft vignette."""
    small = rng.normal(0, 1, (H, W // 48))
    streaks = np.asarray(Image.fromarray(((small - small.min()) / np.ptp(small) * 255).astype(np.uint8))
                         .resize((W, H), Image.BICUBIC)).astype(float) / 255
    y = np.arange(H)[:, None]
    x = np.arange(W)[None, :]
    base = np.array([112, 78, 50], float)
    hi = np.array([158, 116, 78], float)
    img = base + (hi - base) * (0.35 + 0.65 * streaks[..., None])
    img *= np.where((y % 180) < 3, 0.55, 1.0)[..., None]                      # plank seams
    img += rng.normal(0, 3, (H, W, 1))
    vignette = 1 - 0.3 * (((x - W / 2) / (W / 2)) ** 2 + ((y - H / 2) / (H / 2)) ** 2)
    return Image.fromarray(np.clip(img * vignette[..., None], 0, 255).astype(np.uint8))


def main(out, font_path):
    rng = np.random.default_rng(7)
    img = wood(rng).convert("RGBA")

    # a screwdriver and a pen, simple shapes with soft shadows
    def tool(points, color, width, shadow=8):
        layer = Image.new("RGBA", (W, H))
        d = ImageDraw.Draw(layer)
        d.line([(x + shadow, y + shadow) for x, y in points], fill=(0, 0, 0, 90), width=width)
        layer = layer.filter(ImageFilter.GaussianBlur(6))
        d = ImageDraw.Draw(layer)
        d.line(points, fill=color, width=width)
        return layer
    img = Image.alpha_composite(img, tool([(90, 610), (330, 520)], (210, 60, 40, 255), 34))
    img = Image.alpha_composite(img, tool([(330, 520), (470, 468)], (190, 194, 200, 255), 10))
    img = Image.alpha_composite(img, tool([(980, 640), (1210, 560)], (30, 32, 38, 255), 14))

    # the sticky note
    note = Image.new("RGBA", (500, 500), (0, 0, 0, 0))
    d = ImageDraw.Draw(note)
    d.rectangle((0, 0, 499, 499), fill=(250, 222, 92, 255))
    d.rectangle((0, 0, 499, 60), fill=(242, 208, 70, 255))                 # the glued strip
    font = ImageFont.truetype(font_path, 76)
    font.set_variation_by_axes([600])
    for i, line in enumerate(LINES):
        d.text((40, 105 + i * 112), line, fill=(28, 36, 70, 255), font=font)
    d.line((40, 455, 300, 448), fill=(200, 40, 40, 255), width=6)          # an underline
    note = note.rotate(-6, resample=Image.BICUBIC, expand=True)
    shadow = Image.new("RGBA", note.size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 120), mask=note.split()[3])
    shadow = shadow.filter(ImageFilter.GaussianBlur(14))
    x, y = (W - note.width) // 2 + 40, (H - note.height) // 2 - 10
    img.alpha_composite(shadow, (x + 14, y + 18))
    img.alpha_composite(note, (x, y))

    # camera look: slight blur and noise
    rgb = img.convert("RGB").filter(ImageFilter.GaussianBlur(0.6))
    a = np.asarray(rgb).astype(float) + rng.normal(0, 3, (H, W, 3))
    Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).save(out, quality=92)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "Caveat.ttf")
    _ = math
