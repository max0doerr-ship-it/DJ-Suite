"""What Setwing does differently on a Mac (mac.py). The app itself is tried by installer/test_mac.py."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import djsuite  # noqa: E402
import edition  # noqa: E402
import mac  # noqa: E402


def pack(folder, build, files):
    for rel, text in {**files, mac.BUILD_ID: build}.items():
        f = folder / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
    return folder


def test_parts_update_and_keep_what_they_saved(tmp_path):
    dst = tmp_path / "app"
    one = pack(tmp_path / "1", "1", {"segue/a.py": "1", "segue/old.py": "1", "fxbox/samples/kick.wav": "ours"})
    assert mac.bring_parts(one, dst) == 4
    assert mac.bring_parts(one, dst) == 0  # there already
    (dst / "segue" / "sets").mkdir()
    (dst / "segue" / "sets" / "friday.json").write_text("mine")
    (dst / "fxbox" / "settings.json").write_text("mine")
    (dst / "fxbox" / "samples" / "kick.wav").write_text("mine")
    two = pack(tmp_path / "2", "2", {"segue/a.py": "2", "fxbox/samples/kick.wav": "ours"})
    mac.bring_parts(two, dst)
    assert (dst / "segue" / "a.py").read_text() == "2" and not (dst / "segue" / "old.py").exists()
    for mine in ("segue/sets/friday.json", "fxbox/settings.json", "fxbox/samples/kick.wav"):
        assert (dst / mine).read_text() == "mine"


def test_a_copy_that_stopped_halfway_is_done_again(tmp_path, monkeypatch):
    src, dst = pack(tmp_path / "1", "1", {"a.py": "1", "b.py": "1"}), tmp_path / "app"
    real = mac.shutil.copyfile

    def full(a, b):
        if Path(a).name == "b.py":
            raise OSError(28, "No space left on device")
        return real(a, b)

    monkeypatch.setattr(mac.shutil, "copyfile", full)
    with pytest.raises(OSError):
        mac.bring_parts(src, dst)
    monkeypatch.setattr(mac.shutil, "copyfile", real)
    assert mac.bring_parts(src, dst) > 0 and (dst / "b.py").read_text() == "1"


def test_serato_is_seen_by_its_mac_name(monkeypatch):
    out = b"/sbin/launchd\n/Applications/Serato DJ Pro.app/Contents/MacOS/Serato DJ Pro\n"
    monkeypatch.setattr(mac.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, b""))
    assert "serato dj pro" in mac.program_names()
    monkeypatch.setattr(mac, "MAC", True)
    assert djsuite.serato_open(djsuite.running_programs())
    assert not djsuite.serato_open({"serato studio", "launchd"})
    monkeypatch.setattr(mac, "MAC", False)
    assert not djsuite.serato_open({"serato dj pro"}) and djsuite.serato_open({"serato dj pro.exe"})


def test_no_answer_is_a_no(monkeypatch):
    def cant(*a, **k):
        raise OSError("no osascript")
    monkeypatch.setattr(mac.subprocess, "run", cant)
    assert mac.ask_yes_no("Setwing", "Serato is open. Close anyway?") is False
    assert mac.pick_folder("Pick") == "" and mac.program_names() == set()


def test_settings_go_where_mac_apps_keep_them(monkeypatch):
    monkeypatch.setattr(mac, "MAC", True)
    monkeypatch.delenv("APPDATA", raising=False)
    assert edition.roaming() == Path.home() / "Library" / "Application Support"
