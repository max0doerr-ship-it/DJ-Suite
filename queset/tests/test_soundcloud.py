"""SoundCloud tracks in Serato: sections from Serato's overview + grid, hotcues in the per-track .xml.

The fixture is a real track's metadata from Serato DJ Pro 3 (Larry Latenight - Addicted, 130 BPM) with two hotcues
set by hand in Serato: pad 1 at the first beat, pad 2 on the first drop.
"""

import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from queset import serato, soundcloud as sc  # noqa: E402
from queset.pipeline import analyze_file  # noqa: E402
from queset.settings import defaults  # noqa: E402

DATA = Path(__file__).parent / "data" / "soundcloud"
TRACK = "2449255971"
LENGTH_MS = 218000


@pytest.fixture
def meta(tmp_path):
    d = tmp_path / "Metadata" / "SoundCloud"
    d.mkdir(parents=True)
    for ext in (".xml", ".ovb"):
        shutil.copy(DATA / (TRACK + ext), d / (TRACK + ext))
    return d


def test_reads_grid_and_cues_serato_wrote():
    bpm, anchor = sc.read_grid((DATA / f"{TRACK}.xml").read_text())
    assert bpm == pytest.approx(130.0, abs=0.01)
    assert anchor == pytest.approx(33.727, abs=0.01)
    cues = sc.read_xml_cues(DATA / f"{TRACK}.xml")
    assert [(c.pad, c.position_ms, c.color) for c in cues] == [(0, 34, "CC8800"), (1, 33731, "CC0000")]


def test_sections_land_on_the_real_changes():
    an, _, _ = sc.analyze_track(DATA / f"{TRACK}.xml", LENGTH_MS)
    bar = 240 / 130
    at = {s.kind: [] for s in an.sections}
    for s in an.sections:
        at[s.kind].append(s.time)
    # the drops and breakdowns of this track, on Serato's grid (bars counted from its anchor: 0, 52, 76 / 32, 68)
    assert at["drop"] == pytest.approx([33.727 + k * bar for k in (0, 52, 76)], abs=0.02)
    assert at["breakdown"] == pytest.approx([33.727 + k * bar for k in (32, 68)], abs=0.02)
    # intro on the first beat, where the hand-set cue is
    assert at["intro"][0] == pytest.approx(0.034, abs=0.01)
    # Serato lists the length in whole seconds; the waveform says it is closer to 219 s
    assert an.duration == pytest.approx(219.2, abs=0.4)


def test_pipeline_result(meta):
    cfg = defaults()
    cfg["sc_lengths"] = {TRACK: LENGTH_MS}
    res = analyze_file(str(meta / f"{TRACK}.xml"), cfg)
    assert res["ok"], res.get("trace")
    assert res["soundcloud"] and res["grid_source"] == "Serato"
    assert 1 <= len(res["cues"]) <= 8
    assert res["cues"][0]["name"] == "Intro"
    assert all(c["position_ms"] >= 0 for c in res["cues"])
    assert len(res["waveform"]["peak"]) == 240


def test_write_replaces_hotcues_keeps_the_rest_and_undo(meta, tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "serato_running", lambda: False)
    xml = meta / f"{TRACK}.xml"
    before = xml.read_bytes()
    cues = [sc.XmlCue(0, 34, "00CC00", "Intro"), sc.XmlCue(1, 33727, "CC0000", "Drop 1 & <go>"),
            sc.XmlCue(7, 203565, "8800CC", "Outro")]
    log = serato.BackupLog(tmp_path / "backups")
    log.add(xml, sc.write_xml_cues(xml, cues))
    text = xml.read_text()
    assert sc.read_xml_cues(xml) == cues
    for keep in ("<TempoMap>", "<CueLoops/>", "<Loops/>", "<Flips/>", "<PlayCount>1</PlayCount>", "<Key>C#m</Key>"):
        assert keep in text
    assert text.index("</AlbumArt>") < text.index("<Markers>") < text.index("<CueLoops/>")
    assert "    </Markers>\n    <CueLoops/>\n" in text
    # writing the same cues again changes nothing
    assert sc.build_xml(text, cues) == text
    assert "<Label>Drop 1 &amp; &lt;go&gt;</Label>" in text
    assert "<Color>13369344</Color>" in text
    done, errors = serato.undo_backup(serato.latest_backup(tmp_path / "backups"))
    assert (done, errors) == (1, [])
    assert xml.read_bytes() == before


