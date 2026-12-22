"""Draws DJ Suite Dev's logo and icon from logo.png (run once, the files are committed):

    python installer/make_dev_icon.py

The same picture on a red background instead of the dark one, so Dev and Beta are easy to tell apart
on the Desktop and the taskbar. Needs Pillow and numpy.
"""
import os

import numpy as np
from PIL import Image

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")

a = np.asarray(Image.open(os.path.join(ROOT, "logo.png")).convert("RGBA")).astype(float)
rgb, alpha = a[..., :3], a[..., 3:]
# The background is dark: how far a pixel is from it says how much of the drawing it is
ink = np.clip((rgb.max(axis=2, keepdims=True) - 45) / 90, 0, 1)
h = rgb.shape[0]
t = np.linspace(0, 1, h)[:, None, None]
red = np.array([226, 52, 38]) * (1 - t) + np.array([150, 20, 24]) * t
out = red * (1 - ink) + np.array([255, 255, 255]) * ink  # and the drawing in white
img = Image.fromarray(np.concatenate([out, alpha], axis=2).round().astype("uint8"), "RGBA")
img.save(os.path.join(ROOT, "logo-dev.png"))
img.save(os.path.join(ROOT, "icon-dev.ico"), sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
