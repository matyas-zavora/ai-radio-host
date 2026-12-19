"""Write the host's talk break with Claude or a local model.

The model never receives data from Spotify. It gets only facts from Wikipedia and
MusicBrainz, and refers to the songs through placeholders ({song}, {artist},
{prev_song}, {prev_artist}) that are filled in locally afterwards. Spotify's terms
forbid "ingesting Spotify Content" (including metadata) into AI models.
"""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from datetime import datetime

import anthropic
import httpx

from .config import LANGUAGES, BreakConfig, HostConfig, LLMConfig, reload_secrets
from .facts import base_title
from .models import Facts, Track

log = logging.getLogger(__name__)

WORDS_PER_SECOND = {"en": 2.5, "cs": 2.2}
# USD per million tokens (input, output), for the cost line in the log
PRICES = {"claude-sonnet-5": (2.0, 10.0), "claude-haiku-4-5": (1.0, 5.0),
          "claude-opus-5": (5.0, 25.0)}
# These models reject output_config.effort with a 400
NO_EFFORT = ("claude-haiku-4-5", "claude-sonnet-4-5")

SYSTEM_TEMPLATE = """\
You are the voice of a personal radio show. Persona: {personality}.{name_line}

Between songs you do a short talk break that introduces the NEXT song, the way a \
charismatic radio host would: a bit of personality, a smooth transition, then the \
song and artist name.

You are not told the song's name directly. Write {{song}} where its title goes and \
{{artist}} where the artist's name goes; they are replaced with the real names before \
you are heard. Name the next song and its artist once each, using these placeholders, \
not the names from the facts, so nothing is said twice.

Rules:
- Speak {language}. Song titles, artist and album names stay as they are. Put the \
placeholders where a name can stand unchanged (no grammatical endings attached).
- Length: {min_words}-{max_words} words ({min_s}-{max_s} seconds spoken). Never longer.
- Use ONLY the facts listed in the FACTS section. Never add trivia, dates, chart \
positions, awards, band members, anecdotes or anything else from your own memory, \
even if you are sure it is true.
- If FACTS is empty, keep it a simple, warm introduction of the song and artist, \
with no factual claims at all.
- The listener is alone with their own playlist. Don't mention callers, \
advertising{station_rule} or the weather.
- Output only the words to be spoken: plain text, no quotes, no stage directions, \
no emojis, no markdown, no lists.
"""


class ScriptError(Exception):
    pass


THINK_BLOCK = re.compile(r"<think>.*?</think>", re.S)  # reasoning models (qwen3, deepseek-r1)
PLACEHOLDER = re.compile(r"\{\s*(song|artist|prev_song|prev_artist)\s*\}|\{(\w+)\}", re.I)
AND = {"en": "and", "cs": "a"}


def _join_artists(artists: tuple[str, ...], lang: str) -> str:
    """The first two, like a DJ says them: five collaborators read out is a mouthful."""
    names = list(dict.fromkeys(a for a in artists if a))[:2]   # "NOTION, NOTION" -> "NOTION"
    return f" {AND.get(lang, 'and')} ".join(names)


def speakable(name: str) -> str:
    """'COULD BE WRONG' -> 'Could Be Wrong': voices spell out capitals letter by letter.
    Only all-caps words of 4+ letters with a vowel (and the short ones beside them in an
    all-caps name), so MGMT, AC/DC or SZA are still spelled out."""
    def word(w: str) -> bool:
        return w.isupper() and any(c in "AEIOUY" for c in unicodedata.normalize("NFD", w))
    words = re.findall(r"[^\W\d_]+", name)
    if not any(word(w) and len(w) >= 4 for w in words):
        return name
    whole = name.isupper()
    return re.sub(r"[^\W\d_]+", lambda m: m[0].capitalize()
                  if word(m[0]) and (whole or len(m[0]) >= 4) else m[0], name)


