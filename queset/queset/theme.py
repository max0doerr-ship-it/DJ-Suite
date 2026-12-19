"""Colors and fonts shared by every part of the window."""

import os
import sys
from pathlib import Path

# The DJ Suite design, shared with fxbox, Segue and the suite: one palette across every tool.
BG = "#0B0B0E"          # window
BG_DEEP = "#08080A"     # waveform well
PANEL = "#131317"       # cards
PANEL_HI = "#1C1C22"    # buttons, inputs
HOVER = "#26262C"       # buttons under the mouse
SELECT = "#1E3354"      # selected rows
BORDER = "#26262C"
TEXT = "#F4F4F6"
MUTED = "#A6A6AF"
FAINT = "#6C6C76"
ACCENT = "#2E8BFF"
ACCENT_HI = "#5AA2FF"
ACCENT_LO = "#16294A"
OK = "#30D158"
WARN = "#FFD60A"
ERR = "#FF453A"
INFO = "#8FB8FF"
RADIUS = 12             # cards
BTN_RADIUS = 10



def _ui_fonts() -> tuple[str, str]:
    """The newest UI font the system has, for body text and for headings: Segoe UI Variable on Windows 11 (crisper
    at every size), Segoe UI on Windows 10, Inter elsewhere when it's installed."""
    if sys.platform == "win32":
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        if (fonts / "SegUIVar.ttf").exists():
            return "Segoe UI Variable Text", "Segoe UI Variable Display"
        return "Segoe UI", "Segoe UI"
    for folder in ("/usr/share/fonts", "/usr/local/share/fonts", str(Path.home() / ".fonts")):
        if any(Path(folder).glob("**/Inter*.[ot]tf")):
            return "Inter", "Inter"
    return "DejaVu Sans", "DejaVu Sans"


_UI, _DISPLAY = _ui_fonts()
_MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"
# Fonts are Tk *named* fonts: a font given as a tuple is built again for every text item or widget that uses it
# and thrown away with them, which made each click on a track take ~150 ms of font loading. register_fonts()
# makes them once per Tk interpreter.
_SPECS = {
    "QueSetFont": (_UI, 10, "normal"),
    "QueSetFontBold": (_UI, 10, "bold"),
    "QueSetFontSmall": (_UI, 8, "normal"),
    "QueSetFontSmallBold": (_UI, 8, "bold"),
    "QueSetFontNum": (_UI, 9, "normal"),                 # times, bar numbers
    "QueSetFontTitle": (_DISPLAY, 15, "bold"),
    "QueSetFontH1": (_DISPLAY, 13, "bold"),
    "QueSetFontH2": (_DISPLAY, 11, "bold"),
    "QueSetFontMono": (_MONO, 10, "normal"),
}
FONT = "QueSetFont"
FONT_BOLD = "QueSetFontBold"
FONT_SMALL = "QueSetFontSmall"
FONT_SMALL_BOLD = "QueSetFontSmallBold"
FONT_NUM = "QueSetFontNum"
FONT_TITLE = "QueSetFontTitle"
FONT_H1 = "QueSetFontH1"
FONT_H2 = "QueSetFontH2"
FONT_MONO = "QueSetFontMono"
_kept: list = []


def register_fonts(master) -> None:
    """Creates the named fonts in master's Tk interpreter (once; later calls do nothing)."""
    import tkinter.font as tkfont
    have = set(tkfont.names(master))
    for name, (family, size, weight) in _SPECS.items():
        if name not in have:
            _kept.append(tkfont.Font(root=master, name=name, family=family, size=size, weight=weight))


def contrast_text(hex_rgb: str) -> str:
    """Black or white, whichever reads better on this colour (for text on cue flags and badges)."""
    h = hex_rgb.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (r, g, b)]
    lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    return "#0b0d11" if lum > 0.22 else "#ffffff"


def screen_color(hex_rgb: str) -> str:
    """Serato stores dim colors (CC0000) and shows them brighter; brighten for display."""
    r, g, b = (int(hex_rgb[i:i + 2], 16) for i in (0, 2, 4))
    k = 255 / max(r, g, b, 1)
    return "#%02x%02x%02x" % (int(r * k), int(g * k), int(b * k))
