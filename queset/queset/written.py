"""Remembers which tracks QueSet has written cues to (and when), across sessions."""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_data: dict[str, float] | None = None


def _file() -> Path:
    from .settings import app_dir
    return app_dir() / "written.json"


def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _load() -> dict[str, float]:
    global _data
    if _data is None:
        try:
            _data = {k: float(v) for k, v in json.loads(_file().read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError, TypeError):    # damaged: start a new log
            _data = {}
    return _data


def _save() -> None:
    f = _file()
    tmp = f.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(_data), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass        # a full disk or a locked file: the log is a convenience, the write itself went through


def when(path) -> float | None:
    """Unix time of the last write to this track, or None."""
    with _lock:
        return _load().get(_key(path))


def mark(paths) -> None:
    now = time.time()
    with _lock:
        d = _load()
        for p in paths:
            d[_key(p)] = now
        _save()


def mark_at(items) -> None:
    """[(path, unix time)]: tracks found to carry QueSet's cues, with when the file was last changed."""
    with _lock:
        d = _load()
        for p, ts in items:
            d.setdefault(_key(p), float(ts))
        _save()


def forget(paths) -> None:
    with _lock:
        d = _load()
        for p in paths:
            d.pop(_key(p), None)
        _save()


def label(ts: float | None) -> str:
    if not ts:
        return ""
    t = time.localtime(ts)
    today = time.localtime()
    if t.tm_year == today.tm_year and t.tm_yday == today.tm_yday:
        return "today " + time.strftime("%H:%M", t)
    return time.strftime("%b %d", t).replace(" 0", " ")
