"""Waveform overview with the hotcues, saved loops, the phrase grid and the detected sections. Cues can be edited
here: drag a flag to move it (snaps to bars, Shift snaps to beats), click it and use the arrow keys to nudge it,
right-click it to rename, retype or delete it, double-click or right-click the waveform to add one, Ctrl+Z undoes."""

from __future__ import annotations

import bisect
import copy
import sys
import tkinter as tk
from tkinter import simpledialog

import numpy as np

from .theme import register_fonts
from .theme import BG_DEEP, FAINT, FONT, FONT_SMALL, FONT_SMALL_BOLD, MUTED, PANEL, TEXT, contrast_text, screen_color
from .ui_assets import photo, rgb

# frequency colors (bass red, mids green, highs blue), as DJ software does
LOW = (255, 82, 82)
MID = (96, 224, 128)
HIGH = (96, 150, 255)
MIX_TINT = "#ffffff"
WAVE_BG = "#050608"          # near-black behind the waveform, as in Serato
SECTION_TINT = {"full": "#0f1219", "mid": "#0a0c11", "low": "#07080b"}
RULER = 44     # space for cue flags on top: two lanes, so flags close together don't cover each other
LANE = 20
FOOT = 18      # space for bar numbers at the bottom
GRAB = 7       # pixels either side of a cue line that pick it up
LOOP_COLOR = "#27AAE1"
ZOOM_STEP = 1.5
MIN_SPAN_BARS = 4         # zoomed all the way in: this many bars across the view
MIN_SPAN_S = 3.0
UNDO_DEPTH = 50


def _mix(lo, mi, hi, level):
    r = lo * LOW[0] + mi * MID[0] + hi * HIGH[0]
    g = lo * LOW[1] + mi * MID[1] + hi * HIGH[1]
    b = lo * LOW[2] + mi * MID[2] + hi * HIGH[2]
    k = 0.55 + 0.45 * level
    return "#%02x%02x%02x" % (min(255, int(r * k)), min(255, int(g * k)), min(255, int(b * k)))


