"""Audition: plays a few seconds of a track from a given point, to hear whether a cue lands right.

Uses Windows' own sound player (winsound), so nothing extra is bundled. Elsewhere playback is a no-op.
"""

from __future__ import annotations

import os
import tempfile
import threading
import time
import wave
from pathlib import Path

import av
import numpy as np

SR = 44100
LENGTH = 8.0      # seconds played
PREROLL = 0.0     # start right on the cue, as Serato does

try:
    import winsound
except ImportError:      # not Windows
    winsound = None


def available() -> bool:
    return winsound is not None


def _segment(path: str, start: float, length: float) -> np.ndarray:
    """Stereo int16 samples from `start` for `length` seconds, decoded at 44.1 kHz."""
    with av.open(path) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("the file has no audio")
        # analysis time 0 is the first decoded sample; an MP3's first frame is stamped ~25 ms in (FFmpeg skips the
        # encoder delay), so cue times are shifted onto the stream's own clock
        if stream.start_time is not None and stream.time_base:
            start += float(stream.start_time * stream.time_base)
        container.seek(max(0, int((start - 1.0) * av.time_base)), backward=True, any_frame=False)
        resampler = av.AudioResampler(format="s16", layout="stereo", rate=SR)
        chunks, got_from = [], None
        need = int(length * SR)
        have = 0
        for frame in container.decode(stream):
            if frame.time is None:
                continue
            for out in resampler.resample(frame):
                data = out.to_ndarray().reshape(-1, 2)
                t0 = out.time if out.time is not None else frame.time
                if got_from is None:
                    got_from = t0
                chunks.append(data)
                have += len(data)
            if got_from is not None and have >= need + int((start - got_from) * SR) + SR:
                break
    if not chunks:
        return np.zeros((0, 2), np.int16)
    audio = np.concatenate(chunks)
    skip = max(0, int(round((start - (got_from or 0.0)) * SR)))
    seg = audio[skip:skip + need]
    # short fades so it doesn't click
    fade = min(len(seg) // 4, int(0.004 * SR))
    if fade:
        ramp = np.linspace(0, 1, fade)[:, None]
        seg = seg.astype(np.float32)
        seg[:fade] *= ramp
        seg[-fade:] *= ramp[::-1]
        seg = seg.astype(np.int16)
    return seg


class Player:
    def __init__(self):
        self._dir = Path(tempfile.gettempdir())
        self._file = self._dir / f"queset-audition-{os.getpid()}.wav"
        self._token = 0
        self._lock = threading.Lock()       # one clip is written and started at a time
        self.playing_from: float | None = None
        self.started_at: float = 0.0
        self.length = LENGTH

    def play(self, path: str, start: float, on_start=None, on_error=None):
        """Decodes in the background, then plays; `on_start()` runs (in that thread) when the sound starts."""
        self._token += 1
        token = self._token
        self.stop(keep_token=True)

        def run():
            try:
                seg = _segment(path, max(0.0, start - PREROLL), LENGTH)
                if token != self._token:
                    return
                # clicking pads quickly: a newer clip may be written while an older one plays, so each clip gets
                # its own file (Windows can't rewrite a file that is playing), and the lock keeps the write and
                # the start of one clip together
                with self._lock:
                    if token != self._token:
                        return
                    clip = self._dir / f"queset-audition-{os.getpid()}-{token % 2}.wav"
                    if winsound is not None:
                        winsound.PlaySound(None, winsound.SND_PURGE)    # let go of the file before rewriting it
                    with wave.open(str(clip), "wb") as w:
                        w.setnchannels(2)
                        w.setsampwidth(2)
                        w.setframerate(SR)
                        w.writeframes(seg.tobytes())
                    self._file = clip
                    self.length = len(seg) / SR
                    if winsound is not None:
                        winsound.PlaySound(str(clip), winsound.SND_FILENAME | winsound.SND_ASYNC
                                           | winsound.SND_NODEFAULT)
                    self.playing_from, self.started_at = start, time.monotonic()
                if on_start:
                    on_start()
            except Exception as exc:  # a broken file shouldn't take the window down
                if on_error:
                    on_error(exc)

        threading.Thread(target=run, daemon=True).start()

    def position(self) -> float | None:
        """Where playback is now, in track seconds, or None when nothing plays."""
        if self.playing_from is None:
            return None
        elapsed = time.monotonic() - self.started_at
        if elapsed > self.length:
            self.playing_from = None
            return None
        return self.playing_from + elapsed

    def stop(self, keep_token: bool = False):
        if not keep_token:
            self._token += 1
        self.playing_from = None
        if winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except RuntimeError:
                pass

    def cleanup(self):
        """Stops and deletes the clips (called when QueSet closes, so the temp folder doesn't fill up)."""
        self.stop()
        for f in self._dir.glob(f"queset-audition-{os.getpid()}*.wav"):
            try:
                f.unlink()
            except OSError:
                pass
