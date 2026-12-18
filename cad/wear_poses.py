"""六个佩戴姿势的渲染拼图（调 wear_render.py），写 build/wear_poses.png。"""
import os, subprocess, sys
from PIL import Image, ImageDraw, ImageFont

V = '0.75,0.12,1000,0,-20,10'
POSES = [  # 名字, 低头, 转头, 侧弯, 面罩开度, 炮塔偏航, 炮塔俯仰
    ('正常站立', 0, 0, 0, 0, 0, 0),
    ('低头 35°（面罩全开）', 35, 0, 0, 46, 0, -20),
    ('仰头 50°', -50, 0, 0, 0, 0, 30),
    ('转头 70°（炮塔朝后）', 0, 70, 0, 0, 180, 0),
    ('侧弯 35°（面罩全开）', 0, 0, 35, 46, 90, 0),
    ('回头看（低 20 + 转 60 + 侧 20）', 20, 60, 20, 0, -60, 10),
]
os.makedirs('build/render', exist_ok=True)
ims = []
for i, (label, *a) in enumerate(POSES, 1):
    png = f'build/render/p{i}.png'
    subprocess.run([sys.executable, 'wear_render.py', f'p{i}', *map(str, a), V, png], check=True)
    ims.append((label, Image.open(png).convert('RGB')))
w, h = ims[0][1].size
out = Image.new('RGB', (w * 3, h * 2), (27, 29, 34))
font = ImageFont.truetype('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 22)
d = ImageDraw.Draw(out)
for i, (label, im) in enumerate(ims):
    x, y = (i % 3) * w, (i // 3) * h
    out.paste(im, (x, y)); d.text((x + 12, y + 8), label, font=font, fill=(235, 235, 235))
out.save('build/wear_poses.png')
print('build/wear_poses.png')
