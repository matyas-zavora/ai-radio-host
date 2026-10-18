"""Offline simulation of the main loop with a fake player and queue."""

import threading
from concurrent.futures import Future
from pathlib import Path

import pytest

from radiohost import loop as loop_mod
from radiohost.config import Config
from radiohost.loop import Break, RadioHost
from radiohost.models import PlayerState, Track


def T(n: int) -> Track:
    return Track(title=f"Song {n}", artists=(f"Artist {n}",), uri=f"spotify:track:{n}",
                 duration_ms=60_000)


class FakePlayer:
    def __init__(self):
        self.track, self.pos, self.status = T(1), 0, "Playing"
        self.calls: list[str] = []
        self.on_state = None  # hook to simulate the user during a break

    def state(self):
        if self.on_state:
            self.on_state(self)
        return PlayerState(self.status, self.track, self.pos, 60_000, shuffle=True, backend="fake")

    def pause(self):
        self.calls.append("pause")
        self.status = "Paused"

    def play(self):
        self.calls.append("play")
        self.status = "Playing"

    def seek_start(self):
        self.calls.append("seek_start")
        self.pos = 0


class FakeSpotify:
    def __init__(self, player: FakePlayer):
        self.player = player
        self.next: dict[str, Track | None] = {}

    def queue(self):
        cur = self.player.track
        nxt = self.next.get(cur.uri, T(int(cur.uri.split(":")[-1]) + 1))
        return cur, [nxt] if nxt else []


class FakeClip:
    def __init__(self):
        self.started = []
        self._running = 0

    def start(self, path):
        self.started.append(path)
        self._running = 3

    def running(self):
        self._running -= 1
        return self._running > 0

    def stop(self):
        self._running = 0

    def failed(self):
        return None


class FakeDucker:
    def __init__(self, player, available=True):
        self.player, self._available = player, available
        self.events = []

    def available(self):
        return self._available

    def duck(self, fade_ms):
        self.events.append(("duck", self.player.pos))
        return self._available

    def hold(self):
        pass

    def restore(self, fade_ms):
        self.events.append(("restore", fade_ms))


class InlinePool:
    """Runs submitted work synchronously so the test is deterministic."""
    def submit(self, fn, *args):
        f = Future()
        try:
            f.set_result(fn(*args))
        except Exception as e:  # noqa: BLE001
            f.set_exception(e)
        return f

    def shutdown(self, **kw):
        pass


@pytest.fixture
def host(monkeypatch):
    monkeypatch.setattr(loop_mod.time, "sleep", lambda s: None)
    cfg = Config()
    cfg.brk.every_n_tracks = 2
    cfg.brk.transition = "pause"
    player = FakePlayer()
    spotify = FakeSpotify(player)
    h = RadioHost.__new__(RadioHost)
    h.cfg, h.player, h.spotify, h.tts, h.dry_run = cfg, player, spotify, None, False
    h.clip, h.pool = FakeClip(), InlinePool()
    h.cur, h.cur_max_pos, h.cur_counted, h.was_playing = None, 0, False, False
    h.counter, h.plan, h.last_break_for, h._unavailable_since = 0, None, None, None
    h.generated = []
    h.last_state, h.history, h._stop = None, [], threading.Event()
    h.talking, h.force_break = None, False
    h.on_mic_since, h.arriving_from, h.handover_to, h.handovers = loop_mod.time.monotonic(), None, None, 0
    h.air_since = h.on_mic_since
    h.kinds = []

    def generate(nxt, prev, kind="", other=""):
        h.generated.append(nxt)
        h.kinds.append((kind, other, h.cfg.host.name))
        return Break(nxt, f"intro {nxt.title}", Path("/dev/null"), seconds=20)
    h.generate = generate
    h.ducker = FakeDucker(player)
    h.make_ducker = lambda *level: h.ducker
    return h


def play_through(h, start=0, end=60_000, step=250):
    p = h.player
    for pos in range(start, end + 1, step):
        p.pos = pos
        h.tick()


def next_track(h, n):
    h.player.track, h.player.pos = T(n), 0
    h.tick()


def test_break_after_every_second_track(host):
    play_through(host)                 # track 1 ends: no break (1/2)
    assert host.clip.started == []
    next_track(host, 2)
    play_through(host)                 # track 2 ends: break for track 3
    assert host.generated == [T(3)]
    assert len(host.clip.started) == 1
    assert host.player.calls == ["pause", "play"]
    next_track(host, 3)
    assert host.counter == 0           # track 2 belongs to the closed cycle
    play_through(host)
    next_track(host, 4)
    assert host.counter == 1
    play_through(host)
    assert len(host.clip.started) == 2  # breaks again after 2 more tracks


