"""Station IDs: which clips play, when new ones are made, and the generator itself."""

import numpy as np
import pytest

from radiohost import station_id as sid
from radiohost.audio import jingle_choices
from radiohost.config import Config


def cfg(name="", say="", lang="en", start="station-id", transition="jingle"):
    c = Config()
    c.station.name, c.station.say_as, c.host.language = name, say, lang
    c.brk.transition, c.brk.jingle_start = transition, start
    return c


def fake_voice(text, kind):
    """Tone bursts with short gaps, like syllables, between bits of silence."""
    t = np.arange(int(0.22 * sid.R)) / sid.R
    syllable = 0.5 * np.sin(2 * np.pi * 220 * t) * np.hanning(len(t))
    gap = np.zeros(int(0.08 * sid.R))
    parts = [np.zeros(int(0.3 * sid.R))]
    for _ in range(max(2, len(text) // 6)):
        parts += [syllable, gap]
    return np.concatenate(parts + [np.zeros(int(0.3 * sid.R))])


def test_segue_fm_ships_with_the_app_for_both_languages():
    for lang in ("en", "cs"):
        clips = sid.available(cfg(lang=lang))
        assert len(clips) == 12 and all(p.suffix == ".mp3" for p in clips)
        assert {p.name.split("-")[1] for p in clips} == {"female", "male"}
    assert sid.is_default(cfg("segue fm")) and sid.is_default(cfg(""))
    total = sum(p.stat().st_size for p in sid.BUILT_IN_DIR.glob("*.mp3"))
    assert total < 4_000_000


def test_only_wanted_in_jingle_mode_when_picked():
    assert sid.wanted(cfg())
    assert not sid.wanted(cfg(transition="duck"))       # other transitions: never
    assert not sid.wanted(cfg(start=""))
    c = cfg(start="")
    c.brk.jingle_end = "station-id"
    assert sid.wanted(c)


def test_a_new_name_or_pronunciation_means_new_clips(tmp_path, monkeypatch):
    monkeypatch.setattr(sid, "CACHE_ROOT", tmp_path)
    a, b, c = cfg("Radio Nova"), cfg("Radio Nova", say="Rádio Nóva"), cfg("Radio Nova", lang="cs")
    assert len({sid.folder(x) for x in (a, b, c)}) == 3
    assert sid.folder(a) == sid.folder(cfg("Radio Nova"))
    assert sid.spoken(a, "en") == "Radio Nova!" and sid.spoken(b, "en") == "Rádio Nóva"
    assert sid.spoken(cfg(), "cs") == sid.DEFAULT_SAY["cs"]
    assert sid.spoken(cfg(say="Segway F M!", lang="cs"), "cs") == sid.DEFAULT_SAY["cs"]
    assert not sid.is_default(cfg("Segue FM", say="Seg way"))   # own pronunciation: made here
    assert sid.available(a) == []                                 # nothing made yet


def test_ensure_makes_them_in_the_background_and_clears_old_names(tmp_path, monkeypatch):
    monkeypatch.setattr(sid, "CACHE_ROOT", tmp_path)
    monkeypatch.setattr(sid, "make_speaker", lambda c: fake_voice)
    old = tmp_path / "oldname"
    old.mkdir()
    c = cfg("Radio Nova")
    messages = []
    import threading
    finished = threading.Event()
    assert sid.ensure(c, lambda m: (messages.append(m), finished.set()))
    assert not sid.ensure(c)                    # already being made: not twice
    assert finished.wait(120)
    assert "ready" in messages[0]
    assert len(sid.available(c)) == 12          # 2 voices x 3 slogans x 2 openings
    assert not old.exists()
    assert not sid.ensure(c)                    # made: nothing to do
    assert not sid.ensure(cfg("Radio Nova", transition="pause"))


def test_station_id_setting_plays_the_clips_or_falls_back():
    clips = sid.available(cfg())
    assert jingle_choices("station-id", "start", clips) == clips
    assert [p.name for p in jingle_choices("station-id", "end", [])] == ["sting.wav"]


def test_generated_clip_has_the_roll_and_stays_under_the_peak():
    name, first, second = (sid.trim(fake_voice(t, "female")) for t in ("Nova FM!", "One.", "Two."))
    assert sid.first_syllable(sid.voice_fx(name, "bright", wet=False)) > 0
    clip = sid.make_clip(name, first, second, "bright", "stabs")
    assert np.abs(clip).max() == pytest.approx(0.9, abs=0.01)
    assert 5 < len(clip) / sid.R < 15


def test_no_clear_syllable_means_no_roll():
    hum = 0.5 * np.sin(2 * np.pi * 200 * np.arange(sid.R) / sid.R)   # one long sound
    assert sid.first_syllable(hum) == 0
    clip = sid.make_clip(hum, hum[:5000], hum[:5000], "deep", "arp")
    assert np.isfinite(clip).all()


def test_cleanup_keeps_a_folder_another_thread_is_still_making(tmp_path, monkeypatch):
    monkeypatch.setattr(sid, "CACHE_ROOT", tmp_path)
    monkeypatch.setattr(sid, "make_speaker", lambda c: fake_voice)
    busy = tmp_path / "busy"
    busy.mkdir()
    monkeypatch.setattr(sid, "_making", {busy})
    import threading
    finished = threading.Event()
    assert sid.ensure(cfg("Radio Nova"), lambda m: finished.set())
    assert finished.wait(120)
    assert busy.exists()
