"""Finds Serato's data on disk and reads the library and what's playing.

Serato DJ Pro 3.x and earlier keep everything in a `_Serato_` folder in the user's
Music folder (the 'database V2' library file and History/Sessions/*.session files).
Tracks on an external drive are listed in a separate `_Serato_/database V2` at the root
of that drive, with paths relative to the drive.
Serato DJ Pro 4.x and 5.x moved to SQLite: `master.sqlite` in Serato/Library under the
app-data folder, with a `history_entry` table of loaded/played tracks and an `asset` table
of every track it knows, streams included ('streaming://soundcloud/<id>'). Serato 5 stops
writing History/Sessions, but still keeps 'database V2', the crates and Metadata/ up to date.
"""

from __future__ import annotations

import math
import os
import platform
import sqlite3
import struct
import threading
import time
import datetime as _dt
from pathlib import Path
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, Iterator
from urllib.parse import quote

from .matching import norm_path
from .serato_binary import read_database_v2, read_session
from .serato_meta import ET, read_tags as read_stream_metadata

# Streamed tracks have no file on disk. Serato names them '_<service id>.<ext>' in its
# history (TIDAL is '_54432030.tdl'); Serato 4 uses 'streaming://...' ids.
# The library ('database V2') lists streams Serato has seen without the underscore ('123.scd').
_STREAM_EXT = {".tdl": "TIDAL", ".scd": "SoundCloud", ".sc": "SoundCloud", ".bpt": "Beatport",
               ".bsrc": "Beatsource", ".apm": "Apple Music", ".spotify": "Spotify"}


def stream_service(path: str | None) -> str | None:
    """Which streaming service a track comes from, or None for a local file."""
    if not path:
        return None
    return _service(str(path))


# Asked for every library track and history entry on each refresh, with the same few
# thousand paths each time, so each path is worked out once.
@lru_cache(maxsize=65536)
def _service(p: str) -> str | None:
    low = p.lower()
    if low.startswith("streaming://") or "soundcloud" in low:
        return "SoundCloud" if "soundcloud" in low else "Streaming"
    name = p.replace("\\", "/").rsplit("/", 1)[-1]
    if "/" not in p.replace("\\", "/"):
        ext = Path(name).suffix.lower()
        if name.startswith("_"):
            return _STREAM_EXT.get(ext, "Streaming")
        return _STREAM_EXT.get(ext)
    return None


def stream_id(path: str | None) -> str:
    """'_123.scd' and '123.scd' -> '123', the name of Serato's analysis file for it."""
    return _stream_id(str(path or ""))


