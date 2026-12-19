"""Beat grids with more than one tempo, as Serato DJ Pro 5 ("Lucid Beatgrids") makes them.

A grid is a list of markers, each a time and the tempo from there to the next marker. Before the first marker the
first tempo carries on backwards, after the last the last tempo carries on.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

STEADY_TOLERANCE = 0.002     # tempos within 0.2 % count as the same


@dataclass(frozen=True)
class TempoGrid:
    markers: tuple[tuple[float, float], ...]    # (time s, bpm), times strictly increasing

    def __post_init__(self):
        if not self.markers:
            raise ValueError("a beat grid needs at least one marker")
        times = [m[0] for m in self.markers]
        if any(b <= a for a, b in zip(times, times[1:])):
            raise ValueError("beat grid markers out of order")
        if any(not 20 <= m[1] <= 400 for m in self.markers):
            raise ValueError("beat grid tempo out of range")
        # beats counted from the first marker, at every marker
        beats = [0.0]
        for (t0, bpm), (t1, _) in zip(self.markers, self.markers[1:]):
            beats.append(beats[-1] + (t1 - t0) * bpm / 60.0)
        object.__setattr__(self, "_times", times)
        object.__setattr__(self, "_beats", beats)

    @classmethod
    def steady(cls, bpm: float, anchor: float) -> "TempoGrid":
        return cls(((float(anchor), float(bpm)),))

    @property
    def anchor(self) -> float:
        return self.markers[0][0]

    @property
    def is_steady(self) -> bool:
        bpms = [m[1] for m in self.markers]
        return max(bpms) - min(bpms) <= min(bpms) * STEADY_TOLERANCE

    def main_bpm(self, duration: float | None = None) -> float:
        """The tempo that covers most of the track."""
        if len(self.markers) == 1:
            return self.markers[0][1]
        end = duration if duration and duration > self.markers[-1][0] else self.markers[-1][0] + 60.0
        spans: dict[float, float] = {}
        for i, (t, bpm) in enumerate(self.markers):
            t1 = self.markers[i + 1][0] if i + 1 < len(self.markers) else end
            key = round(bpm, 2)
            spans[key] = spans.get(key, 0.0) + max(0.0, t1 - max(t, 0.0))
        return max(spans, key=spans.get)

    def beat_at(self, t):
        """Beats since the first marker at time t (fractional, negative before it)."""
        t = np.asarray(t, dtype=float)
        i = np.clip(np.searchsorted(self._times, t, side="right") - 1, 0, len(self._times) - 1)
        t0 = np.asarray(self._times)[i]
        b0 = np.asarray(self._beats)[i]
        bpm = np.asarray([m[1] for m in self.markers])[i]
        out = b0 + (t - t0) * bpm / 60.0
        return float(out) if out.ndim == 0 else out

    def time_at(self, beat):
        """The time of a (fractional) beat counted from the first marker."""
        beat = np.asarray(beat, dtype=float)
        i = np.clip(np.searchsorted(self._beats, beat, side="right") - 1, 0, len(self._beats) - 1)
        t0 = np.asarray(self._times)[i]
        b0 = np.asarray(self._beats)[i]
        bpm = np.asarray([m[1] for m in self.markers])[i]
        out = t0 + (beat - b0) * 60.0 / bpm
        return float(out) if out.ndim == 0 else out

    def nearest_beat(self, t: float) -> float:
        return self.time_at(round(self.beat_at(t)))

    def shifted(self, dt: float) -> "TempoGrid":
        return TempoGrid(tuple((t + dt, bpm) for t, bpm in self.markers))


def from_serato_beatgrid(markers: list[tuple[float, float | int]]) -> TempoGrid:
    """A grid from Serato's BeatGrid tag: (position s, beats to the next marker) ..., then (position s, bpm)."""
    if not markers:
        raise ValueError("empty beat grid")
    out = []
    for (p0, beats), (p1, _) in zip(markers, markers[1:]):
        if beats <= 0 or p1 <= p0:
            raise ValueError("bad beat grid marker")
        out.append((float(p0), 60.0 * beats / (p1 - p0)))
    out.append((float(markers[-1][0]), float(markers[-1][1])))
    return TempoGrid(tuple(out))

