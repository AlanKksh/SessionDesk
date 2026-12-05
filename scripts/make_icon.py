"""Generates assets/icon.png and assets/icon.ico.

To use YOUR own icon: replace assets/icon.png with any square PNG (512x512 is ideal)
and run:  python scripts/make_icon.py --from-png
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw

root = Path(__file__).resolve().parents[1]
assets = root / "assets"
assets.mkdir(exist_ok=True)
png = assets / "icon.png"

if "--from-png" not in sys.argv or not png.exists():
    S = 512
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # rounded square background, teal -> blue gradient
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / S
        gd.line([(0, y), (S, y)], fill=(int(20 + 20 * t), int(184 - 90 * t), int(166 + 60 * t), 255))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([16, 16, S - 16, S - 16], radius=110, fill=255)
    img.paste(grad, (0, 0), mask)
    # two monitors linked by an arrow
    white = (255, 255, 255, 255)
    d.rounded_rectangle([70, 120, 260, 260], radius=18, outline=white, width=22)
    d.rectangle([140, 260, 190, 300], fill=white)
    d.rounded_rectangle([252, 252, 442, 392], radius=18, fill=white)
    d.rectangle([322, 392, 372, 430], fill=white)
    d.line([(200, 330), (250, 330)], fill=white, width=0)
    d.polygon([(300, 150), (380, 150), (380, 110), (440, 175), (380, 240), (380, 200), (300, 200)], fill=white)
    img.save(png)

src = Image.open(png).convert("RGBA")
src.save(assets / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("ok:", assets / "icon.ico")
