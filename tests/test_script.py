from datetime import datetime

import pytest

from radiohost.config import BreakConfig, HostConfig, LLMConfig
from radiohost.models import Facts, Track
from radiohost.script import ScriptError, ScriptWriter

NEXT = Track("Bohemian Rhapsody - Remastered 2011", ("Queen",), "A Night At The Opera (2011 Remaster)",
             uri="spotify:track:abc", release_date="2011-01-01")
PREV = Track("The Days - NOTION Extended Remix", ("Chrystal", "NOTION", "NOTION"))


def writer(lang="en", station=""):
    return ScriptWriter(LLMConfig(provider="ollama"), HostConfig(language=lang), BreakConfig(),
                        station)


def test_prompt_contains_no_spotify_data():
    facts = Facts(["Wikipedia (en, song 'Bohemian Rhapsody'): a song by Queen."])
    prompt = writer().build_prompt(facts, has_previous=True) + writer().system
    for spotify_value in ("Remastered 2011", "2011 Remaster", "2011-01-01", "spotify:track",
                          "The Days", "Chrystal", "NOTION"):
        assert spotify_value not in prompt
    assert "{song}" in prompt and "{prev_song}" in prompt


def test_fill_placeholders():
    w = writer()
    out = w.fill("That was {prev_song} by {prev_artist}. Here's {Song} by { artist }.", NEXT, PREV)
    assert out == "That was The Days by Chrystal and Notion. Here's Bohemian Rhapsody by Queen."
    assert writer("cs").fill("{prev_artist}", NEXT, PREV) == "Chrystal a Notion"


def test_unknown_or_unfillable_placeholder_fails():
    with pytest.raises(ScriptError):
        writer().fill("Here's {album}.", NEXT, None)
    with pytest.raises(ScriptError):
        writer().fill("That was {prev_song}.", NEXT, None)   # no previous song known


def test_prompt_has_local_time():
    prompt = writer().build_prompt(Facts([]), has_previous=False, now=datetime(2026, 10, 16, 21, 4))
    assert "Friday 21:04 (evening)" in prompt
    assert "You may greet" in prompt
    quiet = writer().build_prompt(Facts([]), False, clock=False)
    assert "Don't mention the time" in quiet and "You may greet" not in quiet


def test_station_name_only_when_set():
    assert "Segue FM" in writer(station="Segue FM").system
    assert "any station name" in writer().system
    assert "STATION" in writer().build_prompt(Facts([]), False, station=True)
    assert "STATION" not in writer().build_prompt(Facts([]), False)


def test_time_of_day_is_not_forbidden():
    assert "time of day" not in writer().system


def test_farewell_and_arrival_prompts_name_hosts_but_no_spotify_data():
    facts = Facts([])
    farewell = writer().build_prompt(facts, True, kind="farewell", other_host="Nora")
    arrival = writer().build_prompt(facts, True, kind="arrival", other_host="Felix")
    assert "LAST BREAK" in farewell and "Nora" in farewell and "goodbye" in farewell
    assert "FIRST BREAK" in arrival and "Felix" in arrival and "introduce yourself" in arrival
    assert "LAST BREAK" not in writer().build_prompt(facts, True)
    for prompt in (farewell, arrival):
        assert "LOCAL TIME" in prompt and "{song}" in prompt
        for spotify_value in ("Bohemian", "Queen", "spotify:track", "The Days"):
            assert spotify_value not in prompt


def test_capitals_are_read_as_words_not_letters():
    from radiohost.script import speakable
    assert speakable("COULD BE WRONG") == "Could Be Wrong"
    assert speakable("LOSTBOYJAY") == "Lostboyjay"
    assert speakable("Riton, NOTION & MGMT") == "Riton, Notion & MGMT"
    assert speakable("PŘÍLIŠ ŽLUŤOUČKÝ KŮŇ") == "Příliš Žluťoučký Kůň"
    for keep in ("AC/DC", "SZA", "MGMT", "Running Around", "DJ Snake"):
        assert speakable(keep) == keep


def test_only_the_first_two_artists_are_read():
    from radiohost.models import Track
    many = Track("Friday", ("Riton", "Nightcrawlers", "Mufasa & Hypeman", "Dopamine"))
    assert writer().fill("{artist}", many, None) == "Riton and Nightcrawlers"


def test_braces_in_a_real_title_are_not_a_placeholder():
    intro = Track("{Intro}", ("Queen",))
    assert writer().fill("Here's {song} by {artist}.", intro, None) == "Here's {Intro} by Queen."


def test_effort_only_sent_to_models_that_support_it():
    from types import SimpleNamespace as NS
    sent = []

    class Messages:
        def create(self, **kw):
            sent.append(kw)
            return NS(usage=NS(input_tokens=1, output_tokens=1), stop_reason="end_turn",
                      content=[NS(type="text", text="Hi.")])

    w = writer()
    w._anthropic = lambda: NS(messages=Messages())
    for model in ("claude-haiku-4-5", "claude-sonnet-5"):
        w.llm = LLMConfig(provider="anthropic", model=model)
        assert w._claude("go") == "Hi."
    assert "output_config" not in sent[0] and "effort" in sent[1]["output_config"]


def test_anthropic_key_changed_in_env_is_used_without_restart(tmp_path, monkeypatch):
    from radiohost import config
    env = tmp_path / ".env"
    env.write_text("ANTHROPIC_API_KEY=old-key\n")
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "DEV", False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_WORKSPACE_ID", raising=False)
    w = ScriptWriter(LLMConfig(provider="anthropic"), HostConfig(), BreakConfig())
    first = w._anthropic()
    assert first.api_key == "old-key"
    assert w._anthropic() is first  # unchanged key keeps the client
    env.write_text("ANTHROPIC_API_KEY=new-key\n")
    assert w._anthropic().api_key == "new-key"
