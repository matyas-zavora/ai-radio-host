"""Music under the host: the built-in loops and how they're mixed under a clip."""

import wave

import numpy as np

from radiohost import beds
from radiohost.station_id import R, read_wav, write_wav


def test_three_seamless_built_in_loops():
    loops = beds.choices("")
    assert {p.stem for p in loops} == {"disco", "house", "house-bright"}
    assert sum(p.stat().st_size for p in loops) < 1_500_000
    for p in loops:
        with wave.open(str(p)) as w:
            assert (w.getframerate(), w.getnchannels()) == (22050, 1)
        x = read_wav(p)
        step = np.abs(np.diff(x)).max()
        assert abs(x[-1] - x[0]) <= step          # the jump at the repeat is no bigger than any other


def test_pick_alternates_and_none_means_none(monkeypatch):
    monkeypatch.setattr(beds, "_last", None)
    picks = [beds.pick("") for _ in range(8)]
    assert all(a != b for a, b in zip(picks, picks[1:]))
    assert beds.pick("none") is None


def test_mixed_under_the_voice_quietly_and_for_exactly_its_length(tmp_path):
    t = np.arange(int(3 * R)) / R
    voice = 0.5 * np.sin(2 * np.pi * 200 * t)
    clip = tmp_path / "break.wav"
    write_wav(clip, voice)
    beds.mix_under(clip, beds.choices("")[0], 14)
    out = read_wav(clip)
    assert len(out) / R == np.float64(3 + beds.LEAD + beds.TAIL)
    intro = out[: int(beds.LEAD * R)]                # music alone, before the first word
    assert 0 < np.abs(intro).max() <= 0.5 * 0.14 + 1e-3
    assert np.abs(out[-100:]).max() < 1e-3           # faded out by the end
    talk = out[int(beds.LEAD * R):int((beds.LEAD + 3) * R)]
    assert np.corrcoef(talk, voice)[0, 1] > 0.95     # the voice is still what you hear
