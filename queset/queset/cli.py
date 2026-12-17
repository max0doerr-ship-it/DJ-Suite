"""Command-line mode: QueSet --cli [--write] FILE_OR_FOLDER ..."""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from . import serato, settings as settings_mod
from .audio import SUPPORTED_EXTENSIONS
from .pipeline import analyze_file


def _collect(items):
    for item in items:
        p = Path(item)
        if p.is_dir():
            for dirpath, _, names in os.walk(p):
                for n in sorted(names):
                    if Path(n).suffix.lower() in SUPPORTED_EXTENSIONS and not n.startswith("._"):
                        yield Path(dirpath) / n
        elif p.suffix.lower() in SUPPORTED_EXTENSIONS:
            yield p


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="QueSet --cli")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--write", action="store_true", help="write the cues (default: only print them)")
    args = ap.parse_args(argv)
    cfg = settings_mod.load()
    files = list(_collect(args.paths))
    backup = serato.BackupLog(settings_mod.app_dir() / "backups") if args.write else None
    failed = 0
    with ProcessPoolExecutor(max_workers=max(1, min(6, (os.cpu_count() or 2) - 1))) as pool:
        for res in pool.map(analyze_file, [str(f) for f in files], [cfg] * len(files)):
            print(f"\n{res['path']}")
            if not res["ok"]:
                failed += 1
                print("  error:", res["error"])
                continue
            print(f"  {res['bpm']:.2f} BPM")
            for c in res["cues"]:
                s = c["position_ms"] / 1000
                print(f"  pad {c['pad'] + 1}  {int(s // 60)}:{s % 60:06.3f}  bar {c['bar']:<4} {c['name']}")
            if args.write:
                cues = [serato.Cue(c["pad"], c["position_ms"], c["color"], c["name"]) for c in res["cues"]]
                try:
                    backup.add(Path(res["path"]), serato.write_cues(res["path"], cues))
                except Exception as exc:     # a read-only or locked file: report it, go on with the rest
                    failed += 1
                    print(f"  write failed: {type(exc).__name__}: {exc}")
                    continue
                print("  written")
    return 1 if failed else 0
