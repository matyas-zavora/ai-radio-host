"""Never leave Spotify quiet or paused: failures in the break, the volume state, the loop."""

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests import test_loop
from tests.test_loop import T, play_through
from radiohost import ducking, loop as loop_mod
from radiohost.audio import AudioError
from radiohost.config import delete_host, load_config, save_config
from radiohost.player import PlayerUnavailable

host, station = test_loop.host, test_loop.station   # fixtures


def test_duck_clip_failure_restores_the_volume(host):
    host.cfg.brk.transition = "duck"
    host.counter = 1

    def boom(path):
        raise AudioError("pw-play: not found")
    host.clip.start = boom
    with pytest.raises(AudioError):
        play_through(host)
    assert [e[0] for e in host.ducker.events] == ["duck", "restore"]
    assert host.talking is None


def test_talk_failure_after_pause_resumes(host):
    host.counter = 1

    def boom(path):
        raise AudioError("pw-play: not found")
    host.clip.start = boom
    with pytest.raises(AudioError):
        play_through(host)
    assert host.player.calls == ["pause", "play"]


def test_loop_survives_a_crashing_tick(host, monkeypatch):
    calls = []

    def tick():
        calls.append(1)
        if len(calls) == 3:
            host._stop.set()
        raise RuntimeError("bug")
    host.tick = tick
    monkeypatch.setattr(loop_mod, "TICK", 0)
    monkeypatch.setattr(loop_mod.Ducker, "recover", staticmethod(lambda: True))
    host.run()
    assert len(calls) == 3


def test_watch_paused_stops_while_player_unreachable(host):
    def gone():
        raise PlayerUnavailable("down")
    host.player.state = gone
    host.clip.start("x")
    host._stop.set()
    assert host._watch_paused(T(1)) == "stop"


def test_handover_to_deleted_host_keeps_running(station, tmp_path):
    h = station
    h.cfg.source = save_config(h.cfg, tmp_path / "config.toml")
    saved = load_config(h.cfg.source)
    delete_host(saved.host, "B")
    save_config(saved)
    h.request_handover("B")
    play_through(h)
    assert h.handovers == 1


def test_volume_kept_owed_until_spotify_is_back(tmp_path, monkeypatch):
    f = tmp_path / "ducked.json"
    f.write_text(json.dumps({"original": 80, "binaries": ["spotify"]}))
    monkeypatch.setattr(ducking, "STATE_FILE", f)
    streams, set_to = {}, {}
    monkeypatch.setattr(ducking, "player_streams", lambda b=(): dict(streams))
    monkeypatch.setattr(ducking, "_set", lambda i, v: set_to.update({i: v}))
    assert not ducking.Ducker.recover() and f.exists()   # Spotify closed: keep it
    streams[5] = 0
    assert ducking.Ducker.recover() and not f.exists()
    assert set_to == {5: 80}


def test_restore_without_a_stream_keeps_the_state(tmp_path, monkeypatch):
    monkeypatch.setattr(ducking, "STATE_DIR", tmp_path)
    monkeypatch.setattr(ducking, "STATE_FILE", tmp_path / "ducked.json")
    streams = {1: 80}
    monkeypatch.setattr(ducking, "player_streams", lambda b=(): dict(streams))
    monkeypatch.setattr(ducking, "_set", lambda i, v: streams.update({i: v}) if i in streams else None)
    d = ducking.Ducker(30)
    assert d.duck(0)
    streams.clear()                 # Spotify quit mid-break
    d.restore(0)
    assert json.loads((tmp_path / "ducked.json").read_text())["original"] == 80


def test_webapi_refresh_network_error_is_unavailable(tmp_path):
    from radiohost.spotify_api import SpotifyClient
    from radiohost.player import WebApiPlayer
    tok = tmp_path / "t.json"
    tok.write_text(json.dumps({"access_token": "x", "refresh_token": "r", "expires_at": 0}))
    c = SpotifyClient("id", "http://127.0.0.1:1/cb", token_file=tok)

    def down(*a, **k):
        raise httpx.ConnectError("network down")
    c.http.post = down
    with pytest.raises(PlayerUnavailable):
        WebApiPlayer(c).state()


def test_old_break_audio_is_deleted_once_out_of_history(host, tmp_path, monkeypatch):
    monkeypatch.setattr(loop_mod, "CACHE_DIR", tmp_path)
    old, kept, fresh = (tmp_path / f"break-{n}.wav" for n in (1, 2, 3))
    for p in (old, kept, fresh):
        p.write_bytes(b"")
    hour_ago = time.time() - 3600
    os.utime(old, (hour_ago, hour_ago))
    os.utime(kept, (hour_ago, hour_ago))
    host.history.append({"audio": kept})
    host.cfg.station.name = ""
    host.clock_hour, host.breaks_written = "", 0
    host.facts = SimpleNamespace(find=lambda t: SimpleNamespace(items=[]))
    host.writer = SimpleNamespace(write=lambda *a, **k: "hello there")
    host.tts = SimpleNamespace(name="fake", synthesize=lambda text, out: Path(out).write_bytes(b"") or out)
    monkeypatch.setattr(loop_mod, "sound_seconds", lambda p: 1.0)
    loop_mod.RadioHost.generate(host, T(2), T(1))
    assert not old.exists() and kept.exists() and fresh.exists()   # fresh: maybe still being made


@pytest.mark.parametrize("content", ['{"original": "loud"}', '[]'])
def test_malformed_state_file_is_dropped(tmp_path, monkeypatch, content):
    f = tmp_path / "ducked.json"
    f.write_text(content)
    monkeypatch.setattr(ducking, "STATE_FILE", f)
    monkeypatch.setattr(ducking, "player_streams", lambda b=(): {3: 30})
    monkeypatch.setattr(ducking, "_set", lambda i, v: None)
    assert ducking.Ducker.recover() and not f.exists()


def test_loop_survives_a_failing_recover_and_clears_state(host, monkeypatch):
    calls = []

    def recover():
        calls.append(1)
        host._stop.set()
        raise ValueError(f"bad {len(calls)}")
    host.last_state = object()
    monkeypatch.setattr(loop_mod.Ducker, "recover", staticmethod(recover))
    host.run()
    assert calls and host.last_state is None
