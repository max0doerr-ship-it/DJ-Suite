"""Small images drawn at run time with numpy: rounded corners for buttons, cards and pads (Tk has none of its own),
and the waveform picture. Pure numpy + zlib, so nothing extra is bundled."""

from __future__ import annotations

import base64
import struct
import zlib

import numpy as np


def rgb(hex_color: str) -> np.ndarray:
    h = hex_color.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)


def png_bytes(img: np.ndarray) -> bytes:
    """uint8 H×W×3 (or ×4) array to a PNG file."""
    img = np.ascontiguousarray(img, dtype=np.uint8)
    h, w, ch = img.shape
    raw = np.empty((h, 1 + w * ch), dtype=np.uint8)
    raw[:, 0] = 0
    raw[:, 1:] = img.reshape(h, w * ch)

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    head = struct.pack(">IIBBBBB", w, h, 8, 6 if ch == 4 else 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(raw.tobytes(), 1))
            + chunk(b"IEND", b""))


_ppm_ok = True


def photo(img: np.ndarray, master=None):
    """A Tk PhotoImage of a uint8 H×W×3 (or ×4) array. Opaque pictures go in as raw PPM (no compression: about 5x
    faster than PNG, which matters for the waveform while zooming); PNG for transparency or if Tk refuses PPM."""
    global _ppm_ok
    import tkinter as tk
    img = np.ascontiguousarray(img, dtype=np.uint8)
    if _ppm_ok and img.ndim == 3 and img.shape[2] == 3:
        h, w, _ = img.shape
        try:
            return tk.PhotoImage(master=master, data=b"P6 %d %d 255 " % (w, h) + img.tobytes(), format="ppm")
        except tk.TclError:
            _ppm_ok = False
    return tk.PhotoImage(master=master, data=base64.b64encode(png_bytes(img)).decode("ascii"), format="png")


def _coverage(w: int, h: int, r: float, inset: float = 0.0) -> np.ndarray:
    """How much of each pixel lies inside a rounded rectangle (anti-aliased edge)."""
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    xs += 0.5
    ys += 0.5
    r = max(0.0, r - inset)
    x0, y0, x1, y1 = inset + r, inset + r, w - inset - r, h - inset - r
    dx = np.maximum(np.maximum(x0 - xs, xs - x1), 0)
    dy = np.maximum(np.maximum(y0 - ys, ys - y1), 0)
    inside_box = (xs >= inset) & (xs <= w - inset) & (ys >= inset) & (ys <= h - inset)
    d = np.sqrt(dx * dx + dy * dy) - r                     # signed distance outside the rounded corners
    edge = np.minimum.reduce([xs - inset, w - inset - xs, ys - inset, h - inset - ys])
    cov = np.clip(0.5 - d, 0, 1) * np.clip(edge + 0.5, 0, 1)
    return np.where(inside_box | (d < 0.5), cov, 0).astype(np.float32)


def rounded(w: int, h: int, r: float, fill: str, behind: str, outline: str | None = None, width: float = 1.0,
            top_glow: str | None = None) -> np.ndarray:
    """A rounded rectangle painted over the colour `behind` (so it needs no transparency)."""
    out = np.empty((h, w, 3), np.float32)
    out[:] = rgb(behind)
    outer = _coverage(w, h, r)[..., None]
    if outline:
        out = out * (1 - outer) + rgb(outline) * outer
        inner = _coverage(w, h, r, inset=width)[..., None]
        out = out * (1 - inner) + rgb(fill) * inner
    else:
        out = out * (1 - outer) + rgb(fill) * outer
    if top_glow:
        # a soft wash of colour from the top edge, like a lit pad
        fade = np.clip(1 - np.arange(h, dtype=np.float32) / max(1, h * 0.55), 0, 1)[:, None, None] * 0.22
        inner = _coverage(w, h, r, inset=width if outline else 0)[..., None]
        out = out * (1 - fade * inner) + rgb(top_glow) * fade * inner
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


class Images:
    """Keeps PhotoImages alive (Tk drops images nobody references)."""

    def __init__(self, master):
        self.master = master
        self._keep: dict = {}

    def rounded(self, key, *args, **kw):
        if key not in self._keep:
            self._keep[key] = photo(rounded(*args, **kw), self.master)
        return self._keep[key]

    def drop(self, which) -> None:
        """Lets go of the pictures whose key `which(key)` picks (pads drawn at a size the window no longer has:
        dragging the window's edge made a new set at every width, and they were all kept)."""
        for key in [k for k in self._keep if which(k)]:
            del self._keep[key]

    def checkbox(self, key, size, *args, gap: int = 8, **kw):
        """The box with `gap` pixels of the background to its right, between it and the label."""
        if key not in self._keep:
            box = checkbox(size, *args, **kw)
            img = np.empty((size, size + gap, 3), np.uint8)
            img[:] = box[0, 0]              # a corner pixel: the background colour
            img[:, :size] = box
            self._keep[key] = photo(img, self.master)
        return self._keep[key]


def _segment_distance(xs: np.ndarray, ys: np.ndarray, a, b) -> np.ndarray:
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    t = np.clip(((xs - ax) * vx + (ys - ay) * vy) / max(vx * vx + vy * vy, 1e-6), 0, 1)
    return np.hypot(xs - (ax + t * vx), ys - (ay + t * vy))


def checkbox(size: int, checked: bool, fill: str, box: str, outline: str, behind: str, mark: str = "#ffffff",
             hover: bool = False) -> np.ndarray:
    """A rounded check box like the ones in Windows 11: an outlined square, or a filled one with a tick."""
    if checked:
        img = rounded(size, size, size * 0.25, fill, behind)
        ys, xs = np.mgrid[0:size, 0:size].astype(np.float32) + 0.5
        s = size
        pts = [(0.26 * s, 0.53 * s), (0.43 * s, 0.70 * s), (0.75 * s, 0.33 * s)]
        d = np.minimum(_segment_distance(xs, ys, pts[0], pts[1]), _segment_distance(xs, ys, pts[1], pts[2]))
        cov = np.clip(s * 0.075 + 0.5 - d, 0, 1)[..., None]
        out = img.astype(np.float32) * (1 - cov) + rgb(mark) * cov
        return np.clip(out + 0.5, 0, 255).astype(np.uint8)
    return rounded(size, size, size * 0.25, box, behind, outline=outline if not hover else fill, width=1.3)