@lru_cache(maxsize=65536)
def _stream_id(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    return Path(name.lstrip("_")).stem


def to_bpm_text(v: str) -> bool:
    try:
        return float(v) > 0
    except ValueError:
        return False


def _has(t: dict, k: str) -> bool:
    v = t.get(k)
    return v not in (None, "", 0) and not (k == "bpm" and not to_bpm_text(str(v)))


def _identity(t: dict) -> tuple:
    return (
        (t.get("title") or "").strip().lower(),
        (t.get("artist") or "").strip().lower(),
    )


def _windows_music_dir() -> Path | None:
    """The Music folder Windows actually uses, which OneDrive or the user may have moved."""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as k:
            return Path(os.path.expandvars(winreg.QueryValueEx(k, "My Music")[0]))
    except (ImportError, OSError):
        return None


def legacy_dir_candidates() -> list[Path]:
    home = Path.home()
    dirs = []
    if platform.system() == "Windows":
        dirs.append(_windows_music_dir())
        for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            if os.environ.get(var):
                dirs.append(Path(os.environ[var]) / "Music")
    dirs.append(home / "Music")
    return [d / "_Serato_" for d in dirs if d]


def default_legacy_dir() -> Path:
    cands = legacy_dir_candidates()
    return next((d for d in cands if d.exists()), cands[-1])


def external_serato_dirs(main: Path) -> list[Path]:
    """`_Serato_` folders at the root of other drives (USB sticks, external disks)."""
    if platform.system() == "Windows":
        roots = [Path(f"{letter}:\\") for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ"]
    elif platform.system() == "Darwin":
        roots = [p for p in Path("/Volumes").glob("*") if p.is_dir()]
    else:
        roots = [p for p in Path("/media").glob("*/*") if p.is_dir()]
    found = []
    for root in roots:
        d = root / "_Serato_"
        try:
            if (d / "database V2").exists() and d.resolve() != main.resolve():
                found.append(d)
        except OSError:
            continue  # disconnected network drive, empty card reader, etc.
    return found


def default_v4_dirs() -> list[Path]:
    home = Path.home()
    if platform.system() == "Darwin":
        return [
            home / "Library" / "Application Support" / "Serato" / "Library",
            home / "Music" / "Serato" / "Library",
        ]
    if platform.system() == "Windows":
        return [
            Path(os.environ[v]) / "Serato" / "Library"
            for v in ("APPDATA", "LOCALAPPDATA")
            if os.environ.get(v)
        ]
    return [home / ".local" / "share" / "Serato" / "Library"]


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _at_rest(path: Path) -> bool:
    """No program has this database open. Serato's keeps its latest changes in a -wal file next to
    it, which goes when Serato closes. Opened the usual way without one, even a reader makes a new
    -wal and -shm in Serato's folder and leaves them there; "immutable" reads just the one file."""
    try:
        with open(path, "rb") as f:
            wal_mode = f.read(20)[18:] == b"\x02\x02"
        return wal_mode and not Path(f"{path}-wal").exists()
    except OSError:
        return False


@contextmanager
def _ro_connect(path: Path) -> Iterator[sqlite3.Connection]:
    """Read-only, and always closed, so Serato's database is never locked by us."""
    # Quoted: a # or ? in the folder's name would end the path there, and SQLite would make an
    # empty file at what's left of it.
    uri = f"file:{quote(path.as_posix(), safe='/:')}?mode=ro"
    if _at_rest(path):
        uri += "&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=2)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _values(row: sqlite3.Row) -> dict[str, Any]:
    """A row of Serato's database without its empty fields. A damaged one can hold raw bytes or
    infinity, and one such track kept every page from getting an answer."""
    out = {}
    for k in row.keys():
        v = row[k]
        if isinstance(v, bytes):
            v = v.decode("utf-8", "replace").replace("\0", "").strip()
        if v is None or v == "" or (isinstance(v, float) and not math.isfinite(v)):
            continue
        out[k] = v
    return out


def _stamp(when) -> float:
    """Seconds since 1970 for sorting. Windows can't turn a time within a day of 1970 into one
    (OSError), which a damaged or test database can hold; those sort first."""
    if not when:
        return 0.0
    try:
        return when.timestamp()
    except (OSError, OverflowError, ValueError):
        return 0.0


class SeratoSource:
    """Reads library + history from whichever Serato layout is present."""

    def __init__(
        self,
        legacy_dir: Path | None = None,
        v4_dir: Path | None = None,
        extra_dirs: list[Path] | None = None,
    ):
        self._find_main = legacy_dir is None  # neither folder is there before Serato's first start
        self._find_v4 = v4_dir is None
        self.legacy_dir = legacy_dir or default_legacy_dir()
        self._find_drives = extra_dirs is None  # look for plugged-in drives now and then
        self._drives_at = time.monotonic()
        self.extra_dirs = (
            extra_dirs if extra_dirs is not None else external_serato_dirs(self.legacy_dir)
        )
        self._session_cache: dict[Path, tuple[int, list[dict]]] = {}
        self._meta_cache: dict[Path, tuple[int, dict]] = {}
        self._meta_mark: tuple | None = None
        self._meta: dict[tuple[str, str], dict] = {}
        self._v4_cache: dict[str, tuple[tuple, Any]] = {}
        self.v4_dir = v4_dir
        self._look_for_serato()

    def _look_for_serato(self) -> None:
        """Serato makes its folders the first time it opens, which can be after Segue did."""
        if self._find_main and not self.legacy_dir.exists():
            self.legacy_dir = default_legacy_dir()
        if self._find_v4 and not self.v4_dir:
            self.v4_dir = next((d for d in default_v4_dirs() if (d / "master.sqlite").exists()), None)

    # -------------------------------------------------------------- info

    @property
    def master_db(self) -> Path | None:
        if self.v4_dir and (self.v4_dir / "master.sqlite").exists():
            return self.v4_dir / "master.sqlite"
        return None

    @property
    def sessions_dir(self) -> Path:
        return self.legacy_dir / "History" / "Sessions"

    def describe(self) -> dict[str, Any]:
        return {
            "serato4_db": str(self.master_db) if self.master_db else None,
            "legacy_dir": str(self.legacy_dir) if self.legacy_dir.exists() else None,
            "external_drives": [str(d) for d in self.extra_dirs],
        }

    def library_marker(self) -> tuple:
        """Changes when any library file changes, or a drive with Serato on it comes or goes."""
        self._look_for_serato()
        self._look_for_drives()
        marks = []
        for d in [self.legacy_dir, *self.extra_dirs]:
            f = d / "database V2"
            try:
                st = f.stat()
            except OSError:
                continue
            marks.append((str(f), st.st_mtime_ns, st.st_size))
        if marks and self.master_db:  # load_library reads files from there too
            marks.append((str(self.master_db), self._v4_newest_file()))
        return tuple(marks) or self.change_marker()

    def _v4_newest_file(self) -> int | None:
        """Goes up when Serato 4/5 adds a file to its own library. Streams don't count: loading one
        mustn't read the whole library again."""
        def read():
            with _ro_connect(self.master_db) as c:
                row = c.execute("SELECT id FROM asset WHERE portable_id NOT LIKE 'streaming://%'"
                                " ORDER BY id DESC LIMIT 1").fetchone()
            return row["id"] if row else None
        try:
            return self._v4_cached("newest file", read)
        except sqlite3.Error:  # busy, or Serato is still making it: the last answer
            hit = self._v4_cache.get("newest file")
            return hit[1] if hit else None

    DRIVES_EVERY = 30.0  # seconds between looks for a USB drive plugged in after Segue opened

    def _look_for_drives(self) -> None:
        """Pick up a drive plugged in after start. Done in the background, because a sleeping
        network drive can take seconds to answer and the panel waits on this."""
        if not self._find_drives or time.monotonic() - self._drives_at < self.DRIVES_EVERY:
            return
        self._drives_at = time.monotonic()

        def look():
            try:
                self.extra_dirs = external_serato_dirs(self.legacy_dir)
            except Exception as exc:
                print(f"Looking for drives: {exc}")

        threading.Thread(target=look, daemon=True).start()

    def change_marker(self) -> tuple:
        """Cheap value that changes when Serato writes new history."""
        marks: list = []
        if self.master_db:
            for suffix in ("", "-wal"):
                p = Path(str(self.master_db) + suffix)
                if p.exists():
                    st = p.stat()
                    marks.append((p.name, st.st_mtime_ns, st.st_size))
        s = self._latest_session_file()
        if s:
            try:
                st = s.stat()
                marks.append((s.name, st.st_mtime_ns, st.st_size))
            except OSError:
                pass
        # Serato saves a stream's analysis a moment after it's loaded, as a new file here.
        return tuple(marks) + self._metadata_mark()

    @property
    def metadata_dir(self) -> Path:
        return self.legacy_dir / "Metadata"

    def _metadata_mark(self) -> tuple:
        try:
            return tuple((d.name, d.stat().st_mtime_ns) for d in sorted(self.metadata_dir.iterdir()) if d.is_dir())
        except OSError:
            return ()

    def stream_metadata(self) -> dict[tuple[str, str], dict]:
        """{(service, id): analysis} for every stream Serato has analysed. Re-read only when
        a folder changed, and then only the files that changed."""
        mark = self._metadata_mark()
        if mark == self._meta_mark:
            return self._meta
        out: dict[tuple[str, str], dict] = {}
        for name, _ in mark:
            try:
                entries = list(os.scandir(self.metadata_dir / name))
            except OSError:
                continue
            for e in entries:
                if not e.name.endswith(".xml"):
                    continue
                p = Path(e.path)
                try:
                    m = e.stat().st_mtime_ns
                    cached = self._meta_cache.get(p)
                    if not cached or cached[0] != m:
                        cached = (m, read_stream_metadata(p))
                        self._meta_cache[p] = cached
                except Exception:  # one odd file (a strange encoding, say) mustn't stop the rest
                    continue
                out[(name.lower(), p.stem)] = cached[1]
        self._meta, self._meta_mark = out, mark
        return out

    # -------------------------------------------------------------- library

    def load_library(self) -> list[dict[str, Any]]:
        tracks: list[dict[str, Any]] = []
        db_v2 = self.legacy_dir / "database V2"
        if db_v2.exists():
            tracks = read_database_v2(db_v2)
        for d in list(self.extra_dirs):
            # Paths in an external drive's database are relative to that drive's root.
            try:
                found = read_database_v2(d / "database V2")
            except OSError:  # the drive was unplugged
                continue
            for t in found:
                t["path"] = str(d.parent / t["path"])
                tracks.append(t)
        if not tracks and self.master_db:
            tracks = self._library_from_v4()
        elif self.v4_live():
            # Serato 5 keeps 'database V2' for the computer's own drive, but a drive it
            # manages with its own database may only be listed in master.sqlite.
            have = {norm_path(t.get("path")) for t in tracks}
            try:
                extra = [t for t in self._v4_assets(streams=False) if norm_path(t["path"]) not in have]
            except sqlite3.Error:
                extra = []
            tracks.extend(extra)
        return tracks

    def local_file(self, path: str | None) -> Path | None:
        """The file on disk for a library path, or None (streams, missing files).

        The main database stores paths without a drive letter ("Users/max/Music/x.mp3"), relative
        to the drive the `_Serato_` folder is on; external drives' paths are already resolved."""
        if not path or stream_service(path):
            return None
        p = Path(path)
        if not p.is_absolute():
            p = Path(self.legacy_dir.anchor or "/") / path
        return p if p.is_file() else None

    def _library_from_v4(self) -> list[dict[str, Any]]:
        """Serato 4 library tables aren't publicly documented, so this reads the
        `asset` table defensively from whatever columns it actually has, in master.sqlite
        and in each connected root/location database."""
        dbs = [self.master_db]
        try:
            with _ro_connect(self.master_db) as c:
                for row in c.execute("SELECT database_uri FROM location_connections"):
                    uri = row["database_uri"]
                    if uri:
                        p = Path(uri.replace("file://", ""))
                        if p.exists() and p not in dbs:
                            dbs.append(p)
        except sqlite3.Error:
            pass
        wanted = {
            "path": ("portable_id", "file_name", "path"),
            "title": ("name", "title"),
            "artist": ("artist",),
            "genre": ("genre",),
            "bpm": ("bpm",),
            "key": ("key",),
            "comment": ("comment", "comments"),
            "grouping": ("grouping",),
        }
        out: list[dict[str, Any]] = []
        for db in dbs:
            try:
                with _ro_connect(db) as c:
                    cols = {r["name"] for r in c.execute("PRAGMA table_info(asset)")}
                    select = {
                        k: next((n for n in names if n in cols), None) for k, names in wanted.items()
                    }
                    pick = {k: v for k, v in select.items() if v}
                    if "title" not in pick and "path" not in pick:
                        continue
                    sql = "SELECT " + ", ".join(f'"{v}" AS "{k}"' for k, v in pick.items())
                    out.extend(_values(r) for r in c.execute(sql + " FROM asset"))
            except sqlite3.Error:
                continue
        return out

    # -------------------------------------------------------------- history

    def _session_files(self) -> list[tuple[int, str]]:
        """(mtime in ns, file) for every saved session. One directory listing: on Windows it
        carries each file's times, so a long history costs no extra disk calls, which matters
        because this runs every 2 seconds while the panel is open."""
        out = []
        try:
            with os.scandir(self.sessions_dir) as it:
                for e in it:
                    if not e.name.endswith(".session"):
                        continue
                    try:
                        if e.is_file():
                            out.append((e.stat().st_mtime_ns, e.path))  # a Path only for those used
                    except OSError:  # removed while we looked
                        continue
        except OSError:  # no history folder (yet)
            return []
        return out

    def _latest_session_file(self) -> Path | None:
        files = self._session_files()
        return Path(max(files, key=lambda x: x[0])[1]) if files else None

    def session_history(self) -> list[dict[str, Any]]:
        """Entries in the current session, oldest first.

        Serato 4's database wins only when it's newer than the Serato 3 history, so a
        master.sqlite left over from trying Serato 4 doesn't hide what Serato 3 is playing.
        If the session file can't be read right now (Serato is writing it), the last good
        read is used."""
        f = self._latest_session_file()
        if self.v4_live(f):
            try:
                return self._history_v4()
            except sqlite3.Error:
                pass
        if not f:
            return []
        try:
            m = f.stat().st_mtime_ns
            cached = self._session_cache.get(f)
            if not cached or cached[0] != m:
                cached = (m, read_session(f))
                self._session_cache[f] = cached
            return cached[1]
        except (OSError, ValueError, UnicodeDecodeError, struct.error, OverflowError):
            cached = self._session_cache.get(f)
            return cached[1] if cached else []

    def v4_live(self, latest_session: Path | None = None) -> bool:
        """Serato 4 or 5 is the one in use: its database is newer than the Serato 3 history.
        Serato 5 writes no session files, so after an update this is true from the first load."""
        if not self.master_db:
            return False
        f = latest_session if latest_session is not None else self._latest_session_file()
        return not f or self._v4_mtime() >= _mtime(f)

    def _v4_mtime(self) -> float:
        return max(_mtime(self.master_db), _mtime(Path(str(self.master_db) + "-wal")))

    def _v4_mark(self) -> tuple:
        out = []
        for suffix in ("", "-wal"):
            try:
                st = Path(str(self.master_db) + suffix).stat()
                out.append((st.st_mtime_ns, st.st_size))
            except OSError:
                out.append(None)
        return tuple(out)

    def _v4_cached(self, name: str, make):
        """make(), read again from master.sqlite only after Serato has written to it."""
        mark = self._v4_mark()
        hit = self._v4_cache.get(name)
        if hit and hit[0] == mark:
            return hit[1]
        value = make()
        self._v4_cache[name] = (mark, value)
        return value

    def _v4_roots(self, c: sqlite3.Connection) -> dict[int, str]:
        """{location id: folder its paths start from} for drives Serato 5 keeps their own
        database on ('D:/_Serato_/Library/location.sqlite' -> 'D:/'). The computer's own drive
        isn't listed: its paths have no drive letter, like in 'database V2'."""
        roots: dict[int, str] = {}
        try:
            for r in c.execute("SELECT location_id, database_uri FROM location_connections"):
                uri = (r["database_uri"] or "").replace("file://", "").replace("\\", "/")
                parts = uri.split("/")
                low = [x.lower() for x in parts]
                if "_serato_" in low:
                    i = low.index("_serato_")
                    roots[r["location_id"]] = "/".join(parts[:i]) + "/"
        except sqlite3.Error:
            pass
        return roots

    @staticmethod
    def _v4_path(portable_id: str | None, location_id: Any, roots: dict[int, str]) -> str:
        p = portable_id or ""
        if p and not p.lower().startswith("streaming://") and location_id in roots:
            return str(Path(roots[location_id]) / p)
        return p

    @staticmethod
    def _v4_time(v: Any) -> _dt.datetime | None:
        try:
            return _dt.datetime.fromtimestamp(int(v)) if v is not None and int(v) > 0 else None
        except (OverflowError, OSError, ValueError, TypeError):
            return None

    def _v4_entries(self, current_only: bool) -> list[tuple[int, list[dict[str, Any]]]]:
        """[(session id, entries oldest first)] from master.sqlite, in the same shape as a
        session file's entries. current_only: just the latest session. Otherwise only
        sessions Serato 4/5 itself played: Serato 4 also copies older Serato 3 history in,
        without an app version, and those plays are already read from the session files."""
        with _ro_connect(self.master_db) as c:
            cols = {r["name"] for r in c.execute("PRAGMA table_info(history_entry)")}
            roots = self._v4_roots(c)
            want = {
                "portable_id": "portable_id", "file_name": "file_name", "title": "name",
                "artist": "artist", "album": "album", "genre": "genre", "bpm": "bpm", "key": "key",
                "comment": "comments", "grouping": "grouping", "deck": "deck", "played": "played",
                "start_time": "start_time", "end_time": "end_time", "location_id": "location_id",
                "session_id": "session_id", "app_version": "app_version",
            }
            sel = ", ".join(f'h."{col}" AS "{k}"' for k, col in want.items() if col in cols)
            if current_only:
                where = "h.session_id = (SELECT id FROM history_session ORDER BY start_time DESC, id DESC LIMIT 1)"
            elif "app_version" in cols:
                where = "h.session_id IN (SELECT session_id FROM history_entry WHERE app_version != '')"
            else:
                where = "1"
            rows = c.execute(f"SELECT {sel} FROM history_entry h WHERE {where} ORDER BY h.start_time, h.id").fetchall()
        sessions: dict[int, list[dict]] = {}
        for r in rows:
            e = _values(r)
            path = self._v4_path(e.pop("portable_id", None) or e.get("file_name"), e.pop("location_id", None), roots)
            if path:
                e["path"] = path
            for k in ("start_time", "end_time"):
                e[k] = self._v4_time(e.get(k))
                if e[k] is None:
                    del e[k]
            e["played"] = bool(e.get("played"))
            if "deck" in e:
                e["deck"] = str(e["deck"])
            e.pop("app_version", None)
            sessions.setdefault(e.pop("session_id", 0), []).append(e)
        return list(sessions.items())

    def _history_v4(self) -> list[dict[str, Any]]:
        found = self._v4_cached("current", lambda: self._v4_entries(current_only=True))
        return [dict(e) for e in found[-1][1]] if found else []

    def _v4_sessions(self) -> list[tuple[int, list[dict[str, Any]]]]:
        if not self.master_db:
            return []
        try:
            return self._v4_cached("sessions", lambda: self._v4_entries(current_only=False))
        except sqlite3.Error:
            hit = self._v4_cache.get("sessions")
            return hit[1] if hit else []

    def _v4_assets(self, streams: bool) -> list[dict[str, Any]]:
        """Tracks in Serato 4/5's own library. streams: the streams it has analysed (its
        SoundCloud library and anything loaded), which 'database V2' no longer lists.
        Otherwise: files, with paths like 'database V2' gives them."""
        def read():
            with _ro_connect(self.master_db) as c:
                cols = {r["name"] for r in c.execute("PRAGMA table_info(asset)")}
                if "portable_id" not in cols:
                    return []
                roots = self._v4_roots(c)
                want = {"title": "name", "artist": "artist", "album": "album", "genre": "genre",
                        "bpm": "bpm", "key": "key", "comment": "comments", "grouping": "grouping",
                        "location_id": "location_id", "portable_id": "portable_id"}
                sel = ", ".join(f'"{col}" AS "{k}"' for k, col in want.items() if col in cols)
                like = "LIKE" if streams else "NOT LIKE"
                missing = " AND is_missing = 0" if "is_missing" in cols and not streams else ""
                rows = c.execute(f"SELECT {sel} FROM asset WHERE portable_id {like} 'streaming://%'{missing}").fetchall()
            out = []
            for r in rows:
                t = _values(r)
                t["path"] = self._v4_path(t.pop("portable_id", ""), t.pop("location_id", None), roots)
                if t["path"]:
                    out.append(t)
            return out
        return self._v4_cached("streams" if streams else "files", read)

    def v4_streams(self) -> list[dict[str, Any]]:
        if not self.master_db:
            return []
        try:
            return self._v4_assets(streams=True)
        except sqlite3.Error:
            hit = self._v4_cache.get("streams")
            return hit[1] if hit else []

    def history_sessions(self) -> list[list[dict[str, Any]]]:
        """Every saved session (one per Serato run), oldest first. Files are cached by mtime."""
        return [entries for _, entries in self.history_session_files()]

    def history_session_files(self) -> list[tuple[Path, list[dict[str, Any]]]]:
        """Like history_sessions, with the file each session came from. Sessions Serato 4/5
        keeps in master.sqlite come back as 'serato-<id>.session', which isn't a real file."""
        timed: list[tuple[float, Path, list[dict]]] = []
        listed = [(m, Path(f)) for m, f in sorted(self._session_files(), key=lambda x: x[0])]
        live = {f for _, f in listed}
        for f in [f for f in self._session_cache if f not in live]:  # deleted sets: free them
            del self._session_cache[f]
        for m, f in listed:
            cached = self._session_cache.get(f)
            if not cached or cached[0] != m:
                try:
                    cached = (m, read_session(f))
                except (OSError, ValueError, UnicodeDecodeError, struct.error, OverflowError):
                    continue
                self._session_cache[f] = cached
            timed.append((m / 1e9, f, cached[1]))
        for sid, entries in self._v4_sessions():
            last = max((e.get("end_time") or e.get("start_time") for e in entries
                        if e.get("end_time") or e.get("start_time")), default=None)
            timed.append((_stamp(last), Path(f"serato-{sid}.session"), entries))
        timed.sort(key=lambda x: x[0])
        return [(f, entries) for _, f, entries in timed]

    def all_history(self) -> list[dict[str, Any]]:
        return [e for session in self.history_sessions() for e in session]

    def streamed_catalog(self, library_streams: list[dict] = ()) -> list[dict[str, Any]]:
        """Streamed tracks (SoundCloud, TIDAL, ...) you've loaded in Serato before.

        The history logs each load. The same stream is often logged twice, first before
        Serato has analysed it (no BPM or key) and again after, so known values are merged,
        and Serato's own analysis file for the stream (Metadata/<service>/<id>.xml) fills in
        what the history left out. 'database V2' also lists streams Serato has only shown in
        a search: those count only once Serato has analysed them."""
        by_id: dict[tuple, dict] = {}
        meta = self.stream_metadata()
        fields = ("path", "title", "artist", "album", "genre", "bpm", "key", "comment", "grouping")

        def add(e: dict, service: str, from_history: bool) -> None:
            ident = _identity(e) if e.get("title") else (stream_id(e.get("path")),)
            t = by_id.get(ident)
            if t is None:
                if not from_history and not (_has(e, "bpm") or _has(e, "key")):
                    return  # never loaded, never analysed: nothing to match on
                t = by_id[ident] = {"stream": service}
            for k in fields:
                if _has(e, k) and (from_history or not _has(t, k)):
                    t[k] = e[k]

        for e in self.all_history():
            service = stream_service(e.get("path"))
            if service:
                md = meta.get((service.lower(), stream_id(e.get("path"))))
                add({**md, **{k: v for k, v in e.items() if _has(e, k)}} if md else e, service, True)
        for e in [*library_streams, *self.v4_streams()]:
            service = stream_service(e.get("path"))
            md = meta.get(((service or "").lower(), stream_id(e.get("path"))))
            add({**e, **md} if md else e, service or "Streaming", False)
        return [t for t in by_id.values() if t.get("title")]

    def fill_missing(self, track: dict, known: list[dict]) -> dict:
        """A stream that's just been loaded often has no BPM or key yet. Borrow them from an
        earlier play of the same track if there is one."""
        if not track or (track.get("bpm") and track.get("key")):
            return track
        ident = _identity(track)
        for k in known:
            if (track.get("path") and k.get("path") == track.get("path")) or (
                ident[0] and _identity(k) == ident
            ):
                merged = dict(track)
                for f in ("bpm", "key", "genre", "comment", "grouping"):
                    if not merged.get(f) and k.get(f):
                        merged[f] = k[f]
                return merged
        return track

    def now_playing(self, catalog: list[dict] | None = None) -> tuple[dict | None, dict[str, dict], list[dict]]:
        """Returns (last track loaded onto any deck, latest track per deck, played this session).

        Serato logs a track in the session as soon as it's loaded onto a deck, and marks it
        played later, so the newest entry is the track the DJ just dragged in. Pass the
        streamed catalog when it's already been read, so it isn't read twice."""
        hist = self.session_history()
        known = [] if not any(stream_service(e.get("path")) for e in hist) else (
            catalog if catalog is not None else self.streamed_catalog())
        hist = [dict(self.fill_missing(e, known), stream=stream_service(e.get("path"))) for e in hist]
        played = [e for e in hist if e.get("played")] or hist
        decks: dict[str, dict] = {}
        for e in hist:
            decks[str(e.get("deck") or "?")] = e
        return (hist[-1] if hist else None), decks, played
