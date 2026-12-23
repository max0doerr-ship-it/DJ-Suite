"""What the analysis processes run. Kept light (the heavy imports happen inside), so the window opens fast, and
with a small on-disk cache so a track analyzed once opens instantly the next time."""

from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
import zlib
from pathlib import Path

CACHE_VERSION = 2
CACHE_LIMIT = 2000          # files kept


def _cache_dir() -> Path:
    from .settings import app_dir
    d = app_dir() / "cache"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _key(path: str, sig: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    from . import __version__
    from .updater import BUILD
    # the build too: a new build can analyze differently without a new version number
    raw = f"{CACHE_VERSION}|{__version__}|{BUILD}|{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{st.st_mtime_ns}|{sig}"
    return hashlib.sha1(raw.encode("utf-8", "replace")).hexdigest()


def cached(path: str, sig: str) -> dict | None:
    key = _key(path, sig)
    if not key:
        return None
    f = _cache_dir() / (key + ".json.gz")
    try:
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            res = json.load(fh)
        res["path"] = path
    except (OSError, ValueError, EOFError, TypeError, zlib.error):    # missing, damaged, or cut short by a crash: analyze again
        return None
    try:
        os.utime(f)         # used: the cache keeps the tracks you open, not just the newest ones
    except OSError:
        pass
    return res


def _store(path: str, sig: str, res: dict) -> None:
    key = _key(path, sig)
    if not key or not res.get("ok"):
        return
    d = _cache_dir()
    try:
        tmp = d / f"{key}.{os.getpid()}.tmp"      # two processes on the same track never share a temp file
        with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=3) as fh:
            json.dump(res, fh, separators=(",", ":"))
        os.replace(tmp, d / (key + ".json.gz"))
    except OSError:
        return
    _prune(d)


_stores = 0


def _prune(d: Path, every: int = 50) -> None:
    """Keeps the newest CACHE_LIMIT files. Listing and dating 2000 files after every track was most of a cache
    write's time, so it runs once every `every` stores (and on the first one) in each process."""
    global _stores
    _stores += 1
    if _stores % every != 1 and every > 1:
        return
    try:
        dated = []
        for e in os.scandir(d):
            if e.name.endswith(".json.gz"):
                try:
                    dated.append((e.stat().st_mtime, e.path))
                except OSError:
                    pass
        dated.sort()
        for _, old in dated[:-CACHE_LIMIT]:
            try:
                os.unlink(old)
            except OSError:
                pass
        for e in os.scandir(d):         # leftovers of a write cut short (power cut, full disk)
            if e.name.endswith(".tmp"):
                try:
                    if e.stat().st_mtime < time.time() - 3600:
                        os.unlink(e.path)
                except OSError:
                    pass
    except OSError:
        pass


def restamp(path: str, sig: str, res: dict) -> None:
    """Caches `res` again after QueSet wrote the file's tags (which gives it a new date and size)."""
    def plain(v):
        if hasattr(v, "tolist"):        # the window keeps waveforms as numpy arrays
            return v.tolist()
        raise TypeError(type(v).__name__)
    try:
        clean = json.loads(json.dumps({k: v for k, v in res.items() if k != "_sig"}, default=plain))
    except (TypeError, ValueError):
        return
    _store(path, sig, clean)


def analyze(path: str, settings: dict) -> dict:
    sig = settings.get("_sig", "")
    hit = cached(path, sig)
    if hit is not None:
        return hit
    from .pipeline import analyze_file
    res = analyze_file(path, settings)
    _store(path, sig, res)
    return res


def init_process() -> None:
    """Analysis runs at lower priority, so the window (and Serato, if it's open) stay smooth."""
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)     # BELOW_NORMAL_PRIORITY_CLASS
        except Exception:
            pass
    else:
        try:
            os.nice(5)
        except OSError:
            pass


def warm() -> bool:
    """Load the analysis code in a worker ahead of time, so the first click on a track is quick."""
    from . import pipeline  # noqa: F401
    return True