def test_skipped_short_track_does_not_count(host):
    play_through(host, end=10_000)
    next_track(host, 2)                # track 1 played 10s: not counted
    assert host.counter == 0


def test_queue_change_regenerates(host):
    host.counter = 1
    play_through(host, end=5_000)      # plan made: next = 2
    host.spotify.next["spotify:track:1"] = T(9)
    play_through(host, start=5_000)    # 30s recheck sees 9 → regenerate
    assert host.generated == [T(2), T(9)]
    assert len(host.clip.started) == 1


def test_late_queue_change_skips_break(host):
    host.counter = 1
    play_through(host, end=45_000)
    host.spotify.next["spotify:track:1"] = T(9)   # after the 30s recheck, before the final one
    play_through(host, start=45_000)
    assert host.clip.started == []
    assert host.player.calls == []
    assert "too late" in host.plan.cancelled


def test_manual_pause_is_respected(host):
    host.counter = 1
    play_through(host, end=50_000)
    host.player.status = "Paused"
    play_through(host, start=50_000)   # paused through the end window
    assert host.player.calls == []
    assert host.clip.started == []


def test_user_presses_play_during_break(host):
    host.counter = 1

    def user(p):
        if p.calls == ["pause"]:
            p.status = "Playing"       # user hits play mid-break
    host.player.on_state = user
    play_through(host)
    assert host.player.calls == ["pause"]  # we never pressed play


def test_slow_pause_status_does_not_stop_the_break(host):
    host.counter = 1
    stale = {"polls": 3}

    def slow_pause(p):              # Spotify on macOS: "Playing" for a moment after pause
        if p.calls == ["pause"] and stale["polls"] > 0:
            stale["polls"] -= 1
            p.status = "Playing"
        elif p.calls == ["pause"]:
            p.status = "Paused"
    host.player.on_state = slow_pause
    play_through(host)
    assert len(host.clip.started) == 1
    assert host.player.calls == ["pause", "play"]   # clip ran to the end, then we resumed


def test_empty_queue_skips_and_keeps_counter(host):
    host.counter = 1
    host.spotify.next["spotify:track:1"] = None
    play_through(host)
    assert host.clip.started == []
    next_track(host, 2)
    assert host.counter == 2           # break is still due on the next track
    play_through(host)
    assert len(host.clip.started) == 1


def test_generation_failure_keeps_music(host):
    def boom(nxt, prev, *_):
        raise RuntimeError("LLM down")
    host.generate = boom
    host.counter = 1
    play_through(host)
    assert host.player.calls == []
    assert "failed" in host.plan.cancelled


def test_break_now_ignores_counter(host):
    host.request_break()               # counter is 0, normally no break for 2 songs
    play_through(host)
    assert len(host.clip.started) == 1
    assert host.force_break is False



def test_break_due_only_when_the_counter_gets_there(host):
    assert not host.break_due          # counter 0 of 2: the button can ask for one
    host.counter = 1
    assert host.break_due              # it comes anyway: nothing to ask for
    host.cfg.brk.every_n_tracks = 1
    host.counter = 0
    assert host.break_due


def test_time_check_at_most_once_an_hour(host):
    from datetime import datetime
    at = lambda h, m: datetime(2026, 10, 18, h, m)
    host.clock_hour = ""
    assert host.mention_time("", at(9, 47))
    assert not host.mention_time("", at(9, 48))
    assert host.mention_time("arrival", at(9, 50))      # a new host greets
    assert not host.mention_time("", at(9, 59))
    assert host.mention_time("", at(10, 2))

def test_break_now_too_late_carries_over(host):
    play_through(host, end=56_000)     # 4s left: too late to prepare
    host.request_break()
    play_through(host, start=56_000)
    assert host.clip.started == []
    next_track(host, 2)
    assert host.force_break is True    # still wanted at the end of song 2
    play_through(host)
    assert len(host.clip.started) == 1


# ---------- talking over the music ----------

