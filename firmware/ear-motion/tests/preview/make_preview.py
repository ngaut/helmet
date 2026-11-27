"""Turns the host preview's raw RGB565 frames into a labelled contact sheet and an animated GIF,
masked to the round 360x360 screen. Usage: make_preview.py frames.raw marks.txt out_dir"""
import os
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFont

raw, marks, out = sys.argv[1:4]
os.makedirs(out, exist_ok=True)
data = np.fromfile(raw, dtype="<u2").reshape(-1, 360, 360)
rgb = np.stack([((data >> 11) & 31) * 255 // 31, ((data >> 5) & 63) * 255 // 63, (data & 31) * 255 // 31], -1)
rgb = rgb.astype(np.uint8)

mask = Image.new("L", (360, 360), 0)
ImageDraw.Draw(mask).ellipse((0, 0, 359, 359), fill=255)


def badge(i, bg=(28, 30, 34)):
    img = Image.new("RGB", (380, 380), bg)
    img.paste(Image.fromarray(rgb[i]), (10, 10), mask)
    ImageDraw.Draw(img).ellipse((8, 8, 371, 371), outline=(70, 72, 78), width=3)
    return img


stills = [(l.split()[0], int(l.split()[1])) for l in open(marks) if l.strip()]
cols = 3
rows = (len(stills) + cols - 1) // cols
sheet = Image.new("RGB", (cols * 380, rows * 412), (28, 30, 34))
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype("DejaVuSans.ttf", 20)
except OSError:
    font = ImageFont.load_default()
for k, (name, i) in enumerate(stills):
    x, y = (k % cols) * 380, (k // cols) * 412
    sheet.paste(badge(i), (x, y))
    draw.text((x + 190, y + 392), name.replace("_", " "), fill=(200, 204, 210), font=font, anchor="mm")
sheet.save(os.path.join(out, "badge_face_states.png"))

frames = [badge(i).resize((240, 240), Image.LANCZOS) for i in range(0, len(rgb), 2)]
frames[0].save(os.path.join(out, "badge_face.gif"), save_all=True, append_images=frames[1:], duration=66, loop=0)
print("wrote", len(stills), "stills and", len(frames), "gif frames")
