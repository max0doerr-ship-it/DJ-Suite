"""Runs the real install-on-close script on Windows (GitHub Actions): a fake app schedules the update and exits."""

import os
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(os.name != "nt", reason="the install script is Windows-only")

ROOT = Path(__file__).resolve().parents[1]


def test_update_installs_after_app_exits(tmp_path):
    local = tmp_path / "local"
    install = tmp_path / "My Apps" / "QueSet"          # a space in the path, like a real install
    install.mkdir(parents=True)
    (install / "QueSet.exe").write_text("old")
    stage = local / "QueSet" / "update"
    (stage / "files" / "QueSet" / "_internal").mkdir(parents=True)
    (stage / "files" / "QueSet" / "QueSet.exe").write_text("new")
    (stage / "files" / "QueSet" / "_internal" / "lib.dat").write_text("new lib")
    (stage / "ready-99").mkdir()

    app = textwrap.dedent(f"""
        import sys, time
        sys.path.insert(0, r"{ROOT}")
        from pathlib import Path
        from queset import updater
        updater.is_installed_build = lambda: True
        updater.install_dir = lambda: Path(r"{install}")
        updater.BUILD = 7
        assert updater.apply_on_exit(relaunch=False)
        time.sleep(3)   # the script must wait for this process to exit
    """)
    env = dict(os.environ, LOCALAPPDATA=str(local))
    start = time.time()
    subprocess.run([sys.executable, "-c", app], env=env, check=True)
    assert (install / "QueSet.exe").read_text() == "old" or time.time() - start >= 3
    for _ in range(60):
        if (install / "QueSet.exe").read_text() == "new" and not stage.exists():
            break
        time.sleep(1)
    log = (local / "QueSet" / "update.log").read_text(errors="replace")
    assert (install / "QueSet.exe").read_text() == "new", log
    assert (install / "_internal" / "lib.dat").read_text() == "new lib"
    assert not stage.exists(), log
    assert "install: done" in log


def test_update_now_relaunches(tmp_path):
    local = tmp_path / "local"
    install = tmp_path / "Apps" / "QueSet"
    install.mkdir(parents=True)
    stage = local / "QueSet" / "update"
    (stage / "files" / "QueSet").mkdir(parents=True)
    (stage / "files" / "QueSet" / "QueSet.exe").write_text("new")
    marker = tmp_path / "launched.txt"
    (stage / "files" / "QueSet" / "relaunch.cmd").write_text(f'@echo launched > "{marker}"\r\n')
    (stage / "ready-99").mkdir()
    app = textwrap.dedent(f"""
        import sys, types
        sys.path.insert(0, r"{ROOT}")
        from pathlib import Path
        from queset import updater
        updater.is_installed_build = lambda: True
        updater.install_dir = lambda: Path(r"{install}")
        updater.BUILD = 7
        updater.sys = types.SimpleNamespace(executable=r"{install / 'relaunch.cmd'}")
        assert updater.apply_on_exit(relaunch=True)
    """)
    subprocess.run([sys.executable, "-c", app], env=dict(os.environ, LOCALAPPDATA=str(local)), check=True)
    for _ in range(60):
        if marker.exists():
            break
        time.sleep(1)
    assert marker.exists(), (local / "QueSet" / "update.log").read_text(errors="replace")
