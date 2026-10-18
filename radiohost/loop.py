"""Main loop: follow playback, count tracks, prepare and run talk breaks."""

from __future__ import annotations

import logging
import threading
import time
import traceback
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .audio import ClipPlayer, pick_jingle, sound_seconds
from .config import CACHE_DIR, Config, load_config, save_config, switch_host
from .ducking import Ducker
from .facts import FactFinder
from .models import PlayerState, Track, _fmt
from .player import PlayerControl, PlayerUnavailable
from . import stats
from .script import ScriptWriter
from .spotify_api import RateLimited, SpotifyClient, SpotifyError
from .tts import TTSProvider, build_tts

log = logging.getLogger("radiohost")

TICK = 0.25                 # seconds between player polls
RECHECK_AT_MS = 30_000      # re-read the queue this long before the end (time to regenerate)
FINAL_CHECK_AT_MS = 8_000   # last queue check; a mismatch after this skips the break
MIN_REGEN_MS = 15_000       # don't start regenerating with less time left than this
JINGLE_MARGIN_MS = 700      # jingle mode: the fade ends this much earlier than pause mode would pause
LATE_BREAK_MS = 4_000       # missed the pre-end pause? still break if the new song is this fresh


@dataclass
class Break:
    next: Track
    script: str
    audio: Path | None   # None in dry-run
    seconds: float = 0.0  # clip length (estimated in dry-run)


@dataclass
class Plan:
    """Everything about the break that follows the current track."""
    for_track: Track
    next: Track | None = None
    gen: Future | None = None
    check: Future | None = None
    check_kind: str = ""
    rechecked: bool = False
    final_checked: bool = False
    verified: bool = False
    retry_at: float = 0.0
    cancelled: str | None = None
    done: bool = False
    pause_instead: bool = False   # talking over the music isn't possible for this break
    kind: str | None = None       # "" | "farewell" | "arrival", fixed at the first generation
    other_host: str = ""          # farewell: who takes over; arrival: who handed over
    wanted: str | None = None     # the requested handover when the kind was decided

    @property
    def ready(self) -> Break | None:
        if self.gen and self.gen.done() and not self.gen.exception():
            return self.gen.result()
        return None


