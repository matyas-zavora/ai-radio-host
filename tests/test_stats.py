"""Statistics: what the loop records (never song names) and what the dashboard adds up."""

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from radiohost import loop as loop_mod
from radiohost import stats
from tests import test_loop
from tests.test_loop import T, next_track, play_through

host = test_loop.host   # fixture


def at(y, m, d, h=12):
    return datetime(y, m, d, h).timestamp()


def test_summary_adds_it_up():
    now = datetime(2026, 10, 18, 20)   # a Sunday
    events = [
        {"k": "played", "t": at(2026, 10, 18), "host": "Nora", "type": ""},
        {"k": "played", "t": at(2026, 10, 13), "host": "Nora", "type": "farewell"},   # this week
        {"k": "played", "t": at(2026, 9, 1), "host": "Felix", "type": "arrival"},     # long ago
        {"k": "skipped", "t": at(2026, 10, 18), "why": "late"},
        {"k": "skipped", "t": at(2026, 10, 17), "why": "nonsense"},
        {"k": "made", "t": at(2026, 10, 18), "model": "claude-sonnet-5", "in": 900, "out": 100, "cost": 0.004},
        {"k": "made", "t": at(2026, 9, 30), "model": "claude-opus-5", "in": 900, "out": 100, "cost": 0.01},
        {"k": "air", "t": at(2026, 10, 18), "host": "Nora", "s": 3600},
    ]
    s = stats.summary(events, now)
    assert (s["today"], s["week"], s["all"], s["skipped"]) == (1, 2, 3, 2)
    assert s["played_share"] == 3 / 5
    assert s["reasons"] == {"Not ready in time": 1, "Something failed": 1}
    assert round(s["cost_month"], 4) == 0.004 and round(s["cost"], 4) == 0.014
    assert s["top_model"] == "claude-opus-5" and s["tokens"] == [1800, 200]
    assert round(s["month_estimate"], 4) == round(0.004 / 18 * 31, 4)
    assert s["hosts"]["Nora"] == {"breaks": 2, "air": 3600.0, "farewell": 1, "arrival": 0}
    days = list(s["days"].items())
    assert len(days) == stats.DAYS and days[-1][1] == [1, 1] and days[-2][1] == [0, 1]


def test_empty_or_damaged_file(stats_file):
    assert stats.summary(stats.load())["played_share"] is None
    stats_file.write_text('{"k": "played", "t": 1}\n{"k": "pla\n[]\n')
    assert len(stats.load()) == 1
    stats.reset()
    assert not stats_file.exists()


def test_loop_records_breaks_and_skips_without_song_names(host, stats_file):
    for n in (1, 2, 3):                # a break after song 2
        play_through(host)
        next_track(host, n)
    play_through(host)
    next_track(host, 4)
    play_through(host, end=50_000)     # the break after song 4 is being prepared…
    next_track(host, 9)                # …and the user skips to something else
    kinds = [e["k"] for e in stats.load()]
    assert kinds == ["played", "skipped"]
    assert stats.load()[1]["why"] == "music"
    text = stats_file.read_text()
    assert "Song" not in text and "Artist" not in text and "spotify:" not in text


def test_generate_records_what_it_cost(host, tmp_path, monkeypatch):
    monkeypatch.setattr(loop_mod, "CACHE_DIR", tmp_path)
    host.cfg.station.name = ""
    host.clock_hour, host.breaks_written = "", 0
    host.facts = SimpleNamespace(find=lambda t: SimpleNamespace(items=["a fact"]))
    host.writer = SimpleNamespace(write=lambda *a, **k: "hello there",
                                  usage={"model": "claude-sonnet-5", "in": 10, "out": 5, "cost": 0.001})
    host.tts = SimpleNamespace(name="google", synthesize=lambda text, out: Path(out).write_bytes(b"") or out)
    monkeypatch.setattr(loop_mod, "sound_seconds", lambda p: 1.0)
    loop_mod.RadioHost.generate(host, T(2), T(1))
    [made] = stats.load()
    assert made["k"] == "made" and made["cost"] == 0.001 and made["chars"] == 11
    assert made["tts"] == "google" and made["facts"] == 1 and "Song" not in str(made)
