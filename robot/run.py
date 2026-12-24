"""Runs the robot DJ on this computer. Meant for GitHub's Windows machines (the "robot" job in
.github/workflows/tests.yml): it takes over the mouse and keyboard and deletes Serato's library and
Setwing's data between scenarios, so it refuses to run anywhere else.

    python robot/run.py --setup Setwing-Dev-Setup.exe [--last-release last\\Setwing-Dev-Setup.exe]
                        [--older 0.5.4\\DJ-Suite-Setup.exe] [--oldest 0.4.1\\DJ-Suite-Setup.exe] [--report folder] [scenario ...]

Exit code 0: every scenario passed. The report is <folder>/index.html, with a picture per step."""

from __future__ import annotations

import argparse
import base64
import html
import os
import re
import sys
import time
import traceback
from pathlib import Path


class Report:
    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.scenarios: list[dict] = []

    def begin(self, name: str, about: str) -> None:
        print(f"\n== {name}: {about}", flush=True)
        self.scenarios.append({"name": name, "about": about, "steps": [], "error": ""})

    def step(self, what: str, seconds: float, error: BaseException | None = None) -> None:
        now = self.scenarios[-1]
        why = "" if error is None else str(error) or repr(error)
        picture = f"{now['name']}-{len(now['steps']) + 1}.jpg"
        if not self.picture(self.folder / picture, log=bool(error)):
            picture = ""
        now["steps"].append({"what": what, "seconds": seconds, "why": why, "picture": picture})
        now["error"] = now["error"] or (f"{what}: {why}" if error else "")
        print(f"{'FAIL' if error else 'ok  '} {what} ({seconds:.1f} s){': ' + why if why else ''}", flush=True)

    def broke(self, why: str) -> None:
        now = self.scenarios[-1]
        if not now["error"]:
            now["error"] = why
            print(f"FAIL {why}", flush=True)

    @staticmethod
    def picture(file: Path, log: bool) -> bool:
        from PIL import ImageGrab
        try:
            im = ImageGrab.grab().convert("RGB")
        except OSError:
            return False
        im.thumbnail((1280, 1280))
        im.save(file, "JPEG", quality=70)
        if log and os.environ.get("ROBOT_SHOTS_TO_LOG"):  # for agents that can't download the report
            print(f"JPG-BASE64 {file.name} {base64.b64encode(file.read_bytes()).decode()}", flush=True)
        return True

    def failed(self) -> list[dict]:
        return [s for s in self.scenarios if s["error"]]

    def save(self, title: str) -> None:
        e = html.escape
        body = [f"<h1>{e(title)}</h1><p>{len(self.scenarios) - len(self.failed())} of {len(self.scenarios)} scenarios passed.</p>"]
        summary = [f"### {title}", "", "| Scenario | Result |", "| --- | --- |"]
        for s in self.scenarios:
            bad = s["error"]
            name = s["name"].replace("_", " ").capitalize()
            summary.append(f"| {name} | {'❌ ' + ' '.join(bad.split())[:300].replace('|', '/') if bad else '✅ passed'} |")
            body.append(f"<details{' open' if bad else ''}><summary class={'bad' if bad else 'ok'}>{e(name)}</summary><p>{e(s['about'])}</p>")
            if bad:
                body.append(f"<p class=bad>{e(bad)}</p>")
            for st in s["steps"]:
                img = f"<a href='{st['picture']}'><img loading=lazy src='{st['picture']}' alt=''></a>" if st["picture"] else ""
                body.append(f"<figure>{img}<figcaption class={'bad' if st['why'] else 'ok'}>{e(st['what'])}"
                            f" <small>{st['seconds']:.1f} s</small></figcaption></figure>")
            body.append("</details>")
        (self.folder / "index.html").write_text(
            "<!DOCTYPE html><meta charset=utf-8><title>" + e(title) + "</title><style>"
            "body{font:15px/1.5 'Segoe UI',system-ui,sans-serif;background:#0b0b0e;color:#e8e8ee;max-width:1100px;margin:32px auto;padding:0 20px}"
            "summary{font-size:18px;font-weight:600;cursor:pointer;margin:18px 0 6px}img{width:100%;border-radius:8px}"
            "figure{display:inline-block;width:47%;margin:1%;vertical-align:top}.ok::before{content:'✓ ';color:#3ddc84}"
            ".bad{color:#ff6b81}.bad::before{content:'✗ '}small{color:#8a8a99}</style>" + "\n".join(body), encoding="utf-8")
        if os.environ.get("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
                f.write("\n".join(summary) + "\n")


# A page that closed while its part was still answering it: that's how closing the window looks
HARMLESS = ("ConnectionAbortedError", "ConnectionResetError", "BrokenPipeError")


def crashes() -> list[str]:
    """Errors Setwing's parts wrote to their logs while the robot used them."""
    from dj import BUILDS, ROAMING
    out = []
    for folder in (ROAMING / "QueSet", *(f for b in BUILDS for f in (b.data, b.folder / "fxbox", b.folder / "segue"))):
        for f in folder.rglob("*.log") if folder.exists() else []:
            text = f.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"Traceback \(most recent call last\):\n(?:[ \t].*\n|\n(?=[ \t]))*(.*)", text):
                if not m[1].startswith(HARMLESS):
                    out.append(f"{f.name}: {m[0][-1500:]}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", type=Path, required=True)
    ap.add_argument("--last-release", type=Path, help="this build's last release")
    ap.add_argument("--older", type=Path, help="0.5.4's setup, the last one of the plain DJ Suite")
    ap.add_argument("--oldest", type=Path, help="0.4.1's setup, the first one there was")
    ap.add_argument("--report", type=Path, default=Path("robot-report"))
    ap.add_argument("--title", default="Robot DJ")
    ap.add_argument("scenario", nargs="*")
    a = ap.parse_args()
    if os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true":
        print("The robot DJ deletes Serato's library and Setwing's data between scenarios: it only runs on GitHub's machines.")
        return 2
    from dj import CLEAN, DJ, Build, install, mirror
    from scenarios import ALL, fits
    wrong = set(a.scenario) - set(ALL)
    if wrong:
        ap.error(f"no scenario {', '.join(wrong)}; there are {', '.join(ALL)}")

    report = Report(a.report)
    dj = DJ(report, Build.of(a.setup))
    install(a.setup)
    mirror(dj.build.folder, CLEAN)
    for name, play in ALL.items():
        if (a.scenario and name not in a.scenario) or not fits(name, dj.tested, a):
            continue
        report.begin(name, (play.__doc__ or "").strip())
        start = time.monotonic()
        try:
            dj.fresh_computer()
            play(dj, a)
        except Exception as e:
            report.broke(str(e) or repr(e))
            traceback.print_exc()
        for c in crashes():
            print(f"--- error in a log, {c}", flush=True)
            report.broke("an error in a log, " + c.strip().splitlines()[-1])
        print(f"   {time.monotonic() - start:.0f} s", flush=True)
    dj.fresh_computer()
    report.save(a.title)
    bad = report.failed()
    print(f"\n{len(report.scenarios) - len(bad)} of {len(report.scenarios)} scenarios passed")
    for s in bad:
        print(f"FAILED {s['name']}: {s['error']}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
