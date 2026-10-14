"""The built-in jingles (made by tools/make_jingles.py) and how break.jingle picks one."""

import wave

from radiohost.audio import JINGLES, SOUNDS, jingle_paths


def test_built_in_sounds_are_small_valid_wavs():
    files = sorted(SOUNDS.glob("*.wav"))
    assert [f.name for f in files] == ["chime.wav", "sting.wav", "sweep.wav"]
    assert sum(f.stat().st_size for f in files) < 400_000
    for f in files:
        with wave.open(str(f)) as w:
            assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (22050, 1, 2)
            assert 0.5 < w.getnframes() / w.getframerate() <= 3


def test_jingle_paths():
    for name in JINGLES:
        intro, outro = jingle_paths(name)
        assert intro.is_file() and outro.name == "sting.wav"
    assert jingle_paths("")[0].name == "chime.wav"
    assert jingle_paths("sweep")[0].name == "sweep.wav"


def test_own_jingle_file_and_missing_file(tmp_path, caplog):
    own = tmp_path / "mine.ogg"
    own.write_bytes(b"x")
    assert jingle_paths(str(own)) == (own, None)        # your own sound, no sting after it
    assert jingle_paths(str(tmp_path / "gone.mp3")) == jingle_paths("")
    assert "not found" in caplog.text
