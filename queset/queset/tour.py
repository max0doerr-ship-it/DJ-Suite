"""A short first-run tour: three cards that point at the parts of the window you need, one after the other."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .theme import ACCENT, BORDER, FAINT, FONT, FONT_H2, FONT_SMALL, MUTED, PANEL_HI, TEXT

CARD_W = 360


class Tour:
    def __init__(self, root: tk.Misc, steps: list[tuple[str, str, object]], on_done=None):
        """steps: (title, text, target widget or a function returning one)."""
        self.root, self.steps, self.on_done = root, steps, on_done
        self.i = 0
        self.edges = [tk.Frame(root, bg=ACCENT) for _ in range(4)]
        self.card = tk.Frame(root, bg=BORDER, padx=1, pady=1)
        inner = tk.Frame(self.card, bg=PANEL_HI, padx=18, pady=14)
        inner.pack(fill="both", expand=True)
        self.step_label = tk.Label(inner, bg=PANEL_HI, fg=ACCENT, font=FONT_SMALL, anchor="w")
        self.step_label.pack(fill="x")
        self.title = tk.Label(inner, bg=PANEL_HI, fg=TEXT, font=FONT_H2, anchor="w", justify="left")
        self.title.pack(fill="x", pady=(4, 6))
        self.text = tk.Label(inner, bg=PANEL_HI, fg=MUTED, font=FONT, anchor="w", justify="left",
                             wraplength=CARD_W - 40)
        self.text.pack(fill="x")
        bar = tk.Frame(inner, bg=PANEL_HI)
        bar.pack(fill="x", pady=(14, 0))
        self.next_btn = ttk.Button(bar, text="Next", style="Accent.TButton", command=self.next)
        self.next_btn.pack(side="right")
        self.back_btn = tk.Label(bar, text="Back", bg=PANEL_HI, fg=MUTED, font=FONT, cursor="hand2", padx=10)
        self.back_btn.bind("<Button-1>", lambda e: self.back())
        self.back_btn.pack(side="right", padx=6)
        skip = tk.Label(bar, text="Skip the tour", bg=PANEL_HI, fg=FAINT, font=FONT_SMALL, cursor="hand2")
        skip.pack(side="left")
        skip.bind("<Button-1>", lambda e: self.finish())
        self._geo = None
        self._show()
        self._follow()

    @property
    def active(self) -> bool:
        return self.card is not None

    def _target(self):
        t = self.steps[self.i][2]
        return t() if callable(t) else t

    def _show(self):
        title, text, _ = self.steps[self.i]
        n = len(self.steps)
        self.step_label.configure(text=f"STEP {self.i + 1} OF {n}")
        self.title.configure(text=title)
        self.text.configure(text=text)
        self.next_btn.configure(text="Done" if self.i == n - 1 else "Next")
        if self.i:
            self.back_btn.pack(side="right", padx=6)
        else:
            self.back_btn.pack_forget()
        self._place()

    def _place(self):
        if self.card is None:
            return
        try:
            self.root.update_idletasks()
            target = self._target()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            W, H = self.root.winfo_width(), self.root.winfo_height()
            x, y = target.winfo_rootx() - rx, target.winfo_rooty() - ry
            w, h = target.winfo_width(), target.winfo_height()
        except tk.TclError:
            return
        pad, t = 4, 2
        for f, (fx, fy, fw, fh) in zip(self.edges, (
                (x - pad, y - pad, w + 2 * pad, t), (x - pad, y + h + pad - t, w + 2 * pad, t),
                (x - pad, y - pad, t, h + 2 * pad), (x + w + pad - t, y - pad, t, h + 2 * pad))):
            f.place(x=fx, y=fy, width=fw, height=fh)
            f.lift()
        ch = self.card.winfo_reqheight()
        cx = max(12, min(x + w // 2 - CARD_W // 2, W - CARD_W - 12))
        below = y + h + pad + 10
        cy = below if below + ch < H - 8 else max(8, y - pad - 10 - ch)
        if cy + ch > y - pad and cy < y + h + pad:          # no room above or below: beside it, inside the window
            cy = max(8, min(y, H - ch - 8))
            cx = max(12, x - CARD_W - 16) if x > W // 2 else min(W - CARD_W - 12, x + w + 16)
        self.card.place(x=cx, y=cy, width=CARD_W)
        self.card.lift()

    def _follow(self):
        """Keeps the card next to its target when the window is moved, resized or maximized."""
        if self.card is None:
            return
        try:
            geo = (self.root.winfo_width(), self.root.winfo_height())
        except tk.TclError:
            return
        if geo != self._geo:
            self._geo = geo
            self._place()
        self.root.after(250, self._follow)

    def next(self):
        if self.i >= len(self.steps) - 1:
            self.finish()
            return
        self.i += 1
        self._show()

    def back(self):
        if self.i:
            self.i -= 1
            self._show()

    def finish(self):
        if self.card is None:
            return
        for f in self.edges:
            f.destroy()
        self.card.destroy()
        self.card = None
        if self.on_done:
            self.on_done()
