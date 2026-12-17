"""Draws the QueSet icon: a waveform on a dark tile with three hotcue markers. Writes assets/icon.png and icon.ico."""

import math
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024  # drawn large, then scaled down
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# tile with a soft vertical gradient
tile = Image.new("RGBA", (S, S))
td = ImageDraw.Draw(tile)
for y in range(S):
    t = y / S
    td.line([(0, y), (S, y)], fill=(int(32 - 12 * t), int(36 - 12 * t), int(46 - 14 * t), 255))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle([40, 40, S - 40, S - 40], radius=200, fill=255)
img.paste(tile, (0, 0), mask)

# waveform bars, louder in the middle like a drop
cx0, cx1, mid = 150, S - 150, S // 2 + 40
n = 23
w = (cx1 - cx0) / n
for i in range(n):
    x = cx0 + i * w + w * 0.18
    env = 0.35 + 0.65 * (0.5 + 0.5 * math.sin((i / (n - 1)) * math.pi * 1.0 - 0.2)) ** 1.5
    wig = 0.75 + 0.25 * math.sin(i * 2.3) * math.cos(i * 0.7)
    h = 300 * env * wig
    blend = i / (n - 1)
    col = (int(70 + 60 * blend), int(150 - 30 * blend), 253, 255)
    d.rounded_rectangle([x, mid - h, x + w * 0.64, mid + h * 0.55], radius=int(w * 0.3), fill=col)

# hotcue markers (Intro green, Drop red, Outro purple)
for x, col in ((cx0 + w * 2.5, (0, 220, 90)), (S // 2 - 10, (245, 50, 50)), (cx1 - w * 2.5, (170, 60, 255))):
    d.rectangle([x - 14, 150, x + 14, S - 190], fill=col + (255,))
    d.polygon([(x - 14, 150), (x + 80, 150), (x + 80, 215), (x - 14, 245)], fill=col + (255,))

out = Path(__file__).resolve().parents[1] / "assets"
out.mkdir(exist_ok=True)
big = img.resize((256, 256), Image.LANCZOS)
big.save(out / "icon.png")
img.resize((256, 256), Image.LANCZOS).save(out / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("written", out)

# small folder icon for the "recent folders" button
F = 160
fimg = Image.new("RGBA", (F, F), (0, 0, 0, 0))
fd = ImageDraw.Draw(fimg)
fd.rounded_rectangle([10, 34, 78, 62], radius=12, fill=(214, 170, 72, 255))        # tab
fd.rounded_rectangle([10, 48, 150, 136], radius=14, fill=(240, 192, 84, 255))      # body
fd.rounded_rectangle([10, 62, 150, 136], radius=14, fill=(250, 206, 102, 255))     # front
fimg.resize((20, 20), Image.LANCZOS).save(out / "folder.png")
