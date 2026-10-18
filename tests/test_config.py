import pytest

from radiohost.config import (Config, HostConfig, TTSConfig, add_host, delete_host, load_config,
                              save_config, select_host, switch_host, update_host, voice_engine)


def test_voice_engine():
    assert voice_engine("en-US-Chirp3-HD-Charon") == "google"
    assert voice_engine("cs-CZ-Chirp3-HD-Charon") == "google"
    assert voice_engine("en_US-ryan-high") == "piper"
    assert voice_engine("cs_CZ-jirka-medium") == "piper"


def test_voice_for_prefers_per_language_choice_then_legacy_provider():
    t = TTSConfig(provider="google")
    assert t.voice_for("cs") == "cs-CZ-Chirp3-HD-Charon"
    t.provider = "piper"
    assert t.voice_for("en") == "en_US-ryan-high"
    t.voices["en"] = "en-US-Chirp3-HD-Achernar"   # mixing engines per language is fine
    assert t.voice_for("en") == "en-US-Chirp3-HD-Achernar"
    assert t.voice_for("cs") == "cs_CZ-jirka-medium"


def test_voices_round_trip(tmp_path):
    cfg = Config()
    cfg.tts.voices = {"en": "en-US-Chirp3-HD-Achernar", "cs": "cs_CZ-jirka-medium"}
    path = save_config(cfg, tmp_path / "config.toml")
    again = load_config(path)
    assert again.tts.voice_for("en") == "en-US-Chirp3-HD-Achernar"
    assert again.tts.voice_for("cs") == "cs_CZ-jirka-medium"


def test_old_config_without_profiles_loads_active_host_as_only_profile(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[host]\nname = "Felix"\npersonality = "calm"\n')
    cfg = load_config(path)
    assert cfg.host.profiles == {"Felix": "calm"}


def test_profiles_round_trip(tmp_path):
    cfg = Config()
    cfg.host.profiles = {"": "unnamed", "Felix Moon": 'says "hi"'}
    add_host(cfg.host, "Nora", "night owl")
    again = load_config(save_config(cfg, tmp_path / "config.toml"))
    assert again.host.name == "Nora" and again.host.personality == "night owl"
    assert again.host.profiles == {"": "unnamed", "Felix Moon": 'says "hi"', "Nora": "night owl"}


def test_select_update_delete_hosts():
    h = HostConfig(name="A", personality="a", profiles={"A": "a", "B": "b"})
    select_host(h, "B")
    assert (h.name, h.personality) == ("B", "b")
    update_host(h, "C", "c")                       # rename keeps the place in the list
    assert list(h.profiles.items()) == [("A", "a"), ("C", "c")]
    with pytest.raises(ValueError):
        update_host(h, "A", "x")                   # names stay unique
    with pytest.raises(ValueError):
        add_host(h, "", "x")                       # new hosts need a name
    delete_host(h, "C")                            # deleting the active one selects another
    assert (h.name, h.personality, h.profiles) == ("A", "a", {"A": "a"})
    with pytest.raises(ValueError):
        delete_host(h, "A")                        # never delete the last host


def test_each_host_keeps_its_own_voice(tmp_path):
    path = tmp_path / "config.toml"
    cfg = Config()
    cfg.host.name, cfg.host.personality = "Sunny", "upbeat"
    cfg.host.profiles = {"Sunny": "upbeat"}
    cfg.tts.voices["en"] = "en-US-Chirp3-HD-Achernar"
    save_config(cfg, path)                              # Sunny gets Achernar
    add_host(cfg.host, "Felix", "calm")
    cfg.tts.voices["en"] = "en_US-ryan-high"
    save_config(cfg, path)                              # Felix gets Ryan
    cfg = load_config(path)
    switch_host(cfg, "Sunny")
    assert cfg.tts.voices["en"] == "en-US-Chirp3-HD-Achernar"
    update_host(cfg.host, "Sunny Brooks", "upbeat")     # renaming keeps the voice
    delete_host(cfg.host, "Felix")
    save_config(cfg, path)
    cfg = load_config(path)
    assert cfg.host.voices["en"] == {"Sunny Brooks": "en-US-Chirp3-HD-Achernar"}


def test_station_and_rotation_round_trip(tmp_path):
    cfg = Config()
    assert (cfg.station.name, cfg.rotation.enabled, cfg.rotation.minutes) == ("Segue FM", False, 60)
    cfg.station.name, cfg.rotation.enabled, cfg.rotation.minutes = 'Segue "FM"', True, 45
    again = load_config(save_config(cfg, tmp_path / "config.toml"))
    assert again.station.every == 4
    assert (again.station.name, again.rotation.enabled, again.rotation.minutes) == ('Segue "FM"', True, 45)


def test_multiline_personality_round_trips(tmp_path):
    cfg = Config()
    text = 'Line one\nline\ttwo, says "hi" and C:\\path\r\x01 end'
    add_host(cfg.host, "Nora", text)
    path = save_config(cfg, tmp_path / "config.toml")
    again = load_config(path)
    assert again.host.personality == text and again.host.profiles["Nora"] == text
    assert list(tmp_path.iterdir()) == [path]          # no leftover temp file


def test_save_through_a_symlink_keeps_it(tmp_path):
    real = tmp_path / "real.toml"
    real.write_text("")
    link = tmp_path / "config.toml"
    link.symlink_to(real)
    save_config(Config(), link)
    assert link.is_symlink() and "[station]" in real.read_text()


def test_set_env_writes_through_a_symlink(tmp_path, monkeypatch):
    from radiohost import config
    real = tmp_path / "real.env"
    real.write_text("A=1\n")
    link = tmp_path / "link" / ".env"
    link.parent.mkdir()
    link.symlink_to(real)
    monkeypatch.setattr(config, "env_file", lambda: link)
    monkeypatch.delenv("A", raising=False)
    config.set_env({"A": "2"})
    assert link.is_symlink() and real.read_text() == "A=2\n"