def test_transition_talks_over_the_song_end_without_pausing(host):
    host.cfg.brk.transition = "duck"
    host.counter = 1
    play_through(host)
    assert len(host.clip.started) == 1
    assert host.player.calls == []                       # never paused
    (kind, pos), (kind2, fade) = host.ducker.events
    assert kind == "duck" and kind2 == "restore" and fade == host.cfg.brk.fade_up_ms
    # a 20 s clip: the next song starts halfway, so the voice starts ~10 s + fade before the end
    assert 60_000 - pos == pytest.approx(10_000 + host.cfg.brk.fade_down_ms, abs=300)
    next_track(host, 2)
    assert host.counter == 0                             # song 1 closed the cycle


def test_transition_falls_back_to_pause_when_volume_cant_be_lowered(host):
    host.cfg.brk.transition = "duck"
    host.ducker._available = False                       # e.g. music plays on a phone
    host.counter = 1
    play_through(host)
    assert host.player.calls == ["pause", "play"]
    assert len(host.clip.started) == 1


def test_user_pausing_during_transition_restores_volume_fast_and_stays_paused(host):
    host.cfg.brk.transition = "duck"
    host.counter = 1

    def user(p):
        if host.ducker.events and p.status == "Playing" and host.talking:
            p.status = "Paused"
    host.player.on_state = user
    play_through(host)
    assert host.player.calls == []                       # we never press play
    assert host.ducker.events[-1] == ("restore", 300)


# ---------- the READY / ON AIR timers ----------

def test_break_eta_counts_songs_then_time(host):
    host.cfg.brk.every_n_tracks = 3
    play_through(host, end=1_000)
    assert host.break_eta() == ("songs", 2)              # break after the 3rd song
    play_through(host, start=1_000)
    next_track(host, 2)
    assert host.break_eta() == ("songs", 1)
    play_through(host)
    next_track(host, 3)
    host.player.pos = 20_000
    host.tick()
    # pause mode: the host starts talking lead_ms before the end of a 60 s song
    assert host.break_eta() == ("ms", 60_000 - 20_000 - host.cfg.brk.lead_ms)


def test_break_eta_in_duck_mode_uses_half_the_clip(host):
    host.cfg.brk.transition = "duck"
    host.counter = 1
    play_through(host, end=30_000)                       # break prepared, 20 s clip
    assert host.break_eta() == ("ms", 30_000 - (10_000 + host.cfg.brk.fade_down_ms))


def test_break_now_shows_time_not_songs(host):
    host.cfg.brk.every_n_tracks = 5
    play_through(host, end=1_000)
    host.request_break()
    assert host.break_eta()[0] == "ms"


# ---------- fade out with a jingle ----------

def _record(host):
    """One list with the fades, pauses/plays and sounds in the order they happen."""
    order, player, clip = [], host.player, host.clip
    pause, play, start = player.pause, player.play, clip.start
    host.ducker.duck = lambda ms: order.append(("fade", player.pos)) or host.ducker._available
    host.ducker.restore = lambda ms: order.append(("restore", ms))
    player.pause = lambda: (order.append("pause"), pause())
    player.play = lambda: (order.append("play"), play())
    clip.start = lambda path: (order.append(path.name), start(path))
    return order


@pytest.fixture(autouse=True)
def _first_built_in_jingle(monkeypatch):
    """Built-in start sounds are picked at random; take the first one so tests are stable."""
    monkeypatch.setattr("radiohost.audio.random.choice", lambda xs: xs[0])
    monkeypatch.setattr("radiohost.audio._last", {})


def test_jingle_fades_out_then_pauses_plays_the_jingle_and_resumes(host):
    host.cfg.brk.transition = "jingle"
    host.counter = 1
    order = _record(host)
    play_through(host)
    (fade, pos), *rest = order
    assert fade == "fade"
    # the fade ends where pause mode would pause: lead_ms before the end
    assert 60_000 - pos == pytest.approx(host.cfg.brk.lead_ms + host.cfg.brk.fade_down_ms + loop_mod.JINGLE_MARGIN_MS, abs=250)
    # silent while paused; the next song fades back in after the break
    assert rest == ["pause", "chime.wav", "null", "sting.wav", "play",
                    ("restore", host.cfg.brk.fade_up_ms)]
    next_track(host, 2)
    assert host.counter == 0


def test_jingle_without_volume_control_just_pauses(host):
    host.cfg.brk.transition = "jingle"
    host.ducker._available = False
    host.counter = 1
    order = _record(host)
    play_through(host)
    assert order == ["pause", "chime.wav", "null", "sting.wav", "play"]


