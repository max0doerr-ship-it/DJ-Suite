"""Round trips of the Serato Markers2 tag in every supported container."""

import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset import serato  # noqa: E402

CUES = [serato.Cue(0, 149, "00CC00", "Intro"), serato.Cue(1, 62084, "CC0000", "Drop 1"),
        serato.Cue(7, 201439, "8800CC", "Outro ü")]


@pytest.fixture(scope="module")
def wav(tmp_path_factory):
    p = tmp_path_factory.mktemp("a") / "t.wav"
    sf.write(p, (np.random.default_rng(0).standard_normal(44100 * 2) * 0.1).astype(np.float32), 44100)
    return p


@pytest.mark.parametrize("ext,codec", [(".mp3", "libmp3lame"), (".flac", "flac"), (".m4a", "alac"),
                                       (".aiff", "pcm_s16be"), (".wav", "pcm_s16le")])
def test_roundtrip_and_undo(tmp_path, wav, ext, codec):
    try:
        f = tmp_path / f"t{ext}"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", codec, str(f)], check=True)
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("ffmpeg not available")
    first = serato.write_cues(f, CUES)
    assert first == {}
    assert serato.read_cues(f) == CUES
    entries = serato.read_entries(f)
    assert [e.name for e in entries] == ["COLOR", "CUE", "CUE", "CUE", "BPMLOCK"]
    log = serato.BackupLog(tmp_path / "bk")
    log.add(f, serato.write_cues(f, CUES[:1]))
    assert serato.read_cues(f) == CUES[:1]
    serato.undo_backup(log.path)
    assert serato.read_cues(f) == CUES


def test_keeps_loops():
    loop = serato.Entry("LOOP", bytes(20) + b"\x00")
    payload = serato.build_payload([serato.Entry("COLOR", b"\x00\xff\x99\x99"), serato.cue_entry(CUES[0]), loop])
    data = serato.encode_id3(payload)
    assert len(data) == 470
    assert serato.parse_payload(serato.decode_id3(data))[2] == loop


def test_wav_uses_seratos_lowercase_id3_chunk(tmp_path, wav):
    """Serato keeps a WAV's tags in a lowercase "id3 " RIFF chunk (AIFF uses "ID3 ")."""
    import shutil
    f = tmp_path / "t.wav"
    shutil.copy(wav, f)
    serato.write_cues(f, CUES)
    data = f.read_bytes()
    assert data.count(b"id3 ") == 1 and b"ID3 " not in data[:12] + data[44:data.find(b"id3 ")]
    assert serato.read_cues(f) == CUES


def test_reads_seratos_beatgrid(tmp_path, wav):
    import struct as st
    import subprocess as sp

    from mutagen.id3 import GEOB
    from mutagen.mp3 import MP3
    f = tmp_path / "g.mp3"
    try:
        sp.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-c:a", "libmp3lame", str(f)], check=True)
    except (OSError, sp.CalledProcessError):
        pytest.skip("ffmpeg not available")
    # two markers, 64 beats apart at 124 BPM, then the terminal marker
    p = 60 / 124
    data = b"\x01\x00" + st.pack(">I", 2) + st.pack(">fI", 0.150, 64) + st.pack(">ff", 0.150 + 64 * p, 124.0) + b"\x00"
    m = MP3(f)
    m.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc="Serato BeatGrid", data=data))
    m.save()
    period, first = serato.read_beatgrid(f)
    assert abs(period - p) < 1e-6 and abs(first - 0.150) < 1e-6
