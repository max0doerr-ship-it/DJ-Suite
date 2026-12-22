"""Draws the setup wizard's pictures, Dev's and Beta's (run once, the PNGs are committed).

    python installer/make_wizard_images.py

wizard-<w>.png: the tall picture on the Welcome and Finished pages. wizard-small-<w>.png: the
logo at the top right of the other pages. Several sizes each, so Setup stays sharp at any
Windows display scaling (Inno Setup picks the closest). Colors are DJ Suite's shared design:
background #0B0B0E, tab accents Live #2E8BFF, Sets #B45CFF, FX #FF6A2B, Cues #2FD67B.
Needs Pillow; uses the Inter font when it is installed (falls back to DejaVu Sans).
"""
import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
# Per build: its logo, name, line under it
BUILDS = {"dev": ("logo-dev.png", "DJ Suite Dev", "LIVE  \u00b7  SETS  \u00b7  FX  \u00b7  CUES"),
          "beta": ("logo.png", "DJ Suite Beta", "LIVE  \u00b7  SETS  \u00b7  CUES")}

BG = (11, 11, 14)
TEXT = (244, 244, 246)
TEXT_2 = (166, 166, 175)
ACCENTS = [(46, 139, 255), (180, 92, 255), (255, 106, 43), (47, 214, 123)]

# Inno Setup's sizes for 100% ... 250% display scaling
BIG = [(164, 314), (192, 386), (246, 459), (273, 556), (328, 604), (355, 700), (410, 797)]
SMALL = [(55, 55), (64, 68), (83, 80), (92, 97), (110, 106), (119, 123), (138, 140)]

FONTS = {
    "bold": ["/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf", "C:/Windows/Fonts/segoeuib.ttf",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    "medium": ["/usr/share/fonts/opentype/inter/Inter-Medium.otf", "C:/Windows/Fonts/segoeui.ttf",
               "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
}


def font(kind, size):
    for path in FONTS[kind]:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def glow(size, center, radius, color, strength):
    """A soft colored light on a transparent layer."""
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x, y = center
    d.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color + (int(255 * strength),))
    return layer.filter(ImageFilter.GaussianBlur(radius * 0.55))


def big(w, h, logo_file, name, line):
    s = w / 164  # scale against the 100% size
    # Drawn at 2x, then scaled down: smooth edges on the bars and text
    W, H = w * 2, h * 2
    S = s * 2
    img = Image.new("RGBA", (W, H), BG + (255,))

    # Light from behind the logo (blue) and a warmer one low down (violet)
    img.alpha_composite(glow((W, H), (W * 0.5, H * 0.30), 110 * S, ACCENTS[0], 0.22))
    img.alpha_composite(glow((W, H), (W * 0.55, H * 0.98), 120 * S, ACCENTS[1], 0.16))

    # Waveform along the bottom, fading from blue through violet and orange to green
    rnd = random.Random(7)
    bars = 21
    gap = 2.2 * S
    bw = (W - 2 * 14 * S - gap * (bars - 1)) / bars
    base = H - 34 * S
    wave = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    wd = ImageDraw.Draw(wave)
    for i in range(bars):
        t = i / (bars - 1)
        seg = min(int(t * 3), 2)
        color = lerp(ACCENTS[seg], ACCENTS[seg + 1], t * 3 - seg)
        env = 0.35 + 0.65 * math.sin(math.pi * (0.08 + 0.84 * t)) ** 1.5
        bh = (10 + 46 * env * (0.55 + 0.45 * rnd.random())) * S
        x0 = 14 * S + i * (bw + gap)
        wd.rounded_rectangle((x0, base - bh, x0 + bw, base), radius=bw / 2, fill=color + (215,))
        # mirrored reflection, fainter
        wd.rounded_rectangle((x0, base + 3 * S, x0 + bw, base + 3 * S + bh * 0.35), radius=bw / 2,
                             fill=color + (45,))
    img.alpha_composite(wave.filter(ImageFilter.GaussianBlur(6 * S)))  # bloom
    img.alpha_composite(wave)

    # Logo with a soft shadow
    ls = int(92 * S)
    logo = Image.open(os.path.join(HERE, "..", logo_file)).convert("RGBA").resize((ls, ls), Image.LANCZOS)
    lx, ly = (W - ls) // 2, int(H * 0.30 - ls / 2 - 10 * S)
    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 170), (lx, ly + int(6 * S), lx + ls, ly + ls + int(6 * S)), logo.split()[3])
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(9 * S)))
    img.alpha_composite(logo, (lx, ly))

    # Name and line under it
    d = ImageDraw.Draw(img)
    f1 = font("bold", int(20 * S))
    f2 = font("medium", int(9.5 * S))
    ty = ly + ls + 18 * S
    d.text((W / 2, ty), name, font=f1, fill=TEXT, anchor="mt")
    ty += 30 * S
    d.text((W / 2, ty), line, font=f2, fill=TEXT_2, anchor="mt")

    return img.resize((w, h), Image.LANCZOS).convert("RGB")


def small(w, h, logo_file):
    # Just the logo, on a see-through background so it sits cleanly in the header
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ls = int(min(w, h) * 0.92)
    logo = Image.open(os.path.join(HERE, "..", logo_file)).convert("RGBA").resize((ls, ls), Image.LANCZOS)
    img.alpha_composite(logo, ((w - ls) // 2, (h - ls) // 2))
    return img


def main():
    for build, (logo_file, name, line) in BUILDS.items():
        out = os.path.join(HERE, "wizard", build)
        os.makedirs(out, exist_ok=True)
        for w, h in BIG:
            big(w, h, logo_file, name, line).save(os.path.join(out, f"wizard-{w}.png"))
        for w, h in SMALL:
            small(w, h, logo_file).save(os.path.join(out, f"wizard-small-{w}.png"))
        print("wrote", len(BIG) + len(SMALL), "pictures to", out)


if __name__ == "__main__":
    main()