def test_user_pressing_play_during_the_jingle_ends_the_break(host):
    host.cfg.brk.transition = "jingle"
    host.counter = 1

    def user(p):
        if p.calls == ["pause"] and host.clip.started:
            p.status = "Playing"
    host.player.on_state = user
    play_through(host)
    assert [x.name for x in host.clip.started] == ["chime.wav"]   # no talk, no sting
    assert host.player.calls == ["pause"]                         # we never press play


def test_user_pausing_during_the_fade_skips_the_break(host):
    host.cfg.brk.transition = "jingle"
    host.counter = 1
    order = _record(host)
    duck = host.ducker.duck

    def fade_then_user_pauses(ms):
        duck(ms)
        host.player.status = "Paused"
        return True
    host.ducker.duck = fade_then_user_pauses
    play_through(host)
    assert order[1:] == [("restore", 0)]                          # volume back, nothing else
    assert host.clip.started == [] and host.player.calls == []


def test_song_ending_by_itself_during_the_fade_still_gets_its_break(host):
    host.cfg.brk.transition = "jingle"
    host.counter = 1
    order = _record(host)
    duck = host.ducker.duck

    def fade_while_the_song_ends(ms):
        duck(ms)
        host.player.track, host.player.pos = T(2), 400   # the player moved on by itself
        return True
    host.ducker.duck = fade_while_the_song_ends
    play_through(host)
    assert host.player.calls[:2] == ["pause", "seek_start"]   # song 2 back to its start
    assert order[-5:] == ["chime.wav", "null", "sting.wav", "play", ("restore", 3000)]


def test_jingle_without_fade_plays_to_the_end_and_starts_the_next_song_normally(host):
    host.cfg.brk.transition, host.cfg.brk.jingle_fade = "jingle", False
    host.counter = 1
    order = _record(host)
    play_through(host)
    assert order == ["pause", "chime.wav", "null", "sting.wav", "play"]   # no fades at all
    assert 60_000 - host.player.pos <= host.cfg.brk.lead_ms                # paused at the end
    host.cfg.brk.jingle_fade = True
    assert host._lead_ms() > host.cfg.brk.lead_ms


def test_music_comes_back_if_you_press_play_during_a_faded_break(host):
    host.cfg.brk.transition = "jingle"
    host.counter = 1
    order = _record(host)

    def user(p):
        if p.calls == ["pause"] and host.clip.started:
            p.status = "Playing"
    host.player.on_state = user
    play_through(host)
    assert order[-1] == ("restore", 0)                            # at once, not silent


def test_break_eta_in_jingle_mode_counts_to_the_fade(host):
    host.cfg.brk.transition = "jingle"
    host.counter = 1
    play_through(host, end=30_000)
    b = host.cfg.brk
    assert host.break_eta() == ("ms", 30_000 - b.lead_ms - b.fade_down_ms - loop_mod.JINGLE_MARGIN_MS)


# ---------- DJ rotation ----------

@pytest.fixture
def station(host, monkeypatch):
    """Three saved hosts, rotation on, a break after every song, no real writer/TTS/config."""
    c = host.cfg
    c.brk.every_n_tracks = 1
    c.llm.provider = "ollama"   # building a ScriptWriter must not need an API key
    c.host.profiles = {"A": "a", "B": "b", "C": "c"}
    c.host.name, c.host.personality = "A", "a"
    c.rotation.enabled, c.rotation.minutes = True, 60
    return host


def song(h, n):
    next_track(h, n)
    play_through(h)


def test_rotation_farewell_then_arrival_then_normal(station):
    h = station
    play_through(h)                                   # break before the hour is up: normal
    h.on_mic_since -= 61 * 60                         # an hour on the mic
    song(h, 2)                                        # farewell by A, naming B
    assert h.kinds == [("", "", "A"), ("farewell", "B", "A")]
    assert h.cfg.host.name == "B"                     # took over right after the farewell played
    song(h, 3)
    assert h.kinds[-1] == ("arrival", "A", "B")
    song(h, 4)
    assert h.kinds[-1] == ("", "", "B")
    assert h.handovers == 1


def test_rotation_wraps_around(station):
    h = station
    for n, (outgoing, incoming) in enumerate([("A", "B"), ("B", "C"), ("C", "A")]):
        h.on_mic_since -= 61 * 60
        song(h, 10 * n + 1)                           # farewell
        assert h.kinds[-1] == ("farewell", incoming, outgoing)
        song(h, 10 * n + 2)                           # arrival
        assert h.kinds[-1] == ("arrival", outgoing, incoming)
    assert h.cfg.host.name == "A"


