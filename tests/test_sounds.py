"""The built-in jingles (made by tools/make_jingles.py) and how a break picks its sounds."""

import wave

from radiohost.audio import SOUNDS, jingle_choices, pick_jingle


def test_built_in_sounds_are_small_valid_wavs():
    files = sorted(SOUNDS.glob("*.wav"))
    assert [f.name for f in files] == ["chime.wav", "sting.wav", "sweep.wav"]
    assert sum(f.stat().st_size for f in files) < 400_000
    for f in files:
        with wave.open(str(f)) as w:
            assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (22050, 1, 2)
            assert 0.5 < w.getnframes() / w.getframerate() <= 3


def test_built_in_and_none():
    assert {p.name for p in jingle_choices("", "start")} == {"chime.wav", "sweep.wav"}
    assert [p.name for p in jingle_choices("", "end")] == ["sting.wav"]
    assert pick_jingle("none", "start") is None


def test_own_file_folder_and_missing(tmp_path, caplog):
    own = tmp_path / "mine.ogg"
    own.write_bytes(b"x")
    assert jingle_choices(str(own), "start") == [own]
    folder = tmp_path / "sfx"
    folder.mkdir()
    for name in ("a.mp3", "b.wav", "notes.txt"):
        (folder / name).write_bytes(b"x")
    assert [p.name for p in jingle_choices(str(folder), "start")] == ["a.mp3", "b.wav"]
    picks = [pick_jingle(str(folder), "start").name for _ in range(6)]
    assert all(x != y for x, y in zip(picks, picks[1:]))   # never the same one twice in a row
    assert jingle_choices(str(tmp_path / "gone.mp3"), "end") == jingle_choices("", "end")
    assert "not found" in caplog.text
    for name in ("a.mp3", "b.wav"):
        (folder / name).unlink()
    assert jingle_choices(str(folder), "end") == jingle_choices("", "end")   # empty folder
