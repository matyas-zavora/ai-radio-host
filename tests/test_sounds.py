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


def test_sound_lengths_for_the_countdown(tmp_path, monkeypatch):
    """The break countdown adds up the jingles, so their length must be known for MP3 etc."""
    from radiohost import audio
    monkeypatch.setattr(audio.shutil, "which", lambda name: None)   # no ffprobe: headers only
    assert abs(audio.sound_seconds(SOUNDS / "chime.wav") - 2.3) < 0.01
    ids = sorted((SOUNDS / "station-id").glob("*.mp3"))
    assert all(7 < audio.sound_seconds(p) < 12 for p in ids)
    # FLAC: STREAMINFO with 44100 Hz and 88200 samples = 2 s
    info = bytearray(34)
    info[10:13] = (44100 << 4 | 0b0001).to_bytes(3, "big")
    info[13:18] = (0x10 << 32 | 88200).to_bytes(5, "big")   # bits per sample etc., then samples
    flac = tmp_path / "a.flac"
    flac.write_bytes(b"fLaC" + b"\x80\x00\x00\x22" + bytes(info))
    assert audio.sound_seconds(flac) == 2.0
    # Ogg Opus: 48 kHz, 312 samples pre-skip, last page at granule 96312 = 2 s
    page = lambda granule, body: b"OggS\x00\x04" + granule.to_bytes(8, "little") + bytes(13) + body
    opus = tmp_path / "a.opus"
    opus.write_bytes(page(0, b"OpusHead\x01\x02" + (312).to_bytes(2, "little")) + page(96312, b""))
    assert audio.sound_seconds(opus) == 2.0
    junk = tmp_path / "a.m4a"
    junk.write_bytes(b"not audio")
    assert audio.sound_seconds(junk) == 0.0
