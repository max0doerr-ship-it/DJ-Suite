"""Negative tests: whatever goes wrong while cues are written, the DJ's music files and old cues stay whole."""

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from queset import serato  # noqa: E402

CUES = [serato.Cue(0, 100, "CC0000", "Intro"), serato.Cue(1, 900, "CC8800", "Drop")]


@pytest.fixture
def make(tmp_path):
    """make("t.mp3") -> a short track in that format, without tags."""
    def run(name, *args):
        f = tmp_path / name
        try:
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "anoisesrc=d=3:a=0.1:seed=1",
                            "-map_metadata", "-1", *args, str(f)], check=True)
        except (OSError, subprocess.CalledProcessError):
            pytest.skip("ffmpeg not available")
        return f
    return run


def _id3_frames(data: bytes) -> dict[str, bytes]:
    """The frames of the ID3v2.3 tag in `data`, read without mutagen."""
    i = data.index(b"ID3\x03") + 10
    out = {}
    while data[i:i + 4].isalnum():
        n = int.from_bytes(data[i + 4:i + 8], "big")
        out[data[i:i + 4].decode()] = data[i + 10:i + 10 + n]
        i += 10 + n
    return out


@pytest.mark.parametrize("name", ["t.mp3", "t.wav", "t.aiff"])
def test_the_other_id3v23_frames_stay_exactly_as_they_were(make, name):
    """Writing cues turned a v2.3 tag's year (TYER, TDAT) into TDRC, a v2.4 frame that v2.3 readers don't know, so
    the year was gone in them. The original year and the size were dropped, several artists were glued together."""
    from mutagen import File
    from mutagen.id3 import TDAT, TIT2, TORY, TPE1, TSIZ, TSOP, TYER
    f = make(name)
    tags = File(f)
    if tags.tags is None:
        tags.add_tags()
    for frame in (TIT2(1, "Title"), TPE1(1, ["One", "Two"]), TYER(0, "1999"), TDAT(0, "1206"), TORY(0, "1980"),
                  TSIZ(0, "123"), TSOP(1, "One")):
        tags.tags.add(frame)
    tags.save(v2_version=3, v23_sep=None)
    before = _id3_frames(f.read_bytes())
    assert {"TYER", "TDAT", "TORY", "TSIZ", "TSOP"} <= set(before)

    old = serato.write_cues(f, CUES)
    after = _id3_frames(f.read_bytes())
    assert after.pop("GEOB")
    assert after == before
    serato.restore_frames(f, old)
    assert _id3_frames(f.read_bytes()) == before