def test_rotation_off_with_one_host(station):
    h = station
    h.cfg.host.profiles = {"A": "a"}
    h.on_mic_since -= 61 * 60
    song(h, 2)
    assert h.kinds[-1] == ("", "", "A")


def test_skipped_farewell_is_written_again(station):
    h = station
    h.on_mic_since -= 61 * 60
    h.spotify.next["spotify:track:1"] = None          # empty queue: no break
    play_through(h)
    assert h.cfg.host.name == "A"
    song(h, 2)
    assert h.kinds == [("farewell", "B", "A")] and h.cfg.host.name == "B"


def test_regenerated_break_keeps_its_kind(station):
    h = station
    h.on_mic_since -= 61 * 60
    play_through(h, end=5_000)                        # farewell written for song 2
    h.on_mic_since = loop_mod.time.monotonic()        # the timer no longer says it's due
    h.spotify.next["spotify:track:1"] = T(9)
    play_through(h, start=5_000)                      # queue changed: rewritten, still a farewell
    assert [k[0] for k in h.kinds] == ["farewell", "farewell"]
    assert h.cfg.host.name == "B"


def test_manual_handover_and_target_change(station):
    h = station
    h.cfg.rotation.enabled = False
    h.request_handover("B")
    play_through(h, end=5_000)                        # farewell to B written
    h.request_handover("C")                           # changed my mind: rewritten for C
    play_through(h, start=5_000)
    assert h.kinds == [("farewell", "B", "A"), ("farewell", "C", "A")]
    assert h.cfg.host.name == "C" and h.handover_to is None
    song(h, 2)
    assert h.kinds[-1] == ("arrival", "A", "C")


def test_manual_handover_cancelled(station):
    h = station
    h.cfg.rotation.enabled = False
    h.request_handover("B")
    play_through(h, end=5_000)
    h.request_handover("A")                           # the current host: cancel
    assert h.handover_to is None
    play_through(h, start=5_000)
    assert h.kinds[-1] == ("", "", "A") and h.cfg.host.name == "A"


def test_handover_too_late_for_farewell_skips_that_break(station):
    h = station
    h.request_handover("B")
    play_through(h, end=50_000)                       # farewell to B ready
    h.request_handover("C")                           # too late to rewrite
    play_through(h, start=50_000)
    assert "too late" in h.plan.cancelled and h.cfg.host.name == "A"
    song(h, 2)
    assert h.kinds[-1] == ("farewell", "C", "A")


def test_handover_saves_the_new_host_and_voice(station, tmp_path):
    from radiohost.config import load_config, save_config
    h = station
    h.cfg.host.voices = {"en": {"B": "en_US-amy-medium"}}
    h.cfg.source = save_config(h.cfg, tmp_path / "config.toml")
    h.request_handover("B")
    play_through(h)
    saved = load_config(h.cfg.source)
    assert saved.host.name == "B" and saved.tts.voice_for("en") == "en_US-amy-medium"
    assert h.cfg.tts.voice_for("en") == "en_US-amy-medium"


def test_app_counts_when_the_station_is_named(host):
    host.cfg.station.name = ""
    assert not host.mention_station("")              # no name: never
    host.cfg.station.name, host.cfg.station.every = "Segue FM", 3
    host.breaks_written = 0
    said = [host.mention_station("") for _ in range(7)]
    assert said == [True, False, False, True, False, False, True]
    assert host.mention_station("farewell") and host.mention_station("arrival")


def test_rotation_works_in_jingle_mode(station):
    h = station
    h.cfg.brk.transition = "jingle"
    play_through(h)
    h.on_mic_since -= 61 * 60                          # the hour is up
    song(h, 2)                                         # farewell, with the fade and jingles
    assert h.kinds[-1] == ("farewell", "B", "A")
    assert h.cfg.host.name == "B"                      # handed over after the faded break


def test_jingle_mode_with_station_ids_plays_one_before_the_host(host):
    host.cfg.brk.transition, host.cfg.brk.jingle_start = "jingle", "station-id"
    host.counter = 1
    order = _record(host)
    play_through(host)
    assert order[2].endswith(".mp3") and order[2].startswith("en-")   # a Segue FM ID, English
    assert order[3:] == ["null", "sting.wav", "play", ("restore", 3000)]