def test_markers_inserted_where_serato_puts_them():
    text = (DATA / "no_cues.xml").read_text()
    assert "<Markers" not in text
    out = sc.build_xml(text, [sc.XmlCue(2, 1000, "0044CC", "")])
    assert out.index("</AlbumArt>") < out.index("<Markers>") < out.index("</SSLMetadata>")
    assert '<Marker type="1" index="2">' in out and "<Label/>" in out
    assert out.replace(out[out.index("    <Markers>"):out.index("</Markers>\n") + len("</Markers>\n")], "") == text


def test_crlf_files_stay_crlf():
    text = (DATA / f"{TRACK}.xml").read_bytes().decode().replace("\r\n", "\n").replace("\n", "\r\n")
    out = sc.build_xml(text, [sc.XmlCue(0, 10, "CC0000", "A")])
    assert out.count("\n") == out.count("\r\n")
    assert "</Markers>\r\n    <CueLoops/>\r\n" in out


def test_other_marker_types_survive():
    text = (DATA / f"{TRACK}.xml").read_text().replace(
        "</Markers>", '    <Marker type="3" index="0">\n            <Position>5</Position>\n        </Marker>\n'
                      "    </Markers>")
    out = sc.build_xml(text, [sc.XmlCue(0, 10, "CC0000", "A")])
    assert '<Marker type="3" index="0">' in out
    assert out.count('<Marker type="1"') == 1


def test_refuses_while_serato_is_open(meta, monkeypatch):
    monkeypatch.setattr(sc, "serato_running", lambda: True)
    with pytest.raises(RuntimeError):
        sc.write_xml_cues(meta / f"{TRACK}.xml", [])


def _library(path: Path):
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE asset (id INTEGER PRIMARY KEY, portable_id TEXT, name TEXT, artist TEXT, bpm REAL,
                            length_ms INTEGER);
        CREATE TABLE space_asset (id INTEGER PRIMARY KEY, asset_id INTEGER, space_id INTEGER);
        CREATE TABLE container (id INTEGER PRIMARY KEY, parent_id INTEGER, name TEXT, list_order INTEGER);
        CREATE TABLE container_asset (id INTEGER PRIMARY KEY, container_id INTEGER, space_asset_id INTEGER,
                                      list_order INTEGER);
        INSERT INTO asset VALUES (1, 'streaming://soundcloud/2449255971', 'Larry Latenight - Addicted',
                                  'CircoLoco Records', 130, 218000);
        INSERT INTO asset VALUES (2, 'streaming://soundcloud/42', 'Not Loaded Yet', 'Someone', NULL, 200000);
        INSERT INTO space_asset VALUES (1, 1, 3), (2, 2, 3);
        INSERT INTO container VALUES (0, NULL, 'root', 0), (86, 0, 'SoundCloud root', 1), (87, 86, 'Playlists', 1),
                                     (88, 87, 'House Music' || char(1074826) || '1', 1),
                                     (102, 86, 'Liked Tracks', 2);
        INSERT INTO container_asset VALUES (1, 88, 2, 0), (2, 88, 1, 1), (3, 102, 1, 0);
    """)
    con.commit()
    con.close()


def test_playlists_and_track_names(meta, tmp_path):
    db = tmp_path / "soundcloud.sqlite"
    _library(db)
    assert sc.list_playlists(db) == [("House Music", ["42", TRACK]), ("Liked Tracks", [TRACK])]
    tracks = sc.list_tracks(meta, db)
    assert len(tracks) == 1
    t = tracks[0]
    assert (t.track_id, t.length_ms) == (TRACK, LENGTH_MS)
    assert t.display == "CircoLoco Records - Larry Latenight - Addicted"
    assert sc.is_soundcloud_path(t.xml)


def test_a_run_stops_writing_once_serato_opens(tmp_path, monkeypatch):
    """Only every 25th track looked for Serato, and the 24 after a refused one were written while it was open."""
    meta = tmp_path / "SoundCloud"
    meta.mkdir()
    xml = meta / f"{TRACK}.xml"
    shutil.copy2(DATA / f"{TRACK}.xml", xml)
    before, now, is_open = xml.read_bytes(), [100.0], [False]
    monkeypatch.setattr(sc, "serato_running", lambda: is_open[0])
    monkeypatch.setattr(sc.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(sc, "_last_look", (float("-inf"), False), raising=False)
    cues = [sc.XmlCue(0, 1000, "CC0000", "Intro")]
    sc.write_xml_cues(xml, cues)
    xml.write_bytes(before)
    is_open[0] = True
    now[0] += 3
    for check in (False, True, False):
        with pytest.raises(RuntimeError, match="Serato"):
            sc.write_xml_cues(xml, cues, check_serato=check)
    assert xml.read_bytes() == before