class ScriptWriter:
    def __init__(self, llm: LLMConfig, host: HostConfig, brk: BreakConfig, station: str = ""):
        self.llm = llm
        self._client_keys: tuple[str | None, str | None] | None = None
        if llm.provider == "anthropic":
            self._anthropic()
        elif llm.provider == "ollama":
            # Local models can be slow on CPU; there's a whole song to wait.
            self.http = httpx.Client(base_url=llm.ollama_url.rstrip("/"), timeout=120.0)
        else:
            raise ValueError(f"unknown llm.provider: {llm.provider}")
        self.lang = host.language
        rate = WORDS_PER_SECOND.get(self.lang, 2.4)
        self.max_words = int(brk.max_seconds * rate)
        self.system = SYSTEM_TEMPLATE.format(
            personality=host.personality,
            name_line=(f" Your on-air name is {host.name}. Mention it now and then, about every "
                       "third break, never in every one." if host.name else ""),
            language=LANGUAGES[self.lang],
            min_words=int(brk.min_seconds * rate), max_words=self.max_words,
            min_s=brk.min_seconds, max_s=brk.max_seconds,
            station_rule=", any station name," if not station else ",",
        )
        if station:
            self.system += (f"- The station is called {station}. Say its name only when the "
                            f"prompt has a STATION section.\n")
        if brk.transition == "duck":
            self.system += ("- You talk over the music: the previous song fades out under your "
                            "voice, and the next song starts quietly underneath about halfway "
                            "through. Keep one continuous flow and name the next song in the "
                            "second half, like a DJ talking over an intro.\n")

    @staticmethod
    def build_prompt(facts: Facts, has_previous: bool, now: datetime | None = None,
                     kind: str = "", other_host: str = "", station: bool = False,
                     clock: bool = True) -> str:
        """The user message. Contains no Spotify data: only facts, placeholders, the time and,
        for a farewell/arrival break, the other host's (user-typed) name."""
        now = now or datetime.now()
        part = ("night" if now.hour < 5 else "morning" if now.hour < 12 else
                "afternoon" if now.hour < 17 else "evening" if now.hour < 22 else "night")
        parts = [f"LOCAL TIME\n{now:%A %H:%M} ({part}). " + (
                 "You may greet the listener by the time of day or mention the time. Match this, "
                 "even if your personality describes another time of day: keep the personality's "
                 "style, not its clock." if clock else
                 "Don't mention the time, the day or the time of day in this break, and don't "
                 "greet the listener with it (no \"good morning\"): you did that recently."),
                 "NEXT SONG\nRefer to it as {song} by {artist}."]
        if has_previous:
            parts.append("SONG THAT JUST FINISHED\nYou may mention it in passing as {prev_song} "
                         "by {prev_artist}. Say nothing else about it.")
        parts.append("FACTS ABOUT THE NEXT SONG (from Wikipedia and MusicBrainz)\n" + (
            "\n".join(f"- {f}" for f in facts.items) if facts else "(none)"))
        if kind == "farewell":
            parts.append(f"YOUR LAST BREAK\nYour shift is over: this is your last break. Introduce "
                         f"the next song as usual and say goodbye to the listener and hand over "
                         f"to {other_host or 'the next host'}, who takes over the mic after this song. "
                         f"You may go up to 10 words over the usual length.")
        elif kind == "arrival":
            parts.append(f"YOUR FIRST BREAK\nYou just came into the studio and take over the mic "
                         f"from {other_host or 'the previous host'}. Greet the listener, introduce "
                         f"yourself (by your on-air name, if you have one), and introduce the next song. "
                         f"You may go up to 10 words over the usual length.")
        if station:
            parts.append("STATION\nWork the station's name in naturally in this break "
                         "(\"You're listening to ...\").")
        parts.append("Write the talk break now.")
        return "\n\n".join(parts)

    def fill(self, text: str, next_track: Track, previous: Track | None) -> str:
        """Put the real names into the placeholders, locally."""
        values = {"song": base_title(next_track.title),
                  "artist": _join_artists(next_track.artists, self.lang)}
        if previous:
            values.update(prev_song=base_title(previous.title),
                          prev_artist=_join_artists(previous.artists, self.lang))
        values = {k: speakable(v) for k, v in values.items()}
        # check before filling: a real title may contain braces, e.g. "{Intro}"
        for m in PLACEHOLDER.finditer(text):
            if (m.group(1) or "").lower() not in values:
                raise ScriptError(f"unknown placeholder left in script: {m.group(0)}")
        return PLACEHOLDER.sub(lambda m: values[m.group(1).lower()], text)

    def write(self, next_track: Track, facts: Facts, previous: Track | None = None,
              kind: str = "", other_host: str = "", station: bool = False,
              clock: bool = True) -> str:
        user = self.build_prompt(facts, previous is not None, kind=kind, other_host=other_host,
                                 station=station, clock=clock)

        text = self._claude(user) if self.llm.provider == "anthropic" else self._ollama(user)
        text = text.strip('"“”„').strip()
        if not text:
            raise ScriptError("LLM returned no text")
        text = self.fill(text, next_track, previous)
        words = len(text.split())
        if words > self.max_words * 1.4:
            raise ScriptError(f"script too long ({words} words, max {self.max_words})")
        return text

    def _anthropic(self) -> anthropic.Anthropic:
        """The client for the key in .env now: a key swapped while running needs no restart."""
        reload_secrets()
        keys = (os.environ.get("ANTHROPIC_API_KEY"), os.environ.get("ANTHROPIC_WORKSPACE_ID"))
        if keys != self._client_keys:
            api_key, workspace = keys
            # Keys not scoped to a workspace need the workspace ID on every request.
            self.client = anthropic.Anthropic(
                api_key=api_key, timeout=30.0, max_retries=2,
                default_headers={"anthropic-workspace-id": workspace} if workspace else None)
            self._client_keys = keys
        return self.client

    def _claude(self, user: str) -> str:
        try:
            response = self._anthropic().messages.create(
                model=self.llm.model,
                max_tokens=4000,
                system=self.system,
                **({} if self.llm.model.startswith(NO_EFFORT) else
                   {"output_config": {"effort": self.llm.effort}}),
                messages=[{"role": "user", "content": user}],
            )
        except anthropic.APIConnectionError as e:
            raise ScriptError(f"Anthropic API unreachable: {e}") from e
        except anthropic.RateLimitError as e:
            raise ScriptError("Anthropic rate limit") from e
        except anthropic.APIStatusError as e:
            raise ScriptError(f"Anthropic API error {e.status_code}: {e.message}") from e

        u = response.usage
        price = PRICES.get(self.llm.model)
        dollars = (u.input_tokens * price[0] + u.output_tokens * price[1]) / 1e6 if price else 0.0
        self.usage = {"model": self.llm.model, "in": u.input_tokens, "out": u.output_tokens,
                      "cost": round(dollars, 6)}
        log.info("LLM usage: %d in / %d out tokens%s", u.input_tokens, u.output_tokens,
                 f", ~${dollars:.4f}" if price else "")
        if response.stop_reason != "end_turn":
            raise ScriptError(f"LLM stopped with {response.stop_reason}")
        return " ".join(b.text for b in response.content if b.type == "text").strip()

    def _ollama(self, user: str) -> str:
        try:
            r = self.http.post("/api/chat", json={
                "model": self.llm.ollama_model,
                "stream": False,
                "messages": [{"role": "system", "content": self.system},
                             {"role": "user", "content": user}],
                "options": {"temperature": 0.7, "num_predict": 400},
            })
        except httpx.HTTPError as e:
            raise ScriptError(f"Ollama unreachable at {self.llm.ollama_url}: {e}") from e
        if r.status_code == 404:
            raise ScriptError(f"Ollama has no model '{self.llm.ollama_model}' "
                              f"(run: ollama pull {self.llm.ollama_model})")
        if r.status_code != 200:
            raise ScriptError(f"Ollama error {r.status_code}: {r.text[:200]}")
        data = r.json()
        self.usage = {"model": f"ollama:{self.llm.ollama_model}", "in": data.get("prompt_eval_count", 0),
                      "out": data.get("eval_count", 0), "cost": 0.0}
        log.info("LLM usage (Ollama %s): %s in / %s out tokens, %.1fs", self.llm.ollama_model,
                 data.get("prompt_eval_count", "?"), data.get("eval_count", "?"),
                 data.get("total_duration", 0) / 1e9)
        if data.get("done_reason") == "length":
            raise ScriptError("local model ran out of tokens")
        return THINK_BLOCK.sub("", data.get("message", {}).get("content", "")).strip()


def ollama_models(url: str) -> list[str]:
    """Models installed in an Ollama server (raises httpx.HTTPError if unreachable)."""
    r = httpx.get(url.rstrip("/") + "/api/tags", timeout=5)
    r.raise_for_status()
    return sorted(m["name"] for m in r.json().get("models", []))