class RadioHost:
    def __init__(self, cfg: Config, player: PlayerControl, spotify: SpotifyClient,
                 tts: TTSProvider | None, dry_run: bool = False):
        self.cfg = cfg
        self.player = player
        self.spotify = spotify
        self.tts = tts
        self.dry_run = dry_run
        self.breaks_written = 0      # for how often the station name is said
        self.clock_hour = ""         # the hour the host last mentioned the time in
        self.facts = FactFinder([cfg.host.language])
        self.writer = ScriptWriter(cfg.llm, cfg.host, cfg.brk, cfg.station.name)
        self.clip = None if dry_run else ClipPlayer(cfg.audio_command, cfg.audio_volume)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="radiohost")

        self.cur: Track | None = None
        self.cur_max_pos = 0
        self.cur_counted = False   # set when a pre-end break already used up this track
        self.was_playing = False
        self.counter = 0
        self.plan: Plan | None = None
        self.last_break_for: Track | None = None
        self._unavailable_since: float | None = None
        # read by the GUI
        self.last_state: PlayerState | None = None
        self.history: deque[dict] = deque(maxlen=50)   # generated breaks, newest last
        self._stop = threading.Event()
        self.talking: Track | None = None   # set while a break clip is playing
        self.talk_ends_at = 0.0             # time.monotonic() when the current clip ends
        self.make_ducker = lambda level=cfg.brk.duck_level: Ducker(level)
        self.force_break = False            # "break after this song", set by the GUI
        # DJ rotation
        self.on_mic_since = time.monotonic()   # when the current host took over
        self.air_since = time.monotonic()      # for the statistics
        self.arriving_from: str | None = None  # set after a handover until the arrival break plays
        self.handover_to: str | None = None    # host picked in the app while on air
        self.handovers = 0                     # read by the GUI to notice a new host

    def stop(self) -> None:
        self._stop.set()

    def request_break(self) -> None:
        """Break at the end of the current song, regardless of the counter.
        If it's too late to prepare, it carries over to the next song."""
        self.force_break = True
        log.info("Break requested for the end of this song")

    @property
    def break_due(self) -> bool:
        """A break comes after this song anyway (the counter got there, and it wasn't skipped)."""
        p = self.plan
        return self.counter + 1 >= self.cfg.brk.every_n_tracks and not (p and p.cancelled)

    def break_eta(self) -> tuple[str, object] | None:
        """For the GUI: ("songs", n) songs to go after this one, ("ms", ms) until the host
        starts talking, ("skipped", reason), or None when unknown."""
        st = self.last_state
        if st is None or st.track is None:
            return None
        n = self.cfg.brk.every_n_tracks
        if not self.force_break and self.counter + 1 < n:
            return ("songs", n - self.counter - 1)
        p = self.plan
        if p is not None and p.cancelled:
            return ("skipped", p.cancelled)
        if p is not None and p.done:
            return None
        if self._ducking and not (p and p.pause_instead):
            seconds = p.ready.seconds if p and p.ready else self.cfg.brk.max_seconds
            lead = seconds * 500 + self.cfg.brk.fade_down_ms
        elif self._jingle_fade and not (p and p.pause_instead):
            lead = self._lead_ms()   # counts to the start of the fade-out
        else:
            lead = self.cfg.brk.lead_ms
        return ("ms", max(0, int(st.remaining_ms - lead)))

    def talk_remaining_ms(self) -> int:
        return max(0, int((self.talk_ends_at - time.monotonic()) * 1000)) if self.talking else 0

    def plan_status(self) -> str:
        p = self.plan
        if p is None:
            return ""
        if p.cancelled:
            return f"skipped: {p.cancelled}"
        if p.done:
            return "done"
        if p.next is None:
            return "reading queue…"
        if p.gen and not p.gen.done():
            return f"preparing break for {p.next}…"
        if p.verified:
            return f"ready: {p.next} (verified)"
        if p.ready:
            return f"ready: {p.next}"
        return f"next: {p.next}"

    # ---------- generation (worker threads) ----------

    def generate(self, nxt: Track, previous: Track | None, kind: str = "",
                 other_host: str = "") -> Break:
        t0 = time.monotonic()
        facts = self.facts.find(nxt)
        log.info("Facts for %s: %d found", nxt, len(facts.items))
        for f in facts.items:
            log.debug("  fact: %s", f)
        t_llm = time.monotonic()
        script = self.writer.write(nxt, facts, previous, kind, other_host,
                                   station=self.mention_station(kind),
                                   clock=self.mention_time(kind))
        if not self.dry_run:   # what this break cost (a skipped one costs the same)
            stats.record("made", host=self.cfg.host.name, **getattr(self.writer, "usage", {}),
                         llm_s=round(time.monotonic() - t_llm, 1), tts=self.tts.name,
                         chars=len(script), words=len(script.split()), facts=len(facts.items))
        log.info("Script for %s (%d words):\n    %s", nxt, len(script.split()), script)
        entry = {"time": time.strftime("%H:%M"), "track": nxt, "previous": previous,
                 "host": self.cfg.host.name, "kind": kind, "script": script,
                 "facts": len(facts.items), "audio": None}
        self.history.append(entry)
        audio, seconds = None, len(script.split()) / 2.4
        if not self.dry_run:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            keep = {Path(e["audio"]).name for e in list(self.history) if e["audio"]}
            for old in CACHE_DIR.glob("break-*.wav"):   # clips that dropped out of the history
                try:
                    if old.name not in keep and old.stat().st_mtime < time.time() - 600:  # 600: not one being made
                        old.unlink(missing_ok=True)
                except FileNotFoundError:   # another break's cleanup got there first
                    pass
            audio = self.tts.synthesize(script, CACHE_DIR / f"break-{int(time.time() * 1000)}.wav")
            if self._jingle:
                self._add_bed(audio)
            entry["audio"] = audio
            seconds = sound_seconds(audio)
            log.info("Audio ready: %.1fs clip via %s (%.1fs to prepare)",
                     seconds, self.tts.name, time.monotonic() - t0)
        return Break(nxt, script, audio, seconds)

    def _add_bed(self, audio: Path) -> None:
        """Jingle mode: loop a quiet music bed under the host's clip (see beds.py)."""
        from . import beds
        bed = beds.pick(self.cfg.brk.bed)
        if not bed:
            return
        try:
            beds.mix_under(audio, bed, self.cfg.brk.bed_level)
        except (OSError, ValueError) as e:   # a broken file: the host talks without music
            log.warning("Could not add music under the host: %s", e)

    def _station_ids(self) -> list:
        """The station's ID clips, if picked as a jingle; starts making them if they're missing."""
        from . import station_id   # numpy: only loaded when station IDs are in use
        if not station_id.wanted(self.cfg):
            return []
        clips = station_id.available(self.cfg)
        if not clips:
            station_id.ensure(self.cfg)
        return clips

    def mention_station(self, kind: str) -> bool:
        """Counted here, not left to the AI: it writes each break without seeing the others.
        The first break, every Nth after it, and every farewell and arrival say the name."""
        if not self.cfg.station.name:
            return False
        n = self.breaks_written
        self.breaks_written += 1
        return bool(kind) or n % max(1, self.cfg.station.every) == 0

    def mention_time(self, kind: str, now: datetime | None = None) -> bool:
        """At most once an hour (and in every farewell and arrival), like a real time check."""
        hour = f"{now or datetime.now():%Y-%m-%d %H}"
        if kind or hour != self.clock_hour:
            self.clock_hour = hour
            return True
        return False

    # ---------- timing ----------

    @property
    def _ducking(self) -> bool:
        return self.cfg.brk.transition == "duck"

    @property
    def _jingle(self) -> bool:
        return self.cfg.brk.transition == "jingle"

    @property
    def _jingle_fade(self) -> bool:
        """Jingle mode with the fades: out before the break, the next song back in after."""
        return self._jingle and self.cfg.brk.jingle_fade

    def _lead_ms(self) -> int:
        """Worst-case time before the song's end at which the break starts."""
        b = self.cfg.brk
        if self._ducking:
            return b.max_seconds * 500 + b.fade_down_ms
        # jingle mode: the fade ends a little before lead_ms, so a player whose position runs
        # slightly behind doesn't reach the next song while we fade
        return b.lead_ms + (b.fade_down_ms + JINGLE_MARGIN_MS if self._jingle_fade else 0)

    def _final_at(self) -> int:
        return max(FINAL_CHECK_AT_MS, self._lead_ms() + 4000)

    def _min_regen(self) -> int:
        return max(MIN_REGEN_MS, self._final_at() + 7000)

    def _recheck_at(self) -> int:
        return max(RECHECK_AT_MS, self._min_regen() + 10_000)

    def _queue(self) -> tuple[Track | None, list[Track]]:
        return self.spotify.queue()

    # ---------- main loop ----------

    def run(self) -> None:
        n = self.cfg.brk.every_n_tracks
        log.info("Radio host on air%s: break every %d track%s, language %s, model %s",
                 " (DRY RUN)" if self.dry_run else "", n, "s" if n != 1 else "",
                 self.cfg.host.language,
                 self.cfg.llm.model if self.cfg.llm.provider == "anthropic"
                 else f"{self.cfg.llm.ollama_model} (Ollama)")
        last_error, next_recover = None, 0.0
        try:
            while not self._stop.is_set():
                try:
                    if time.monotonic() >= next_recover:   # a volume still owed (Spotify was closed)
                        next_recover = time.monotonic() + 10
                        Ducker.recover()
                    self.tick()
                    last_error = None
                except Exception as e:  # keep the loop going; log each new error once
                    self.last_state = None   # don't show a stale track as if all is well
                    tb = traceback.extract_tb(e.__traceback__)[-1]
                    where = (type(e), tb.filename, tb.lineno)   # not repr: messages vary per call
                    if where != last_error:
                        last_error = where
                        log.exception("Error in the main loop; carrying on")
                self._stop.wait(TICK)
            log.info("Off air.")
        finally:
            if not self.dry_run:
                self._record_air()
            if self.clip:
                self.clip.stop()
            self.pool.shutdown(wait=False, cancel_futures=True)

    def tick(self) -> None:
        try:
            state = self.player.state()
        except PlayerUnavailable as e:
            if self._unavailable_since is None:
                self._unavailable_since = time.monotonic()
                log.warning("Player not reachable (%s); waiting for it to come back", e)
            self.last_state = None
            self._stop.wait(2)
            return
        if self._unavailable_since is not None:
            log.info("Player reachable again")
            self._unavailable_since = None
        self.last_state = state
        if state is None or state.track is None:
            return

        if not state.track.same_as(self.cur):
            self.on_track_change(state)
        else:
            self.cur_max_pos = max(self.cur_max_pos, state.position_ms)
        self.was_playing = state.playing

        if self.counter + 1 < self.cfg.brk.every_n_tracks and not self.force_break:
            return  # no break after this track
        if self.plan is None:
            self.plan = Plan(for_track=state.track)
            log.info("Break due after this track (%s); shuffle=%s", state.track, state.shuffle)
        self._follow_handover(self.plan, state)
        self.step_plan(state)

        p = self.plan
        if not state.playing or p.done or p.cancelled:
            return
        brk = p.ready
        if self._ducking and not p.pause_instead and brk and p.verified:
            start_at = brk.seconds * 500 + self.cfg.brk.fade_down_ms  # next song starts mid-clip
            if state.remaining_ms <= start_at:
                if state.duration_ms < start_at + 5000:
                    p.pause_instead = True
                    log.info("Song too short to talk over; pausing for this break")
                elif not self.dry_run and not self.make_ducker().available():
                    p.pause_instead = True
                    log.info("Can't lower the player's volume (music not on this computer?); "
                             "pausing for this break")
                else:
                    self.do_transition(state, brk)
                    self._after_break(p)
                    return
        if self._jingle_fade and not p.pause_instead and brk and p.verified \
                and state.remaining_ms <= self._lead_ms():
            if self.dry_run or self.make_ducker(0).available():
                self.do_break(state, brk, fade=True)
                self._after_break(p)
                return
            p.pause_instead = True
            log.info("Can't lower the player's volume (music not on this computer?); "
                     "pausing without the fade for this break")
        if state.remaining_ms <= self.cfg.brk.lead_ms:
            if p.verified and brk:
                self.do_break(state, brk)
                self._after_break(p)
            else:
                self.cancel(p, "break not ready/verified when the track ended", "late")

    def on_track_change(self, state: PlayerState) -> None:
        prev, played = self.cur, self.cur_max_pos
        new = state.track
        if prev is not None and not self.cur_counted:
            if played >= self.cfg.brk.min_played_seconds * 1000:
                self.counter += 1
                log.debug("Counted %s (played %ds)", prev, played // 1000)
            else:
                log.info("Not counted %s (played only %ds)", prev, played // 1000)

        p = self.plan
        if self.last_break_for is not None:
            if new.same_as(self.last_break_for):
                log.info("Prediction matched: break introduced %s", new)
            else:
                log.warning("Break introduced %s but %s is playing", self.last_break_for, new)
            self.last_break_for = None
        elif (p and not p.done and not p.cancelled and p.ready and p.next
              and new.same_as(p.next) and state.playing and self.was_playing
              and state.position_ms < LATE_BREAK_MS and not self.dry_run):
            log.info("Missed the pre-end pause; doing the break at the start of %s", new)
            self.do_break(state, p.ready, late=True)
            self._after_break(p)
        elif p and not p.done:
            if p.next and not new.same_as(p.next):
                self.cancel(p, f"{new} started instead of {p.next}")
            elif not p.cancelled:
                self.cancel(p, "track changed before the break")

        self.plan = None
        self.cur = new
        self.cur_max_pos = state.position_ms
        self.cur_counted = False
        log.info("Now playing: %s [%s] (%d/%d toward next break)", new,
                 _fmt(state.duration_ms), self.counter, self.cfg.brk.every_n_tracks)

    def cancel(self, p: Plan, reason: str, why: str = "music") -> None:
        """why: the reason's group for the statistics (stats.SKIPS), never the song names."""
        if not p.cancelled:
            p.cancelled = reason
            log.info("Skipping break: %s", reason)
            stats.record("skipped", why=why)

    # ---------- planning ----------

    def _submit_check(self, p: Plan, kind: str) -> None:
        p.check_kind = kind
        p.check = self.pool.submit(self._queue)

    def step_plan(self, state: PlayerState) -> None:
        p = self.plan
        if p.done or p.cancelled:
            return
        now = time.monotonic()
        rem = state.remaining_ms

        if p.gen and p.gen.done() and p.gen.exception():
            e = p.gen.exception()
            log.debug("generation error", exc_info=e)
            self.cancel(p, f"generating the break failed: {type(e).__name__}: {e}", "error")
            return

        if p.check is not None:
            if p.check.done():
                self._handle_check(p, state)
            return

        if now < p.retry_at:
            return
        if p.next is None:
            self._submit_check(p, "initial")
        elif not p.rechecked and self._min_regen() < rem <= self._recheck_at():
            p.rechecked = True
            self._submit_check(p, "recheck")
        elif not p.final_checked and rem <= self._final_at():
            p.final_checked = True
            self._submit_check(p, "final")

    def _handle_check(self, p: Plan, state: PlayerState) -> None:
        kind, fut = p.check_kind, p.check
        p.check = None
        rem = state.remaining_ms

        def retry(delay: float, why: str) -> None:
            if kind == "final" and rem < self._lead_ms() + delay * 1000:
                self.cancel(p, f"final queue check failed ({why})", "error")
                return
            log.debug("queue check (%s) retry in %.1fs: %s", kind, delay, why)
            p.retry_at = time.monotonic() + delay
            if kind == "recheck":
                p.rechecked = False
            if kind == "final":
                p.final_checked = False

        try:
            api_cur, queue = fut.result()
        except RateLimited as e:
            return retry(e.retry_after, "rate limited")
        except SpotifyError as e:
            log.warning("Queue check failed: %s", e)
            return retry(5.0, str(e))
        except Exception as e:  # keep the music going no matter what
            log.warning("Queue check crashed: %s", e)
            return retry(5.0, str(e))

        if api_cur is None or not api_cur.same_as(p.for_track):
            return retry(1.5, f"Web API still reports {api_cur}")  # API lags right after a change
        nxt = queue[0] if queue else None
        if nxt is None:
            return self.cancel(p, "queue is empty")
        if nxt.uri and not nxt.uri.startswith("spotify:track:"):
            return self.cancel(p, f"next item is not a song ({nxt.uri})")

        if p.next is not None and nxt.same_as(p.next):
            if kind == "final":
                p.verified = True
                log.debug("Final check OK: next is %s", nxt)
            return
        if p.next is not None:
            log.info("Queue changed: next is now %s (was %s)", nxt, p.next)
        if rem < self._min_regen():
            if p.next is None:
                return self.cancel(p, "too little time left to prepare a break", "late")
            return self.cancel(p, f"queue changed to {nxt} too late to regenerate")
        p.next = nxt
        p.verified = False
        log.info("Up next: %s%s — preparing break", nxt,
                 f" ({nxt.year})" if nxt.year else "")
        if p.kind is None:   # a regenerated break keeps its kind
            self._decide_kind(p)
        p.gen = self.pool.submit(self.generate, nxt, p.for_track, p.kind, p.other_host)

    # ---------- DJ rotation ----------

    def _next_host(self) -> str:
        names = list(self.cfg.host.profiles)
        return names[(names.index(self.cfg.host.name) + 1) % len(names)]

    def request_handover(self, name: str) -> None:
        """Called by the app: `name` takes over after a farewell break; the current host cancels."""
        self.handover_to = None if name == self.cfg.host.name else name
        if self.handover_to is None:
            log.info("Handover cancelled: %s stays on the mic", name or "Unnamed host")
        else:
            log.info("%s takes over after the next break", name or "Unnamed host")

    def _decide_kind(self, p: Plan) -> None:
        p.wanted = self.handover_to
        p.kind, p.other_host = self._break_kind()

    def _follow_handover(self, p: Plan, state: PlayerState) -> None:
        """The handover was picked or changed after this break was written: rewrite it."""
        if p.kind in (None, "arrival") or p.done or p.cancelled or p.wanted == self.handover_to:
            return
        if state.remaining_ms > self._min_regen():
            log.info("Host change: rewriting the next break")
            self._decide_kind(p)
            p.gen = self.pool.submit(self.generate, p.next, p.for_track, p.kind, p.other_host)
        elif p.kind == "farewell":   # it names the wrong host
            self.cancel(p, "host change came too late to rewrite the farewell", "handover")
        else:
            p.wanted = self.handover_to   # too late: the farewell is the break after this one

    def _break_kind(self) -> tuple[str, str]:
        r = self.cfg.rotation
        if self.arriving_from is not None:
            return "arrival", self.arriving_from
        if self.handover_to is not None and self.handover_to in self.cfg.host.profiles:
            return "farewell", self.handover_to
        if (r.enabled and len(self.cfg.host.profiles) >= 2
                and time.monotonic() - self.on_mic_since >= r.minutes * 60):
            return "farewell", self._next_host()
        return "", ""

    def _after_break(self, p: Plan) -> None:
        """A farewell that played hands over; a skipped one is simply written again next time."""
        if not p.done:
            return
        if p.kind == "arrival":
            self.arriving_from = None
            self.on_mic_since = time.monotonic()   # the rotation timer starts now
        elif p.kind == "farewell":
            self.hand_over(p.other_host)

    def hand_over(self, name: str) -> None:
        """The next host takes the mic: their persona and voice, without restarting the loop."""
        old = self.cfg.host.name
        if not self.dry_run:
            self._record_air()
        switch_host(self.cfg, name)
        try:
            self.writer = ScriptWriter(self.cfg.llm, self.cfg.host, self.cfg.brk,
                                       self.cfg.station.name)
            if self.tts is not None:
                self.tts = build_tts(self.cfg.tts, self.cfg.host.language)
        except Exception as e:  # keep the music going; the old voice stays
            log.warning("Handover: couldn't set up %s fully: %s", name or "Unnamed host", e)
        self.on_mic_since = time.monotonic()
        self.arriving_from, self.handover_to = old, None
        self.handovers += 1
        log.info("Rotation: %s hands over to %s", old or "Unnamed host", name or "Unnamed host")
        if self.cfg.source is not None:   # so the app and a restart agree on who's on air
            try:
                saved = load_config(self.cfg.source)
                switch_host(saved, name)
                save_config(saved)
            except (OSError, ValueError, KeyError) as e:   # KeyError: deleted in the app meanwhile
                log.warning("Couldn't save the new host: %s", e)

    def _record_played(self, p: Plan) -> None:
        stats.record("played", host=self.cfg.host.name, type=p.kind or "",
                     transition=self.cfg.brk.transition)

    def _record_air(self) -> None:
        """Time on air for the host on the mic, at a handover and when going off air."""
        now = time.monotonic()
        stats.record("air", host=self.cfg.host.name, s=round(now - self.air_since))
        self.air_since = now

    # ---------- the break ----------

    def do_transition(self, state: PlayerState, brk: Break) -> None:
        """Talk over the end of this song and the start of the next one: lower the music,
        play the clip (the next song starts by itself halfway through), raise the music."""
        p = self.plan
        if self.dry_run:
            p.done, self.force_break, self.counter, self.cur_counted = True, False, 0, True
            log.info("[dry run] Would lower the music now and introduce %s over it", brk.next)
            return
        ducker = self.make_ducker()
        if not ducker.duck(self.cfg.brk.fade_down_ms):
            p.pause_instead = True   # the stream vanished; pause at the end instead
            return
        p.done, self.force_break, self.counter, self.cur_counted = True, False, 0, True
        self._record_played(p)
        log.info("ON AIR over the music: introducing %s", brk.next)
        ending, coming = state.track, brk.next
        user_paused = False
        try:
            self.clip.start(brk.audio)
            self.talk_ends_at = time.monotonic() + brk.seconds
            self.talking = brk.next
            while self.clip.running():
                time.sleep(0.2)
                ducker.hold()
                if self._stop.is_set():
                    self.clip.stop()
                    break
                try:
                    s = self.player.state()
                except PlayerUnavailable:
                    continue
                if s is None or s.track is None:
                    continue
                if s.status == "Paused":
                    log.info("You paused; stopping the break")
                    self.clip.stop()
                    user_paused = True
                    break
                if not (s.track.same_as(ending) or s.track.same_as(coming)):
                    log.info("You changed the song; stopping the break")
                    self.clip.stop()
                    break
            if err := self.clip.failed():
                log.warning("Clip playback failed: %s", err)
            self.last_break_for = coming
        except Exception:
            self.clip.stop()
            raise
        finally:   # never leave the music lowered, whatever went wrong
            self.talking = None
            ducker.restore(300 if user_paused else self.cfg.brk.fade_up_ms)
        log.info("Back to the music")

    def _wait_until_paused(self, polls: int = 10) -> None:
        """Spotify on macOS (AppleScript) keeps reporting "Playing" for up to ~1 s after a pause;
        MPRIS reports "Paused" at once, so on Linux this returns on the first poll. Without it the
        break would take the stale status for the user pressing play and stop the clip."""
        for _ in range(polls):
            try:
                s = self.player.state()
            except PlayerUnavailable:
                s = None
            if s is not None and not s.playing:
                return
            time.sleep(0.2)

    def _state_or_none(self) -> PlayerState | None:
        try:
            return self.player.state()
        except PlayerUnavailable:
            return None

    def _still_playing(self, expected: Track) -> bool:
        try:
            s = self.player.state()
        except PlayerUnavailable:
            return True   # can't tell; pausing will fail too if it's really gone
        return s is not None and s.playing and s.track is not None and s.track.same_as(expected)

    def _watch_paused(self, expected: Track) -> str:
        """Wait for the current sound while the music is paused: "" when it ended,
        "stop" when we're shutting down, "user" when the user took over playback."""
        try:
            while self.clip.running():
                time.sleep(0.2)
                if self._stop.is_set():
                    log.info("Stopping: ending the break early")
                    self.clip.stop()
                    return "stop"
                try:
                    s = self.player.state()
                except PlayerUnavailable:
                    continue
                if s is None:
                    continue
                if s.playing or (s.track and not s.track.same_as(expected)):
                    log.info("You took over playback; stopping the break")
                    self.clip.stop()
                    return "user"
            return ""
        finally:
            if err := self.clip.failed():
                log.warning("Clip playback failed: %s", err)

    def do_break(self, state: PlayerState, brk: Break, late: bool = False,
                 fade: bool = False) -> None:
        p = self.plan
        p.done = True
        self.force_break = False
        self.counter = 0
        if not late:
            self.cur_counted = True  # the ending track belongs to the cycle we just closed
        if self.dry_run:
            log.info("[dry run] Would pause now and introduce %s", brk.next)
            return
        self._record_played(p)

        expected = state.track  # the track that must stay loaded while we talk
        b = self.cfg.brk
        ids = self._station_ids() if self._jingle else []
        intro, outro = ((pick_jingle(b.jingle_start, "start", ids),
                         pick_jingle(b.jingle_end, "end", ids))
                        if self._jingle else (None, None))
        sounds = [x for x in (intro, brk.audio, outro) if x]
        ducker = self.make_ducker(0) if fade else None   # jingle mode: fade out to silence first
        if ducker and not ducker.duck(self.cfg.brk.fade_down_ms):
            ducker = None   # the stream vanished: just pause
        quiet = False       # paused at silence: the next song fades back in after the break
        try:
            if ducker and not self._still_playing(expected):
                now = self._state_or_none()
                if not (now and now.playing and now.track and now.track.same_as(brk.next)
                        and now.position_ms < LATE_BREAK_MS):
                    log.info("You paused or changed the song during the fade; skipping the break")
                    return
                log.info("The song ended during the fade; breaking at the start of %s", brk.next)
                late, expected = True, now.track
            self.player.pause()
            if late:
                self.player.seek_start()
            quiet = ducker is not None
        except PlayerUnavailable as e:
            log.warning("Could not pause (%s); skipping break", e)
            return
        finally:
            if ducker and not quiet:
                ducker.restore(0)   # skipped: the volume back to normal right away
        faded_in = False
        try:
            faded_in = self._talk(brk, sounds, expected, late, ducker)
        except Exception:   # the break broke after the pause: never leave Spotify paused
            self.clip.stop()
            self.talking = None
            self._resume(expected)
            raise
        finally:
            if ducker and not faded_in:
                ducker.restore(0)   # never leave the music silent (you pressed play, we quit…)

    def _resume(self, expected: Track) -> None:
        """Press play again, unless the user already took over playback."""
        try:
            s = self.player.state()
            if s is not None and s.status == "Paused" and s.track and s.track.same_as(expected):
                self.player.play()
        except Exception as e:  # noqa: BLE001
            log.error("Could not resume playback (%s) — press play in Spotify", e)

    def _talk(self, brk: Break, sounds: list, expected: Track, late: bool, ducker) -> bool:
        """Play the break's sounds while paused, then resume. True if the next song was faded
        back in (jingle mode with fades)."""
        log.info("ON AIR: introducing %s", brk.next)
        # how long each sound plays (jingles can be MP3 etc.); the countdown is reset at the
        # start of each one, so gaps between them don't add up
        lengths = [brk.seconds if x is brk.audio else sound_seconds(x) for x in sounds]
        self.clip.start(sounds[0])
        self.talk_ends_at = time.monotonic() + sum(lengths)
        self.talking = brk.next

        time.sleep(0.3)  # let the pause land before reading status
        self._wait_until_paused()
        outcome = self._watch_paused(expected)
        for i, sound in enumerate(sounds[1:], 1):
            if outcome:
                break
            self.clip.start(sound)
            self.talk_ends_at = time.monotonic() + sum(lengths[i:])
            outcome = self._watch_paused(expected)
        self.talking = None
        user_took_over = outcome == "user"

        self.last_break_for = None if late else brk.next
        if user_took_over:
            return False
        for attempt in range(3):
            try:
                s = self.player.state()
                if s is not None and s.status == "Paused" and s.track.same_as(expected):
                    self.player.play()
                if ducker:
                    for _ in range(8):   # a player that opens a new stream on play: keep it silent
                        time.sleep(0.06)
                        ducker.hold()
                    ducker.restore(self.cfg.brk.fade_up_ms)   # and fade the next song in
                log.info("Back to the music")
                return ducker is not None
            except PlayerUnavailable as e:
                log.warning("Resume attempt %d failed: %s", attempt + 1, e)
                time.sleep(1)
        log.error("Could not resume playback — press play in Spotify")
        return False

