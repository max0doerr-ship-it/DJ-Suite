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


def _tempo_map(pos: float, bpm: float) -> bytes:
    """A Tempo Map tag as Serato DJ Pro 5.2 writes it."""
    import struct as st
    return (b"\x02\x00\x00\x01" + st.pack(">d", pos) + b"\x00\x00\x00\x01" + bytes(8) + st.pack(">dd", bpm, 0.25)
            + b"\x01" + bytes(8))


def test_reads_the_grid_serato_5_writes(tmp_path, wav):
    """Serato 5 only writes a Tempo Map tag. Without it QueSet guessed the beat, and the cues were off."""
    import struct as st

    from mutagen.id3 import GEOB
    from mutagen.wave import WAVE

    f = tmp_path / "g.wav"
    f.write_bytes(wav.read_bytes())
    w = WAVE(f)
    if w.tags is None:
        w.add_tags()

    def tag(name, data):
        w.tags.add(GEOB(encoding=0, mime="application/octet-stream", desc=name, data=data))
        w.save()
    old = b"\x01\x00" + st.pack(">I", 1) + st.pack(">ff", 0.5, 124.0) + b"\x00"
    tag("Serato Tempo Map", _tempo_map(0.0299, 128.0001))
    assert serato.read_tempo_grid(f).markers == ((0.0299, 128.0001),)
    tag("Serato BeatGrid", old)             # left behind by an older Serato
    assert serato.read_tempo_grid(f).markers == ((0.0299, 128.0001),)
    tag("Serato Tempo Map", b"\x03" + bytes(20))       # from a newer Serato
    assert serato.read_tempo_grid(f).markers == ((0.5, 124.0),)
    del w.tags["GEOB:Serato BeatGrid"]
    w.save()
    with pytest.raises(ValueError):
        serato.read_tempo_grid(f)


def test_reads_the_serato_5_grid_of_an_m4a():
    import base64
    from types import SimpleNamespace

    text = base64.b64encode(serato.TEMPO_PREFIX + _tempo_map(0.0091, 124.002))
    text = b"\n".join(text[i:i + 72] for i in range(0, len(text), 72)) + b"\n"
    f = SimpleNamespace(tags={serato.MP4_TEMPO: [text]})
    with pytest.MonkeyPatch.context() as m:
        m.setattr(serato, "_open", lambda path: ("mp4", f))
        assert serato.read_tempo_grid("x.m4a").markers == ((0.0091, 124.002),)