def fmt(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


class WaveformView(tk.Canvas):
    def __init__(self, master, height=190, on_edit=None, cue_types=None, on_audition=None):
        register_fonts(master)
        super().__init__(master, height=height, bg=BG_DEEP, highlightthickness=0, bd=0, cursor="crosshair")
        self.result: dict | None = None
        self.on_edit = on_edit or (lambda: None)
        self.cue_types = cue_types or (lambda: {})
        self.on_audition = on_audition or (lambda t: None)
        self.message = ""
        self._drag = None          # the cue being dragged
        self._sel = None           # the cue the arrow keys move
        self._undo: dict = {}      # id(result) -> (result, [earlier states])
        self._before = None        # state when a drag started
        self._wave_img = None
        self._wave_key = None
        self._images: dict = {}
        self._resize_job = None
        self._view = (0.0, 1.0)    # the part of the track on screen, in seconds (start, end)
        self._pan = None           # (x, view) where a drag on empty space started
        self._view_job = None      # a redraw waiting for Tk to be idle
        self.bind("<Configure>", self._on_resize)
        self.bind("<Motion>", self._hover)
        self.bind("<Leave>", lambda e: self.delete("hover"))
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._dragging)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Double-Button-1>", self._add)
        self.bind("<Button-3>", self._menu)
        if sys.platform == "darwin":      # Tk counts a Mac's right button as the second
            self.bind("<Button-2>", self._menu)
            self.bind("<Control-Button-1>", self._menu)
        for key, bars in (("<Left>", -1), ("<Right>", 1)):
            self.bind(key, lambda e, d=bars: self._nudge(d, beats=bool(e.state & 0x0001)))
        self.bind("<Delete>", lambda e: self._sel and self._delete(self._sel))
        self.bind("<BackSpace>", lambda e: self._sel and self._delete(self._sel))
        self.bind("<Control-z>", lambda e: self.undo())
        self.bind("<Control-Z>", lambda e: self.undo())
        # zoom: mouse wheel (Windows/macOS) or buttons 4/5 (Linux); Shift + wheel scrolls
        self.bind("<MouseWheel>", lambda e: self._wheel(e, 1 if e.delta > 0 else -1))
        self.bind("<Button-4>", lambda e: self._wheel(e, 1))
        self.bind("<Button-5>", lambda e: self._wheel(e, -1))
        for key in ("<plus>", "<equal>", "<KP_Add>"):
            self.bind(key, lambda e: self.zoom(ZOOM_STEP))
        for key in ("<minus>", "<KP_Subtract>"):
            self.bind(key, lambda e: self.zoom(1 / ZOOM_STEP))
        self.bind("<Key-0>", lambda e: self.zoom_reset())
        self.bind("<Home>", lambda e: self.scroll_to(0.0))
        self.bind("<End>", lambda e: self.scroll_to(float("inf")))

    def _on_resize(self, _event):
        # redraw once the window has stopped changing size, not on every pixel of a drag
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(60, self.redraw)

    def show(self, result: dict | None, message: str = ""):
        new = result if result and result.get("ok") and result.get("waveform") else None
        if new is not self.result:
            self._sel = None
            if new is not None:
                self._view = (0.0, float(new["duration"]))    # each track opens zoomed out
        self.result = new
        self.message = message
        self.redraw()

    # ------------------------------------------------------------------------------------------------ geometry
    def _x(self, t: float) -> float:
        v0, v1 = self._view
        return (t - v0) / (v1 - v0) * self.winfo_width()

    def _t(self, x: float) -> float:
        v0, v1 = self._view
        return max(0.0, min(self.result["duration"], v0 + x / max(1, self.winfo_width()) * (v1 - v0)))

    # ------------------------------------------------------------------------------------------------ zoom
    @property
    def zoomed(self) -> bool:
        return bool(self.result) and self._view[1] - self._view[0] < self.result["duration"] - 1e-6

    def _min_span(self) -> float:
        bars = self.result.get("bars") or []
        bar = (bars[-1] - bars[0]) / (len(bars) - 1) if len(bars) > 1 else 2.0
        return max(MIN_SPAN_S, MIN_SPAN_BARS * bar)

    def _set_view(self, v0: float, span: float):
        dur = float(self.result["duration"])
        span = max(min(self._min_span(), dur), min(dur, span))
        v0 = max(0.0, min(dur - span, v0))
        if (v0, v0 + span) != self._view:
            self._view = (v0, v0 + span)
            # a burst of wheel clicks or drag events draws once, when Tk is idle, not once per event
            if self._view_job is None:
                self._view_job = self.after_idle(self._view_redraw)

    def _view_redraw(self):
        self._view_job = None
        self.redraw()

    def zoom(self, factor: float, at_x: float | None = None):
        """Zoom in (factor > 1) or out, keeping the time under at_x (default: the middle) where it is."""
        if not self.result:
            return "break"
        w = max(1, self.winfo_width())
        at_x = w / 2 if at_x is None else at_x
        v0, v1 = self._view
        t = v0 + at_x / w * (v1 - v0)
        span = (v1 - v0) / factor
        self._set_view(t - at_x / w * span, span)
        return "break"

    def zoom_reset(self):
        if self.result:
            self._set_view(0.0, float(self.result["duration"]))
        return "break"

    def scroll_to(self, t: float):
        """Puts t at the left edge (inf: the end of the track)."""
        if self.result:
            v0, v1 = self._view
            self._set_view(t, v1 - v0)
        return "break"

    def _show_time(self, t: float):
        """Scrolls just enough to bring t on screen, with a little room around it."""
        v0, v1 = self._view
        span = v1 - v0
        if not v0 + span * 0.05 <= t <= v1 - span * 0.05:
            self._set_view(t - span / 2, span)

    def _wheel(self, event, direction: int):
        if not self.result:
            return "break"
        if event.state & 0x0001:            # Shift: scroll sideways
            v0, v1 = self._view
            self._set_view(v0 - direction * (v1 - v0) * 0.15, v1 - v0)
        else:
            self.zoom(ZOOM_STEP if direction > 0 else 1 / ZOOM_STEP, event.x)
        self._hover(event)
        return "break"

    def _bar_of(self, t: float) -> int:
        # bars are rounded to the millisecond: a cue right on a bar line belongs to that bar
        return bisect.bisect_right(self.result.get("bars") or [], t + 1e-3)

    def _snap(self, t: float, beats: bool) -> float:
        bars = self.result.get("bars") or []
        if len(bars) < 2:
            return t
        if beats:
            beat = (bars[-1] - bars[0]) / (len(bars) - 1) / 4
            k = round((t - bars[0]) / beat)
            return max(0.0, bars[0] + k * beat)
        i = bisect.bisect_left(bars, t)
        # a SoundCloud grid has bars before 0:00: never snap a cue there
        near = [b for b in bars[max(0, i - 1):i + 1] if b >= 0]
        return min(near, key=lambda b: abs(b - t)) if near else t

    def _cue_at(self, x: float):
        if not self.result:
            return None
        best = None
        for c in self.result["cues"]:
            d = abs(self._x(c["time"]) - x)
            if d <= GRAB and (best is None or d < best[0]):
                best = (d, c)
        return best[1] if best else None

    # ------------------------------------------------------------------------------------------------ drawing
    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        if not self.result:
            self.create_text(w / 2, h / 2, text=self.message, fill=MUTED, font=FONT)
            return
        r = self.result
        top, bottom = RULER, h - FOOT

        # the result itself, not id(r): a removed track's id can be reused by the next track's result
        # pictures of the last few tracks are kept, so clicking back and forth doesn't redraw them
        # only whole-track pictures are kept (a zoomed view is quick to draw, and keeping every zoom step filled
        # the cache with pictures of ~1 MB each that were never shown again)
        whole = not self.zoomed
        key = (id(r), w, h)
        hit = self._images.pop(key, None) if whole else None
        if hit is None or hit[0] is not r:
            hit = (r, photo(self._render(r, w, bottom - top), self))
        if whole:
            self._images[key] = hit
            while len(self._images) > 12:
                self._images.pop(next(iter(self._images)))
        self._wave_img = hit[1]
        self.create_image(0, top, image=self._wave_img, anchor="nw")
        bars = r.get("bars") or []
        # bar numbers along the bottom, as often as they fit: every bar zoomed in, every 16 or 32 zoomed out
        v0, v1 = self._view
        bar_px = w * ((bars[-1] - bars[0]) / (len(bars) - 1)) / (v1 - v0) if len(bars) > 1 else w
        step = next((k for k in (1, 2, 4, 8, 16) if bar_px * k >= 44), 32)
        for i in range(0, len(bars), step):
            x = self._x(bars[i])
            if not -40 <= x <= w:
                continue
            self.create_line(x, bottom, x, bottom + 4, fill=FAINT)
            self.create_text(x + 4, bottom + 3, text=str(i + 1), anchor="nw", fill=MUTED if i % 32 == 0 else FAINT,
                             font=FONT_SMALL)
        if self.zoomed:
            self._draw_zoom_bar(w, h)
        self._draw_cues()

    def _draw_zoom_bar(self, w, h):
        """Where the view is in the whole track, as a thumb along the bottom edge, and the zoom level."""
        dur = float(self.result["duration"])
        v0, v1 = self._view
        self.create_rectangle(0, h - 3, w, h, fill="#1c2130", width=0)
        self.create_rectangle(v0 / dur * w, h - 3, max(v0 / dur * w + 6, v1 / dur * w), h, fill="#5b6b8c",
                              width=0)
        tid = self.create_text(w - 8, RULER + 6, anchor="ne", fill=MUTED, font=FONT_SMALL,
                               text=f"{dur / (v1 - v0):.1f}x  ·  0 resets")
        x0, y0, x1, y1 = self.bbox(tid)
        rid = self.create_rectangle(x0 - 5, y0 - 2, x1 + 5, y1 + 2, fill="#0b0d11", outline="", width=0)
        self.tag_lower(rid, tid)

    def _render(self, r: dict, w: int, h: int) -> np.ndarray:
        """The waveform as one picture: section shading, phrase lines and a three-band colored wave."""
        dur = r["duration"]
        v0, v1 = self._view
        span = v1 - v0

        def px(t: float) -> int:
            return int((t - v0) / span * w)

        img = np.empty((h, w, 3), np.uint8)       # uint8 all the way: a redraw while zooming stays a few ms
        img[:] = rgb(WAVE_BG)
        blocks = r.get("blocks") or []
        for i, (start, label) in enumerate(blocks):
            end = blocks[i + 1][0] if i + 1 < len(blocks) else dur
            a, b = px(start), px(end)
            img[:, max(0, min(w, a)):max(0, min(w, b))] = rgb(SECTION_TINT.get(label, WAVE_BG))
        # phrase lines where the phrases start (the analysis's 8-bar blocks; a track with a 4-bar lead-in has its
        # phrases on bars 5, 13, 21 ...), every 4th brighter
        bars = r.get("bars") or []
        # zoomed in: faint bar lines, and beat ticks when the beats are far enough apart
        if len(bars) > 1:
            bar_len = (bars[-1] - bars[0]) / (len(bars) - 1)
            bar_px = bar_len / span * w
            if bar_px >= 14:
                for b in bars:
                    x = px(b)
                    if 0 < x < w:
                        img[:, x] = rgb("#1d2230")
                        if bar_px >= 48:
                            for k in (1, 2, 3):
                                xb = px(b + k * bar_len / 4)
                                if 0 < xb < w:
                                    img[:6, xb] = img[-6:, xb] = rgb("#2a3040")
        lines = [start for start, _ in blocks] or [bars[i] for i in range(0, len(bars), 8)]
        for i, start in enumerate(lines):
            x = px(start)
            if 0 < x < w:
                img[:, x] = rgb("#323a4c" if i % 4 == 0 else "#232937")

        wf = r["waveform"]
        peak = np.asarray(wf["peak"], np.float32)
        bands = np.stack([np.asarray(wf[k], np.float32) for k in ("low", "mid", "high")], 1)
        n = len(peak)
        # the overview's columns that fall in each pixel of the view
        c0 = v0 / dur * n
        per_px = span / dur * n / w
        if per_px >= 1:
            # max of the peaks and mean of the band shares in each pixel
            lo_i = np.clip((c0 + np.arange(w) * per_px).astype(int), 0, n - 1)
            hi_i = np.clip((c0 + np.arange(1, w + 1) * per_px).astype(int), lo_i + 1, n)
            pk = np.maximum.reduceat(peak[:hi_i[-1]], lo_i)
            csum = np.concatenate([np.zeros((1, 3), np.float32), np.cumsum(bands, axis=0)])
            sh = (csum[hi_i] - csum[lo_i]) / (hi_i - lo_i)[:, None]
        else:
            # zoomed past the overview's resolution: interpolate between columns
            pos = c0 + (np.arange(w) + 0.5) * per_px - 0.5
            grid = np.arange(n)
            pk = np.interp(pos, grid, peak).astype(np.float32)
            sh = np.stack([np.interp(pos, grid, bands[:, k]) for k in range(3)], 1).astype(np.float32)
        # Serato-style spectrum colors: bass red, mids green, highs blue, mixed additively, so a kick with hats
        # reads orange-pink, a full mix near white, a pad green; the louder the column, the brighter
        mixed = sh * np.array([1.0, 0.9, 1.6], np.float32)               # highs carry less energy: lift them
        mixed /= np.maximum(mixed.max(1, keepdims=True), 1e-6)
        mixed = np.clip(mixed, 0, 1) ** 1.6                                 # keep the hues saturated
        color = mixed * 255.0 * (0.45 + 0.55 * np.sqrt(pk))[:, None]
        # Serato's colors are light, almost pastel, and the hits flash toward white
        white = (0.22 + 0.45 * pk ** 3)[:, None]
        color = (1 - white) * color + white * np.array(rgb(MIX_TINT), np.float32)

        mid = (h - 1) / 2
        half = h / 2 - 2
        y = np.abs(np.arange(h, dtype=np.float32) - mid)                   # distance from the centre line
        amp = pk * half
        inside = y[:, None] <= amp[None, :] + 0.5                           # solid, crisp edge
        col = np.clip(color + 0.5, 0, 255).astype(np.uint8)
        np.copyto(img, np.broadcast_to(col[None, :, :], img.shape), where=inside[..., None])
        return img

    def _draw_cues(self):
        self.delete("cue")
        h = self.winfo_height()
        for lp in self.result.get("loops") or []:
            x0, x1 = self._x(lp["time"]), self._x(lp["end"])
            y = h - FOOT - 7
            self.create_rectangle(x0, y, max(x0 + 2, x1), y + 5, fill=LOOP_COLOR, width=0, tags="cue")
            grid = self.result.get("bars") or []
            bar_len = (grid[-1] - grid[0]) / (len(grid) - 1) if len(grid) > 1 else 0
            bars = round((lp["end"] - lp["time"]) / bar_len) if bar_len else "?"
            self.create_text(x0 + 3, y - 1, text=f"{lp['name']} · {bars} bars", anchor="sw", fill=LOOP_COLOR,
                             font=FONT_SMALL, tags="cue")
        ends = []                  # where the last flag in each lane ends, so the next one can go below it
        for c in sorted(self.result["cues"], key=lambda c: c["time"]):
            x = self._x(c["time"])
            col = screen_color(c["color"])
            dragging = self._drag is c or self._sel is c
            tid = self.create_text(x + 7, 0, text=f"{c['pad'] + 1}   {c['name']}", anchor="w",
                                   fill=contrast_text(col), font=FONT_SMALL_BOLD, tags="cue")
            x0, _, x1, _ = self.bbox(tid)
            lane = next((i for i, end in enumerate(ends) if x > end + 3), None)
            if lane is None and len(ends) < 2:
                lane = len(ends)
                ends.append(0.0)
            elif lane is None:              # both lanes are taken here: use the one that frees up first
                lane = min(range(2), key=lambda i: ends[i])
            ends[lane] = x1 + 7
            top = 3 + lane * LANE
            self.coords(tid, x + 7, top + 8.5)
            if self._sel is c:
                halo = self.create_line(x, top, x, h - FOOT, fill="white", width=5, tags="cue")
                self.tag_lower(halo, tid)
            line = self.create_line(x, top, x, h - FOOT, fill=col, width=3 if dragging else 2, tags="cue")
            self.tag_lower(line, tid)
            # a tab with rounded right corners, hanging off the cue line
            r, x2, y2 = 4, x1 + 7, top + 17
            pts = [x - 1, top, x2 - r, top, x2, top, x2, top + r, x2, y2 - r, x2, y2, x2 - r, y2, x - 1, y2]
            rid = self.create_polygon(pts, smooth=True, splinesteps=6, fill=col, outline="", tags="cue")
            # a straight left edge: smooth=True rounds every corner, so a plain rectangle covers the left side
            lid = self.create_rectangle(x - 1, top, x + r + 2, y2, fill=col, width=0, tags="cue")
            self.tag_lower(lid, tid)
            self.tag_lower(rid, lid)
            self.tag_lower(line, rid)

    def _hover(self, event):
        self.delete("hover")
        if not self.result or self._drag:
            return
        w, h = self.winfo_width(), self.winfo_height()
        over = self._cue_at(event.x)
        self.configure(cursor="sb_h_double_arrow" if over else "crosshair")
        t = self._t(event.x)
        bar = self._bar_of(t)
        text = f"{fmt(t)}  ·  bar {bar}" if bar else fmt(t)
        if over:
            text = f"{over['name']}  ·  drag or ←/→ to move, right-click for more"
        self.create_line(event.x, RULER, event.x, h - FOOT, fill=TEXT, dash=(2, 3), tags="hover")
        anchor = "ne" if event.x > w - 220 else "nw"
        dx = -6 if anchor == "ne" else 6
        tid = self.create_text(event.x + dx, RULER + 6, text=text, anchor=anchor, fill=TEXT, font=FONT_SMALL,
                               tags="hover")
        x0, y0, x1, y1 = self.bbox(tid)
        rid = self.create_rectangle(x0 - 5, y0 - 3, x1 + 5, y1 + 3, fill="#0b0d11", outline="#3a4050", tags="hover")
        self.tag_lower(rid, tid)

    # ------------------------------------------------------------------------------------------------ editing
    def _set_time(self, c, t):
        c["time"] = round(t, 4)
        c["position_ms"] = int(round(t * 1000 + self.result.get("offset_ms", 0.0)))
        c["bar"] = self._bar_of(t)
        # the intro and outro loops start where their cue is
        for lp in self.result.get("loops") or []:
            if lp.get("kind") == c.get("kind"):
                self._move_loop(lp, t)

    def _move_loop(self, lp, t):
        off = self.result.get("offset_ms", 0.0)
        length = lp["end"] - lp["time"]
        lp["time"], lp["end"] = round(t, 4), round(min(self.result["duration"], t + length), 4)
        lp["bar"] = self._bar_of(t)
        lp["start_ms"] = int(round(lp["time"] * 1000 + off))
        lp["end_ms"] = int(round(lp["end"] * 1000 + off))

    def _renumber(self):
        for i, c in enumerate(sorted(self.result["cues"], key=lambda c: c["time"])):
            c["pad"] = i
        self._relabel()

    def _relabel(self):
        """Names follow the cues: Drop 1 / Drop 2 in time order, Bar 81 for a phrase cue on bar 81. A name the
        user typed stays."""
        types = self.cue_types()
        cues = sorted(self.result["cues"], key=lambda c: c["time"])
        counts: dict[str, int] = {}
        for c in cues:
            counts[c["kind"]] = counts.get(c["kind"], 0) + 1
        seen: dict[str, int] = {}
        for c in cues:
            kind = c["kind"]
            seen[kind] = seen.get(kind, 0) + 1
            if c.get("custom"):
                continue
            base = types.get(kind, {}).get("name", kind.title())
            if kind == "phrase":
                c["name"] = f"{base} {c['bar']}"
            else:
                c["name"] = f"{base} {seen[kind]}" if counts[kind] > 1 else base

    # ------------------------------------------------------------------------------------------------ undo
    def _state(self):
        return copy.deepcopy((self.result["cues"], self.result.get("loops")))

    def _push(self, state=None):
        r = self.result
        entry = self._undo.get(id(r))
        if entry is None or entry[0] is not r:
            entry = (r, [])
            self._undo[id(r)] = entry
            while len(self._undo) > 40:
                self._undo.pop(next(iter(self._undo)))
        entry[1].append(state if state is not None else self._state())
        del entry[1][:-UNDO_DEPTH]

    def undo(self):
        if not self.result:
            return "break"
        entry = self._undo.get(id(self.result))
        if not entry or entry[0] is not self.result or not entry[1]:
            self._flash("Nothing to undo.")
            return "break"
        cues, loops = entry[1].pop()
        self.result["cues"] = cues
        if loops is not None:
            self.result["loops"] = loops
        self._sel = None
        self._draw_cues()
        self.on_edit()
        return "break"

    def _nudge(self, step: int, beats: bool):
        c = self._sel
        if not self.result or c is None or c not in self.result["cues"]:
            return "break"
        bars = self.result.get("bars") or []
        if len(bars) < 2:
            return "break"
        if beats:
            beat = (bars[-1] - bars[0]) / (len(bars) - 1) / 4
            t = self._snap(c["time"] + step * beat, beats=True)
        else:
            i = bisect.bisect_left(bars, c["time"] - 1e-3)
            # on a bar line: one bar over; between bars: to the next bar line that way
            on = i < len(bars) and abs(bars[i] - c["time"]) < 1e-3
            j = i + step if on else (i if step > 0 else i - 1)
            if not 0 <= j < len(bars) or bars[j] < 0:     # bars before 0:00 aren't in the track
                return "break"
            t = bars[j]
        t = max(0.0, min(self.result["duration"], t))
        if t == c["time"]:
            return "break"
        self._push()
        self._set_time(c, t)
        self._renumber()
        if self.zoomed:
            self._show_time(t)
        self._draw_cues()
        self.on_edit()
        return "break"

    def _press(self, event):
        self._press_x = event.x
        self.focus_set()
        if not self.result:
            return
        self._drag = self._cue_at(event.x)
        self._sel = self._drag
        self._pan = None
        if self._drag:
            self._drag_from = self._drag["time"]
            self._before = self._state()
        elif self.zoomed:
            self._pan = (event.x, self._view)     # dragging empty space scrolls the zoomed view
        self._draw_cues()

    def _dragging(self, event):
        if self._pan is not None and not self._drag:
            x0, (v0, v1) = self._pan
            if abs(event.x - x0) >= 3:
                self.configure(cursor="fleur")
                self._set_view(v0 - (event.x - x0) / max(1, self.winfo_width()) * (v1 - v0), v1 - v0)
            return
        if not self._drag:
            return
        self.delete("hover")
        t = self._snap(self._t(event.x), beats=bool(event.state & 0x0001))
        self._set_time(self._drag, t)
        self._draw_cues()
        x = self._x(t)
        tid = self.create_text(x + 6, RULER + 6, anchor="nw", fill=TEXT, font=FONT_SMALL, tags="hover",
                               text=f"{fmt(t)}  ·  bar {self._drag['bar']}  (Shift = beats)")
        x0, y0, x1, y1 = self.bbox(tid)
        rid = self.create_rectangle(x0 - 5, y0 - 3, x1 + 5, y1 + 3, fill="#0b0d11", outline="#3a4050", tags="hover")
        self.tag_lower(rid, tid)

    def _release(self, event):
        if self._pan is not None:
            self._pan = None
            self.configure(cursor="crosshair")
        if not self._drag:
            if self.result and abs(event.x - getattr(self, "_press_x", -99)) < 3:
                self.on_audition(self._t(event.x))   # a click on the waveform plays from there
            return
        c = self._drag
        moved = c["time"] != self._drag_from
        if not moved:
            self._drag = None
            self._draw_cues()
            self.on_audition(c["time"])      # a click on a flag plays from the cue
            return
        self._drag = None
        if moved:
            self._push(self._before)
            self._renumber()
            self._draw_cues()
            self.on_edit()
        else:
            self._draw_cues()

    def _add(self, event, kind: str = "phrase", t: float | None = None):
        if not self.result or (t is None and self._cue_at(event.x)):
            return
        if len(self.result["cues"]) >= 8:
            self._flash("All 8 pads are used. Right-click a cue to delete one first.")
            return
        types = self.cue_types()
        if t is None:
            t = self._snap(self._t(event.x), beats=bool(event.state & 0x0001))
        self._push()
        cue = {"pad": 0, "kind": kind, "color": types.get(kind, {}).get("color", "00CCCC"), "name": ""}
        cue["time"] = round(t, 4)
        cue["position_ms"] = int(round(t * 1000 + self.result.get("offset_ms", 0.0)))
        cue["bar"] = self._bar_of(t)
        self.result["cues"].append(cue)
        self._sel = cue
        self._renumber()
        self._draw_cues()
        self.on_edit()

    def _menu_colors(self):
        return dict(tearoff=0, bg=PANEL, fg=TEXT, activebackground="#2b4370", activeforeground="white", bd=0)

    def _menu(self, event):
        if not self.result:
            return
        c = self._cue_at(event.x)
        if not c:
            # an empty spot: add a cue of any type on the nearest bar
            t = self._snap(self._t(event.x), beats=bool(event.state & 0x0001))
            m = tk.Menu(self, **self._menu_colors())
            m.add_command(label=f"Bar {self._bar_of(t)}  ·  {fmt(t)}", state="disabled")
            m.add_separator()
            add = tk.Menu(m, **self._menu_colors())
            for kind, ty in self.cue_types().items():
                add.add_command(label=ty["name"], command=lambda k=kind: self._add(None, k, t))
            full = len(self.result["cues"]) >= 8
            m.add_cascade(label="Add cue here" + ("  (all 8 pads used)" if full else ""), menu=add,
                          state="disabled" if full else "normal")
            m.add_command(label="Undo  (Ctrl+Z)", command=self.undo)
            m.tk_popup(event.x_root, event.y_root)
            return
        self._sel = c
        self._draw_cues()
        m = tk.Menu(self, **self._menu_colors())
        m.add_command(label=f"Pad {c['pad'] + 1}: {c['name']}", state="disabled")
        m.add_separator()
        m.add_command(label="Rename…", command=lambda: self._rename(c))
        types = m_types = tk.Menu(m, **self._menu_colors())
        for kind, t in self.cue_types().items():
            m_types.add_command(label=t["name"], command=lambda k=kind: self._retype(c, k))
        m.add_cascade(label="Change type", menu=types)
        m.add_command(label="Delete cue  (Del)", command=lambda: self._delete(c))
        m.add_separator()
        m.add_command(label="Undo  (Ctrl+Z)", command=self.undo)
        m.tk_popup(event.x_root, event.y_root)

    def _rename(self, c):
        name = simpledialog.askstring("Rename cue", "Name shown on the pad:", initialvalue=c["name"], parent=self)
        # no control characters: Serato's tag ends a name at a zero byte, and a tab or newline shows as a box
        name = "".join(ch for ch in (name or "") if ch.isprintable()).strip()
        if name:
            self._push()
            c["name"] = name[:30]
            c["custom"] = True
            self._draw_cues()
            self.on_edit()

    def _retype(self, c, kind):
        t = self.cue_types()[kind]
        self._push()
        c["kind"], c["color"] = kind, t["color"]
        c.pop("custom", None)
        self._relabel()
        self._draw_cues()
        self.on_edit()

    def _delete(self, c):
        if c not in self.result["cues"]:
            return "break"
        self._push()
        self._sel = None
        self.result["cues"].remove(c)
        self._renumber()
        self._draw_cues()
        self.on_edit()
        return "break"

    def set_playhead(self, t: float | None):
        self.delete("playhead")
        if t is None or not self.result:
            return
        v0, v1 = self._view
        if self.zoomed and self._drag is None and self._pan is None and not v0 <= t <= v1:
            self._set_view(t - (v1 - v0) * 0.1, v1 - v0)    # zoomed in: the view follows the playback
        x = self._x(t)
        self.create_line(x, RULER - 2, x, self.winfo_height() - FOOT, fill="white", width=2, tags="playhead")
        self.create_polygon(x - 6, RULER - 6, x + 6, RULER - 6, x, RULER + 2, fill="white", tags="playhead")

    def _flash(self, text):
        self.delete("hover")
        w = self.winfo_width()
        tid = self.create_text(w / 2, RULER + 14, text=text, fill=TEXT, font=FONT, tags="hover")
        x0, y0, x1, y1 = self.bbox(tid)
        rid = self.create_rectangle(x0 - 8, y0 - 4, x1 + 8, y1 + 4, fill="#0b0d11", outline="#3a4050", tags="hover")
        self.tag_lower(rid, tid)
