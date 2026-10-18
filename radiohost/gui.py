"""GTK4 / libadwaita app: on-air control, live status, log, settings, voice picker."""

from __future__ import annotations

import logging
import os
import signal
import sys
import threading
import time
from collections import deque
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from .audio import AudioError, ClipPlayer, pick_jingle, sound_seconds  # noqa: E402
from .config import (DEFAULT_PERSONALITY, LANGUAGES, Config, add_host, delete_host,  # noqa: E402
                     env_file, load_config, save_config, switch_host, update_host, voice_engine)
from .ducking import Ducker  # noqa: E402
from .models import _fmt  # noqa: E402
from .spotify_api import NotAuthorized, SpotifyClient  # noqa: E402
from . import voices as voice_catalog  # noqa: E402
from . import station_id  # noqa: E402
from . import stats  # noqa: E402
from .tts import CharBudget  # noqa: E402

APP_ID = "dev.zavoram.RadioHost"
log = logging.getLogger("radiohost")

CLAUDE_CHOICES = [
    ("anthropic:claude-sonnet-5", "Claude Sonnet 5", "Recommended · about $0.002 per break"),
    ("anthropic:claude-haiku-4-5", "Claude Haiku 4.5", "Cheaper · a bit plainer"),
    ("anthropic:claude-opus-5", "Claude Opus 5", "Most capable · about 2.5× the cost"),
]
REPO = "https://github.com/matyas-zavora/ai-radio-host"
CONTACT_LINKS = [
    ("Project page", "Source code, documentation and news", REPO),
    ("Report a bug", "Something doesn't work? Tell me on GitHub", f"{REPO}/issues/new?template=bug_report.yml"),
    ("Suggest an idea", "Share it in Discussions, where others can upvote it",
     f"{REPO}/discussions/new?category=ideas"),
    ("Check for updates", "Latest releases and what's new", f"{REPO}/releases"),
]
CREDITS = [
    ("Made with", "Vibecoded: designed by Matyáš Závora, code written by Claude (Claude Code)"),
    ("Facts", "Wikipedia and MusicBrainz"),
    ("Voices", "Google Cloud Text-to-Speech and Piper"),
    ("Scripts", "Claude by Anthropic, or Ollama"),
    ("Music", "Spotify. Not affiliated with or endorsed by Spotify"),
]


def app_version() -> str:
    try:
        from importlib.metadata import version
        return version("ai-radio-host")
    except Exception:  # noqa: BLE001 - running from an unusual checkout
        return "dev"


LOCAL_NOTE = "Free and private (Ollama) · invents facts more often, weak in Czech"
LANG_CODES = list(LANGUAGES)

# The studio light: grey OFF, green READY (on air, waiting), red pulsing ON AIR (talking).
CSS = """
.onair-sign {
  min-width: 280px;
  border-radius: 14px;
  padding: 14px 40px;
  font-size: 34px;
  font-weight: 900;
  letter-spacing: 8px;
  border: 3px solid;
  transition: background-color 250ms, color 250ms, border-color 250ms, box-shadow 250ms;
}
.onair-sign.off {
  background-color: #2b2b2b;
  color: #7c7c7c;
  border-color: #3d3d3d;
}
.onair-sign.ready {
  background-color: #16843a;
  color: #effff3;
  border-color: #3fd36b;
  text-shadow: 0 0 8px #b9ffd0;
  box-shadow: 0 0 18px 3px alpha(#2bd45f, 0.40), inset 0 0 12px alpha(white, 0.15);
}
.onair-sign.live {
  background-color: #d8150c;
  color: #fff6f0;
  border-color: #ff5a40;
  text-shadow: 0 0 10px #ffc9b8;
  animation: onair-pulse 1.6s ease-in-out infinite;
}
@keyframes onair-pulse {
  0%, 100% { box-shadow: 0 0 16px 3px alpha(#ff2a14, 0.45), inset 0 0 14px alpha(white, 0.18); }
  50%      { box-shadow: 0 0 38px 12px alpha(#ff2a14, 0.85), inset 0 0 18px alpha(white, 0.30); }
}
.onair-caption { margin-top: 10px; }
.onair-sign .timer { font-size: 20px; letter-spacing: 3px; font-weight: 800; }
"""


def _combo(title: str, items: list[str], current: str, labels: list[str] | None = None):
    if current not in items:
        items = items + [current]
        if labels:
            labels = labels + [current]
    row = Adw.ComboRow(title=title, model=Gtk.StringList.new(labels or items))
    row.set_selected(items.index(current))
    row.items = items
    return row


def _spin(title: str, lo: float, hi: float, step: float, value: float, subtitle: str = ""):
    row = Adw.SpinRow.new_with_range(lo, hi, step)
    row.set_title(title)
    if subtitle:
        row.set_subtitle(subtitle)
    row.set_value(value)
    return row


class GuiLogHandler(logging.Handler):
    def __init__(self, sink):
        super().__init__()
        self.sink = sink
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))

    def emit(self, record):
        try:
            GLib.idle_add(self.sink, self.format(record))
        except Exception:  # noqa: BLE001 - never let logging break the host
            pass


class Window(Adw.ApplicationWindow):
    def __init__(self, app: "App"):
        super().__init__(application=app, title="AI Radio Host")
        self.app = app
        self.set_default_size(760, 820)
        self.cfg: Config = load_config()
        self.clip: ClipPlayer | None = None
        self.vol_adj: Gtk.Adjustment | None = None   # shared by the volume sliders
        self._volume_save = 0
        self._sample_playing, self._sample_gen = False, 0   # voice samples, stopped on switching
        self.history_rows: list[Gtk.Widget] = []
        self.history_len = (0, 0)
        self._handovers_seen = 0

        self.toasts = Adw.ToastOverlay()
        stack = Adw.ViewStack()
        stack.add_titled_with_icon(self._build_onair(), "onair", "On Air", "media-playback-start-symbolic")
        stack.add_titled_with_icon(self._build_host(), "host", "Host", "audio-input-microphone-symbolic")
        stack.add_titled_with_icon(self._build_settings(), "settings", "Settings", "emblem-system-symbolic")
        stack.add_titled_with_icon(self._build_stats(), "stats", "Stats", "power-profile-performance-symbolic")
        stack.add_titled_with_icon(self._build_log(), "log", "Log", "utilities-terminal-symbolic")
        stack.add_titled_with_icon(self._build_contact(), "contact", "Contact", "help-about-symbolic")
        self.toasts.set_child(stack)
        stack.connect("notify::visible-child", lambda *_: self._stop_sample())
        stack.connect("notify::visible-child-name",
                      lambda s, _p: s.get_visible_child_name() == "stats" and self._refresh_stats())

        header = Adw.HeaderBar()
        header.set_title_widget(Adw.ViewSwitcher(stack=stack, policy=Adw.ViewSwitcherPolicy.WIDE))
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(self.toasts)
        self.set_content(view)

        self.connect("close-request", self._on_close)
        GLib.timeout_add(250, self._refresh)
        self._station_ids()
        from .setup_wizard import setup_needed
        if setup_needed():
            GLib.idle_add(lambda: self.open_setup() and False)
        else:
            self._check_updates()

    def open_setup(self) -> None:
        from .setup_wizard import SetupWizard

        def finished(go_on_air: bool) -> None:
            self.cfg = load_config()
            self._refresh_accounts()
            self.lang.set_selected(self.lang.items.index(self.cfg.host.language))
            self.h_name.set_text(self.cfg.host.name)
            self.h_personality.set_text(self.cfg.host.personality)
            self._fill_hosts()
            self._load_ollama_models()
            self._load_voices()
            if go_on_air and not self.app.running:
                self.onair.set_active(True)
        SetupWizard(finished).present(self)

    # ---------- updates ----------

    def _check_updates(self) -> None:
        from . import updates
        cfg, current = self.cfg, app_version()

        def work():
            try:
                rel = updates.check(cfg, current)
            except Exception as e:  # noqa: BLE001 - offline is normal
                log.info("Update check failed: %s", e)
                return
            if rel:
                GLib.idle_add(lambda: self._offer_update(rel) and False)
        threading.Thread(target=work, daemon=True).start()

    def _offer_update(self, rel) -> None:
        from . import updates
        mode = updates.install_mode()
        notes = rel.notes if len(rel.notes) <= 600 else rel.notes[:600].rsplit(" ", 1)[0] + "…"
        dialog = Adw.AlertDialog(
            heading=f"AI Radio Host {rel.version} is available",
            body=f"You have {app_version()}. Your settings and keys are kept.\n\n{notes}".strip())
        dialog.add_response("later", "Later")
        dialog.add_response("skip", "Skip This Version")
        if mode == "unknown":
            dialog.add_response("open", "Open Release Page")
            dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
        else:
            dialog.add_response("update", "Update Now")
            dialog.set_response_appearance("update", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_close_response("later")

        def on_response(_d, response):
            if response == "skip":
                cfg = load_config()
                cfg.updates.skip_version = rel.version
                save_config(cfg)
            elif response == "open":
                Gtk.UriLauncher.new(rel.url).launch(self, None, None, None)
            elif response == "update":
                self._run_update(rel, mode)
        dialog.connect("response", on_response)
        dialog.present(self)

    def _run_update(self, rel, mode: str) -> None:
        from . import updates
        busy = Adw.Toast(title=f"Updating to {rel.version}…", timeout=0)
        self.toasts.add_toast(busy)

        def work():
            try:
                msg, err = updates.perform_update(rel, mode), None
            except Exception as e:  # noqa: BLE001
                msg, err = None, str(e)
            GLib.idle_add(lambda: (busy.dismiss(), self._update_done(rel, msg, err)) and False)
        threading.Thread(target=work, daemon=True).start()

    def _update_done(self, rel, msg: str | None, err: str | None) -> None:
        if err:
            log.error("Update failed: %s", err)
            dialog = Adw.AlertDialog(heading="Update failed", body=err)
            dialog.add_response("close", "Close")
            dialog.add_response("open", "Open Release Page")
            dialog.connect("response", lambda _d, r: r == "open" and Gtk.UriLauncher.new(
                rel.url).launch(self, None, None, None))
        else:
            log.info(msg)
            on_air = "\n\nIf the host is talking, the restart waits until it's done." \
                if self.app.running else ""
            dialog = Adw.AlertDialog(heading=f"Updated to {rel.version}",
                                     body=f"{msg} Restart the app to use it.{on_air}")
            dialog.add_response("later", "Later")
            dialog.add_response("restart", "Restart Now")
            dialog.set_response_appearance("restart", Adw.ResponseAppearance.SUGGESTED)
            dialog.connect("response", lambda _d, r: r == "restart" and self.app.restart())
        dialog.present(self)

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast.new(GLib.markup_escape_text(text)))

    def _clip(self) -> ClipPlayer | None:
        if self.clip is None:
            try:
                self.clip = ClipPlayer(self.cfg.audio_command, int(self.volume.get_value()))
            except AudioError as e:
                self.toast(str(e))
        return self.clip

    # ---------- On Air ----------

    def _build_onair(self):
        page = Adw.PreferencesPage()

        self.sign = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, halign=Gtk.Align.CENTER,
                            css_classes=["onair-sign", "off"])
        self.sign_text = Gtk.Label(label="OFF")
        self.sign_timer = Gtk.Label(label="\u00a0", css_classes=["timer"])  # keeps the height
        self.sign.append(self.sign_text)
        self.sign.append(self.sign_timer)
        self.clip_ends_at = 0.0
        self.sign_caption = Gtk.Label(label="", halign=Gtk.Align.CENTER, wrap=True,
                                      justify=Gtk.Justification.CENTER,
                                      css_classes=["dim-label", "onair-caption"])
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=24, margin_bottom=12)  # room for the glow
        # who's on the mic (follows rotation and handovers when the new host actually takes over)
        self.mic_label = Gtk.Label(halign=Gtk.Align.CENTER, css_classes=["title-4"])
        self.mic_next = Gtk.Label(halign=Gtk.Align.CENTER, visible=False,
                                  css_classes=["dim-label", "caption"])
        mic = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_bottom=20)  # glow room
        mic.append(self.mic_label)
        mic.append(self.mic_next)
        box.append(mic)
        box.append(self.sign)
        box.append(self.sign_caption)
        self.break_btn = Gtk.Button(label="Break after this song", halign=Gtk.Align.CENTER,
                                    margin_top=12, css_classes=["pill"], sensitive=False,
                                    tooltip_text="The host talks at the end of the current song")
        self.break_btn.connect("clicked", lambda _b: self.app.request_break())
        box.append(self.break_btn)
        g = Adw.PreferencesGroup()
        g.add(box)
        page.add(g)

        g = Adw.PreferencesGroup(description="Edit hosts, voices, language and AI model on the Host tab.")
        self.onair = Adw.SwitchRow(title="On air", subtitle="Off")
        self.onair.connect("notify::active", self._on_onair_toggled)
        # quick host switch; the same list as on the Host tab
        self.oa_drop = Gtk.DropDown(valign=Gtk.Align.CENTER)
        self.oa_drop.connect("notify::selected", lambda d, _p: self._on_host_changed(d))
        self.oa_host = host_row = Adw.ActionRow(title="Host")
        host_row.add_suffix(self.oa_drop)
        vol_row = Adw.ActionRow(title="Voice volume")
        vol_row.add_suffix(self._volume_scale())
        g.add(self.onair)
        g.add(host_row)
        g.add(vol_row)
        page.add(g)

        g = Adw.PreferencesGroup(title="Now")
        self.row_track = Adw.ActionRow(title="Now playing", subtitle="—")
        self.row_count = Adw.ActionRow(title="Toward next break", subtitle="—")
        self.row_next = Adw.ActionRow(title="Next break", subtitle="—")
        self.row_next.set_subtitle_lines(3)
        self.row_player = Adw.ActionRow(title="Player", subtitle="—")
        for w in (self.row_track, self.row_count, self.row_next, self.row_player):
            g.add(w)
        page.add(g)

        self.history_group = Adw.PreferencesGroup(
            title="Breaks", description="Every break since the app opened, newest first.")
        page.add(self.history_group)
        return page

    def _on_onair_toggled(self, row, _pspec):
        if row.get_active() and not self.app.running:
            self.cfg = load_config()
            error = self.app.start_host(self.cfg)
            if error:
                self.toast(error)
                row.set_active(False)
        elif not row.get_active() and self.app.running:
            self.app.stop_host()

    def _update_sign(self, host, running: bool) -> None:
        talking = host.talking if (host is not None and running) else None
        replaying = self.clip is not None and self.clip.running()
        lit = talking is not None or replaying
        if self.app.tray is not None:
            if talking is not None:
                self.app.tray.update("live", f"ON AIR: introducing {talking}")
            elif running:
                st = host.last_state
                now = f"\n{st.track}" if st and st.track else ""
                self.app.tray.update("on", "On air" + now)
            else:
                self.app.tray.update("off", "Off air")
        state = "live" if lit else "ready" if running else "off"
        if not self.sign.has_css_class(state):
            for cls in ("off", "ready", "live"):
                self.sign.remove_css_class(cls)
            self.sign.add_css_class(state)
            self.sign_text.set_label({"off": "OFF", "ready": "READY", "live": "ON AIR"}[state])
        timer = ""
        if talking is not None:
            timer = _fmt(host.talk_remaining_ms())
        elif replaying:
            timer = _fmt(max(0, int((self.clip_ends_at - time.monotonic()) * 1000)))
        elif running:
            eta = host.break_eta()
            if eta and eta[0] == "songs":
                timer = f"{eta[1]} song{'s' if eta[1] != 1 else ''}"
            elif eta and eta[0] == "ms":
                timer = _fmt(eta[1])
            elif eta and eta[0] == "skipped":
                timer = "skipped"
        timer = timer or "\u00a0"   # no-break space: the sign keeps its height when empty
        if self.sign_timer.get_label() != timer:
            self.sign_timer.set_label(timer)
        if talking is not None:
            caption = f"Introducing {talking}"
        elif replaying:
            caption = "Playing a sample"
        elif running:
            caption = "Waiting for the next break. The sign turns red when the host talks."
        else:
            caption = "Turn on air below to start"
        if self.sign_caption.get_label() != caption:
            self.sign_caption.set_label(caption)

    def _refresh(self) -> bool:
        if self.app.window is not self:
            return False  # replaced (e.g. after a reset): stop this timer
        host = self.app.host
        running = self.app.running
        self._update_sign(host, running)
        if not running:
            self.break_btn.set_sensitive(False)
            self.break_btn.set_label("Break after this song")
        elif host.force_break:
            self.break_btn.set_sensitive(False)
            self.break_btn.set_label("Break requested")
        elif host.break_due:
            self.break_btn.set_sensitive(False)
            self.break_btn.set_label("Break after this song")
        else:
            self.break_btn.set_sensitive(host.talking is None)
            self.break_btn.set_label("Break after this song")
        if self.onair.get_active() != running:
            self.onair.set_active(running)
        if not running:
            self.onair.set_subtitle("Off")
        else:
            self.onair.set_subtitle("Breaks are on")

        if host is not None:
            st = host.last_state
            if st and st.track:
                icon = "▶" if st.playing else "⏸"
                self.row_track.set_subtitle(
                    f"{icon} {GLib.markup_escape_text(str(st.track))}   "
                    f"{_fmt(st.position_ms)} / {_fmt(st.duration_ms)}")
                self.row_player.set_subtitle(
                    f"{st.backend} · shuffle {'on' if st.shuffle else 'off'}")
            elif running:
                self.row_track.set_subtitle("Waiting for Spotify…")
                self.row_player.set_subtitle("not reachable" if st is None else "nothing loaded")
            n = host.cfg.brk.every_n_tracks
            self.row_count.set_subtitle(f"{min(host.counter, n)} / {n} songs")
            status = host.plan_status() or ("—" if host.counter + 1 < n else "waiting…")
            self.row_next.set_subtitle(GLib.markup_escape_text(status))
            if host.handovers != self._handovers_seen:   # rotation: another host took the mic
                self._handovers_seen = host.handovers
                if host.handovers:
                    self.cfg = load_config()
                    self._show_host()
                    self._load_voices()
        pending = host.handover_to if running else None
        subtitle = "" if pending is None else f"Next: {pending or 'Unnamed host'}"
        for row in (self.h_host, self.oa_host):
            if row.get_subtitle() != subtitle:
                row.set_subtitle(subtitle)
        mic = f"On the mic: {(host.cfg if running else self.cfg).host.name or 'Unnamed host'}"
        if self.mic_label.get_label() != mic:
            self.mic_label.set_label(mic)
        if self.mic_next.get_label() != subtitle:
            self.mic_next.set_label(subtitle)
            self.mic_next.set_visible(bool(subtitle))
        entries = list(self.app.history)
        # rebuild on a new break, and when a break's audio is ready (adds its ▶ button)
        if self._history_key(entries) != self.history_len:
            self._rebuild_history(entries)
        return True

    def _rebuild_history(self, entries: list[dict]) -> None:
        for row in self.history_rows:
            self.history_group.remove(row)
        self.history_rows = []
        for e in reversed(entries):
            songs = f"{e['previous']} → {e['track']}" if e.get("previous") else str(e["track"])
            host = GLib.markup_escape_text(e.get("host") or "Unnamed host")
            row = Adw.ActionRow(title=GLib.markup_escape_text(f"{e['time']} · {songs}"),
                                subtitle=f"<b>{host}:</b> {GLib.markup_escape_text(e['script'])}")
            row.set_subtitle_lines(0)
            row.set_title_lines(2)
            facts = Gtk.Label(label=f"{e['facts']} fact{'s' if e['facts'] != 1 else ''}", css_classes=["dim-label", "caption"])
            if e.get("kind"):
                row.add_suffix(Gtk.Label(label=e["kind"].capitalize(), css_classes=["accent", "caption"]))
            row.add_suffix(facts)
            if e.get("audio") and Path(e["audio"]).exists():
                btn = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER,
                                 tooltip_text="Play this break", css_classes=["flat"])
                btn.connect("clicked", lambda _b, p=e["audio"]: self._play(Path(p)))
                row.add_suffix(btn)
            self.history_group.add(row)
            self.history_rows.append(row)
        self.history_len = self._history_key(entries)

    @staticmethod
    def _history_key(entries: list[dict]) -> tuple:
        # the newest entry, not the count: the history is capped, so its length stops changing
        return (id(entries[-1]) if entries else 0, sum(bool(e["audio"]) for e in entries))

    def _play(self, path: Path, sample: bool = False) -> None:
        clip = self._clip()
        if clip:
            clip.start(path)
            self.clip_ends_at = time.monotonic() + sound_seconds(path)
            self._sample_playing = sample

    def _stop_sample(self) -> None:
        """Stop a voice sample (not a replayed break), including one still being made."""
        self._sample_gen += 1
        if self._sample_playing and self.clip is not None:
            self.clip.stop()
            self._sample_playing = False

    # ---------- Contact ----------

    def _build_contact(self):
        page = Adw.PreferencesPage()
        header = Adw.StatusPage(icon_name="dev.zavoram.RadioHost", title="AI Radio Host",
                                description="You pick the music. It does the talking.\n\n"
                                            f"Version {app_version()} · by Matyáš Závora\n"
                                            "Free and open source (MIT license)")
        g = Adw.PreferencesGroup()
        g.add(header)
        page.add(g)

        g = Adw.PreferencesGroup(title="Get in touch",
                                 description="Bug reports and ideas go through GitHub.")
        for title, subtitle, url in CONTACT_LINKS:
            row = Adw.ActionRow(title=title, subtitle=subtitle, activatable=True)
            row.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
            row.connect("activated", lambda r, u=url: Gtk.UriLauncher.new(u).launch(self, None, None, None))
            g.add(row)
        info = Adw.ActionRow(title="Copy system info",
                             subtitle="App, Python, GTK and player versions, to paste into a bug report",
                             activatable=True)
        info.add_suffix(Gtk.Image(icon_name="edit-copy-symbolic"))
        info.connect("activated", lambda *_: self._copy_system_info())
        g.add(info)
        page.add(g)

        g = Adw.PreferencesGroup(title="Credits")
        for title, subtitle in CREDITS:
            g.add(Adw.ActionRow(title=title, subtitle=subtitle))
        page.add(g)
        return page

    def _copy_system_info(self) -> None:
        import platform
        distro = "unknown"
        try:
            for line in Path("/etc/os-release").read_text().splitlines():
                if line.startswith("PRETTY_NAME="):
                    distro = line.split("=", 1)[1].strip('"')
        except OSError:
            pass
        cfg = load_config()
        st = self.app.host.last_state if self.app.host else None
        lines = [
            f"AI Radio Host {app_version()}",
            f"Distribution: {distro}",
            f"Python {platform.python_version()}, GTK {Gtk.get_major_version()}.{Gtk.get_minor_version()}, "
            f"libadwaita {Adw.get_major_version()}.{Adw.get_minor_version()}",
            f"Player backend: {st.backend if st else 'not on air'} (setting: {cfg.player.mpris_name})",
            f"Transition: {cfg.brk.transition}, script writer: "
            + (cfg.llm.model if cfg.llm.provider == "anthropic" else f"Ollama {cfg.llm.ollama_model}"),
            f"Voices: {', '.join(f'{lang}={cfg.tts.voice_for(lang)}' for lang in LANGUAGES)}",
        ]
        text = "\n".join(lines)   # no keys, no paths, no account data
        Gdk.Display.get_default().get_clipboard().set_content(
            Gdk.ContentProvider.new_for_value(GObject.Value(str, text)))
        self.toast("System info copied")

    # ---------- Stats ----------

    def _build_stats(self):
        self.stats_page = Adw.PreferencesPage()
        self._stats_groups: list[Adw.PreferencesGroup] = []
        return self.stats_page

    def _refresh_stats(self) -> None:
        """Rebuilt from the file each time the tab opens: it's small, and always up to date."""
        for g in self._stats_groups:
            self.stats_page.remove(g)
        s = stats.summary(stats.load())
        groups = self._stats_groups = []

        def group(**kw):
            g = Adw.PreferencesGroup(**kw)
            groups.append(g)
            self.stats_page.add(g)
            return g

        # tiles: the headline numbers
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=2, max_children_per_line=3,
                           column_spacing=12, row_spacing=12)
        cfg = load_config()
        limit = cfg.tts.google_monthly_char_limit
        google = CharBudget(limit)._load()["chars"]
        for value, caption in ((s["today"], "breaks today"), (s["week"], "breaks this week"),
                               (s["all"], "breaks all time"), (f"${s['cost_month']:.2f}", "AI this month"),
                               (f"{google:,} / {limit:,}", "Google voice characters this month"),
                               (f"{s['air'] / 3600:.1f} h", "on air")):
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2,
                          margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
            box.append(Gtk.Label(label=str(value), css_classes=["title-2"], xalign=0))
            box.append(Gtk.Label(label=caption, css_classes=["dim-label"], xalign=0))
            flow.append(Gtk.Frame(child=box, css_classes=["card"]))
        group(description="Stored only on this computer and never sent anywhere. "
                          "Counts and costs only, no song names.").add(flow)

        # the chart: breaks per day
        g = group(title="Breaks per day", description=f"The last {stats.DAYS} days")
        g.add(self._stats_chart(s["days"]))

        g = group(title="Hosts")
        for name, h in sorted(s["hosts"].items(), key=lambda kv: -kv[1]["breaks"]):
            extra = ", ".join(f"{h[k]} {k}{'s' if h[k] != 1 else ''}"
                              for k in ("farewell", "arrival") if h[k])
            g.add(Adw.ActionRow(title=GLib.markup_escape_text(name or "Unnamed host"),
                                subtitle=f"{h['breaks']} break{'s' if h['breaks'] != 1 else ''} · "
                                         f"{h['air'] / 3600:.1f} h on the mic" + (f" · {extra}" if extra else "")))
        if not s["hosts"]:
            g.add(Adw.ActionRow(title="No breaks yet", subtitle="Go on air and they show up here"))

        g = group(title="Reliability")
        share = s["played_share"]
        g.add(Adw.ActionRow(title="Breaks that played",
                            subtitle="—" if share is None else
                            f"{share:.0%} of {s['all'] + s['skipped']}"))
        for reason, n in s["reasons"].most_common():
            g.add(Adw.ActionRow(title=f"Skipped: {reason}", subtitle=f"{n}×"))

        g = group(title="Cost", description="Estimated from the script writer's published prices; "
                                            "local Ollama models are free.")
        for title, value in (("Per break, on average", f"${s['cost_per_break']:.4f}"),
                             ("Per day this month", f"${s['cost_per_day']:.3f}"),
                             ("This month, at this pace", f"${s['month_estimate']:.2f}"),
                             ("All time", f"${s['cost']:.2f}"),
                             ("Most spent on", s["top_model"] or "—"),
                             ("Tokens (in / out)", f"{s['tokens'][0]:,} / {s['tokens'][1]:,}")):
            g.add(Adw.ActionRow(title=title, subtitle=value))

        g = group()
        reset = Gtk.Button(label="Reset statistics", halign=Gtk.Align.CENTER,
                           css_classes=["destructive-action", "pill"])
        reset.connect("clicked", lambda *_: self._confirm_stats_reset())
        g.add(reset)

    def _stats_chart(self, days: dict) -> Gtk.Widget:
        """Stacked bars: played (blue) under skipped (orange); hover a day for its numbers."""
        items = list(days.items())
        dark = Adw.StyleManager.get_default().get_dark()
        colors = ((0x39, 0x87, 0xe5), (0xd9, 0x59, 0x26)) if dark else \
                 ((0x2a, 0x78, 0xd6), (0xeb, 0x68, 0x34))
        top = max(1, max(p + k for p, k in days.values()))
        area = Gtk.DrawingArea(content_height=150, hexpand=True, has_tooltip=True)
        pad_b = 18   # room for the date labels

        def slot(w):
            return w / len(items)

        def draw(_a, cr, w, h, _d=None):
            ink = area.get_color()
            plot = h - pad_b
            # a recessive baseline and a top line with the scale
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.15)
            cr.rectangle(0, plot, w, 1)
            cr.rectangle(0, 0, w, 1)
            cr.fill()
            for i, (_day, (played, skipped)) in enumerate(items):
                x, bw = i * slot(w) + 1, max(2.0, slot(w) - 2)   # 2px gap between bars
                y = plot
                for n, rgb, last in ((played, colors[0], not skipped), (skipped, colors[1], True)):
                    if not n:
                        continue
                    bh = n / top * (plot - 4)
                    cr.set_source_rgb(*(c / 255 for c in rgb))
                    r = min(4, bw / 2, bh) if last else 0          # rounded only at the bar's end
                    y -= bh
                    cr.new_sub_path()
                    cr.arc(x + r, y + r, r, 3.1416, 4.7124)
                    cr.arc(x + bw - r, y + r, r, 4.7124, 0)
                    cr.line_to(x + bw, y + bh)
                    cr.line_to(x, y + bh)
                    cr.close_path()
                    cr.fill()
                    y -= 2                                         # 2px gap between segments
            cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.6)
            cr.set_font_size(11)
            cr.move_to(2, 11)
            cr.show_text(str(top))
            for i, text in ((0, f"{items[0][0]:%-d %b}"), (len(items) - 1, "Today")):
                ext = cr.text_extents(text)
                x = min(max(0, i * slot(w) + slot(w) / 2 - ext.width / 2), w - ext.width - 2)
                cr.move_to(x, h - 4)
                cr.show_text(text)

        def tooltip(_a, x, _y, _kb, tip):
            i = int(x // slot(area.get_width()))
            if not 0 <= i < len(items):
                return False
            day, (played, skipped) = items[i]
            tip.set_text(f"{day:%a %-d %b}: {played} played, {skipped} skipped")
            return True

        area.set_draw_func(draw)
        area.connect("query-tooltip", tooltip)
        legend = Gtk.Box(spacing=16, margin_top=8)
        for (rgb, label) in zip(colors, ("Played", "Skipped")):
            hexc = "#%02x%02x%02x" % rgb
            legend.append(Gtk.Label(use_markup=True, label=f"<span foreground='{hexc}'>■</span> {label}"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(area)
        box.append(legend)
        return Gtk.Frame(child=box, css_classes=["card"])

    def _confirm_stats_reset(self) -> None:
        dialog = Adw.AlertDialog(heading="Reset statistics?",
                                 body="All counts, costs and on-air time are deleted. "
                                      "This month's Google usage counter is kept, because it "
                                      "protects the free tier.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("reset", "Reset")
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, r: r == "reset" and (stats.reset(), self._refresh_stats()))
        dialog.present(self)

    # ---------- Log ----------

    def _build_log(self):
        self.log_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False,
                                     wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                     top_margin=12, bottom_margin=12, left_margin=12, right_margin=12)
        self.log_buf = self.log_view.get_buffer()
        scroll = Gtk.ScrolledWindow(child=self.log_view, vexpand=True)
        self.log_scroll = scroll
        return scroll

    def append_log(self, line: str) -> bool:
        buf = self.log_buf
        adj = self.log_scroll.get_vadjustment()
        at_bottom = adj.get_value() >= adj.get_upper() - adj.get_page_size() - 40
        buf.insert(buf.get_end_iter(), line + "\n")
        if buf.get_line_count() > 3000:
            buf.delete(buf.get_start_iter(), buf.get_iter_at_line(500)[1])
        if at_bottom:
            GLib.idle_add(lambda: adj.set_value(adj.get_upper()) and False)
        return False

    # ---------- Settings ----------

    def _build_settings(self):
        c = self.cfg
        page = Adw.PreferencesPage()

        g = Adw.PreferencesGroup(title="Breaks")
        self.s_every = _spin("Break every", 1, 20, 1, c.brk.every_n_tracks, "songs")
        self.s_min = _spin("Shortest break", 5, 60, 1, c.brk.min_seconds, "seconds of speech")
        self.s_max = _spin("Longest break", 5, 90, 1, c.brk.max_seconds, "seconds of speech")
        self.s_played = _spin("Song counts after", 0, 180, 5, c.brk.min_played_seconds,
                              "seconds played (skips before that don't count)")
        self.s_transition = _combo("Transition", ["duck", "pause", "jingle"], c.brk.transition,
                                   ["Talk over the music (smooth)", "Pause the music",
                                    "Jingle break"])
        self.s_jingle_fade = Adw.SwitchRow(title="Fade", active=c.brk.jingle_fade,
                                           subtitle="Fade the song out before the break and "
                                                    "the next one in after it")
        self.s_jingle_fade.connect("notify::active", lambda *_: self._transition_rows())
        self.s_jingle_start = self._jingle_row("Sound before the host", "start", c.brk.jingle_start,
                                               "Built-in (chime or sweep)")
        self.s_jingle_end = self._jingle_row("Sound after the host", "end", c.brk.jingle_end,
                                             "Built-in (short sting)")
        self.s_bed = _combo("Music under the host", ["", "none"], c.brk.bed,
                            ["House, bright house or disco (a random one each break)",
                             "No music"])
        bed_test = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER,
                              css_classes=["flat"], tooltip_text="Play one")
        bed_test.connect("clicked", lambda _b: self._play_bed())
        self.s_bed.add_suffix(bed_test)
        self.s_bed_level = _spin("Music under the host: volume", 2, 50, 1, c.brk.bed_level,
                                 "% of the voice's volume, a little lower while the host speaks")
        self.s_duck = _spin("Music volume while talking", 0, 100, 5, c.brk.duck_level)
        self.s_duck.connect("notify::value", lambda *_: self._duck_subtitle())
        self._duck_subtitle()
        self.s_lead = _spin("Pause before song end", 200, 3000, 100, c.brk.lead_ms,
                            "milliseconds (pause mode)")
        self.s_transition.connect("notify::selected", lambda *_: self._transition_rows())
        for w in (self.s_every, self.s_transition, self.s_jingle_fade, self.s_duck,
                  self.s_jingle_start, self.s_jingle_end,
                  self.s_bed, self.s_bed_level, self.s_min, self.s_max,
                  self.s_played, self.s_lead):
            g.add(w)
        self._transition_rows()
        page.add(g)

        g = Adw.PreferencesGroup(title="Advanced")
        self.s_fallback = Adw.SwitchRow(title="Use a local voice if Google fails",
                                        subtitle="Otherwise that break is skipped",
                                        active=c.tts.fallback == "piper")
        self.s_budget = _spin("Google monthly limit", 0, 4_000_000, 50_000,
                              c.tts.google_monthly_char_limit, "characters (free tier: 1M for Chirp 3 HD)")
        self.s_ollama_url = Adw.EntryRow(title="Ollama server (for local models)", text=c.llm.ollama_url)
        self.s_updates = Adw.SwitchRow(title="Check for updates when the app opens",
                                       subtitle="Asks GitHub for the latest release",
                                       active=c.updates.check)
        for w in (self.s_fallback, self.s_budget, self.s_ollama_url, self.s_updates):
            g.add(w)
        page.add(g)

        g = Adw.PreferencesGroup(title="Accounts", description=f"Keys live in {env_file()}")
        self.acc_spotify = Adw.ActionRow(title="Spotify")
        self.acc_login = Gtk.Button(label="Log in", valign=Gtk.Align.CENTER)
        self.acc_login.connect("clicked", self._spotify_login)
        self.acc_spotify.add_suffix(self.acc_login)
        self.acc_anthropic = Adw.ActionRow(title="Anthropic")
        self.acc_google = Adw.ActionRow(title="Google Cloud TTS")
        for w in (self.acc_spotify, self.acc_anthropic, self.acc_google):
            g.add(w)
        send = Adw.ButtonRow(title="Send to phone", start_icon_name="phone-symbolic")
        send.connect("activated", lambda *_: self._send_to_phone())
        g.add(send)
        rerun = Adw.ButtonRow(title="Run setup again", start_icon_name="emblem-system-symbolic")
        rerun.connect("activated", lambda *_: self.open_setup())
        g.add(rerun)
        page.add(g)
        self._refresh_accounts()

        save = Gtk.Button(label="Save breaks and advanced settings", halign=Gtk.Align.CENTER,
                          css_classes=["pill", "suggested-action"])
        save.connect("clicked", self._save_settings)
        g = Adw.PreferencesGroup()
        g.add(save)
        page.add(g)

        reset = Gtk.Button(label="Reset everything and set up again", halign=Gtk.Align.CENTER,
                           css_classes=["pill", "destructive-action"], margin_top=24)
        reset.connect("clicked", lambda *_: self._confirm_reset())
        g = Adw.PreferencesGroup()
        g.add(reset)
        page.add(g)
        return page

    def _duck_subtitle(self) -> None:
        v = int(self.s_duck.get_value())
        self.s_duck.set_subtitle(
            "Music goes silent while the host talks" if v == 0 else
            "Music stays at full volume" if v == 100 else
            f"Music plays at {v} % of its normal volume ({100 - v} % quieter)")

    def _transition_rows(self) -> None:
        mode = self.s_transition.items[self.s_transition.get_selected()]
        self.s_duck.set_visible(mode == "duck")
        self.s_lead.set_visible(mode != "duck")
        self.s_jingle_fade.set_visible(mode == "jingle")
        self.s_jingle_start.set_visible(mode == "jingle")
        self.s_jingle_end.set_visible(mode == "jingle")
        self.s_bed.set_visible(mode == "jingle")
        self.s_bed_level.set_visible(mode == "jingle")
        self.s_transition.set_subtitle({
            "duck": "The music fades down, the next song starts under the voice. Needs the music "
                    "on this computer; otherwise it pauses.",
            "jingle": ("The song fades out, a jingle plays, the host talks over quiet music, "
                       "another jingle, and the next song fades in. Without the music on this "
                       "computer it just pauses." if self.s_jingle_fade.get_active() else
                       "The song plays to its end, a jingle plays, the host talks over quiet "
                       "music, another jingle, and the next song starts."),
        }.get(mode, "The music stops while the host talks."))

    def _jingle_row(self, title: str, which: str, value: str, built_in: str) -> Adw.ComboRow:
        """Built-in, none, the station's IDs, or your own file or folder (a random sound from
        it each break)."""
        items = ["", "none", station_id.SETTING]
        labels = [built_in, "No sound", "Station ID (the station's name and a slogan)"]
        if value not in items:
            items.append(value)
            labels.append(self._jingle_label(value))
        row = _combo(title, items, value, labels)
        for icon, tip, folder in (("document-open-symbolic", "Choose a sound file…", False),
                                  ("folder-open-symbolic", "Choose a folder: a random sound each "
                                                           "break", True)):
            btn = Gtk.Button(icon_name=icon, valign=Gtk.Align.CENTER, css_classes=["flat"],
                             tooltip_text=tip)
            btn.connect("clicked", lambda _b, f=folder: self._pick_jingle(row, f))
            row.add_suffix(btn)
        test = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER,
                          css_classes=["flat"], tooltip_text="Play one")
        test.connect("clicked", lambda _b: self._play_jingle(row, which))
        row.add_suffix(test)
        row.connect("notify::selected", lambda *_: self._jingle_subtitle(row))
        self._jingle_subtitle(row)
        return row

    @staticmethod
    def _jingle_subtitle(row: Adw.ComboRow) -> None:
        row.set_subtitle(
            "Made for your station's name (Host tab): changing the name makes new ones"
            if row.items[row.get_selected()] == station_id.SETTING else "")

    @staticmethod
    def _jingle_label(value: str) -> str:
        path = Path(value).expanduser()
        return f"{path.name}/ (random)" if path.is_dir() else path.name

    def _play_bed(self) -> None:
        from . import beds
        bed = beds.pick(self.s_bed.items[self.s_bed.get_selected()])
        if bed:
            self._play(bed, sample=True)

    def _play_jingle(self, row: Adw.ComboRow, which: str) -> None:
        setting = row.items[row.get_selected()]
        ids = []
        if setting == station_id.SETTING:
            cfg = load_config()
            ids = station_id.available(cfg)
            if not ids:
                cfg.brk.transition, cfg.brk.jingle_start = "jingle", setting   # as if saved
                self._station_ids(cfg)
                self.toast("The station IDs are still being made…")
                return
        sound = pick_jingle(setting, which, ids)
        if sound:
            self._play(sound, sample=True)

    def _pick_jingle(self, row: Adw.ComboRow, folder: bool) -> None:
        def done(dialog, result):
            try:
                f = (dialog.select_folder_finish if folder else dialog.open_finish)(result)
            except GLib.Error:
                return   # cancelled
            path, model = f.get_path(), row.get_model()
            if len(row.items) > 3:   # replace the previous own file or folder
                row.items.pop()
                model.remove(3)
            row.items.append(path)
            model.append(self._jingle_label(path))
            row.set_selected(3)
        dialog = Gtk.FileDialog(title="Choose a folder of sounds" if folder else "Choose a sound")
        if folder:
            dialog.select_folder(self, None, done)
        else:
            audio = Gtk.FileFilter(name="Audio files")
            audio.add_mime_type("audio/*")
            dialog.set_default_filter(audio)
            dialog.open(self, None, done)

    def _confirm_reset(self) -> None:
        dialog = Adw.AlertDialog(
            heading="Reset everything?",
            body="This deletes all settings, the Spotify login and the saved keys "
                 "(Spotify Client ID, Claude key and workspace, Google key path), "
                 "then starts the setup again.\n\n"
                 "Kept: your Google key file, this month's Google usage counter and "
                 "downloaded voices.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("reset", "Reset")
        dialog.set_response_appearance("reset", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, r: r == "reset" and self.app.reset_all())
        dialog.present(self)

    def _send_to_phone(self) -> None:
        """A QR code the Android app scans to get the settings and keys (see phone.py)."""
        import io

        import segno

        from . import phone
        text = Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, max_width_chars=40,
                         label="On your phone: Segue FM → Import from PC, then scan this code. "
                               "It works once, for 2 minutes, on the same Wi‑Fi.")

        def done(ok: bool) -> None:
            def show():
                text.set_label("Sent to your phone ✓" if ok else
                               "The code has expired. Close this and open it again for a new one.")
                picture.set_opacity(0.15)
                return False
            GLib.idle_add(show)
        try:
            transfer = phone.Transfer(phone.payload(load_config()), done).start()
        except OSError as e:
            self.toast(f"Couldn't start the transfer: {e}")
            return
        png = io.BytesIO()
        segno.make(transfer.qr, error="m").save(png, kind="png", scale=8, border=4,
                                                dark="black", light="white")
        picture = Gtk.Picture(paintable=Gdk.Texture.new_from_bytes(GLib.Bytes.new(png.getvalue())),
                              width_request=280, height_request=280, can_shrink=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=12,
                      margin_bottom=24, margin_start=24, margin_end=24)
        box.append(picture)
        box.append(text)
        box.append(Gtk.Label(css_classes=["dim-label"], wrap=True, justify=Gtk.Justification.CENTER,
                             label="Sends your Claude and Google keys and the host, station "
                                   "and break settings, encrypted. Keep the code to yourself."))
        hint = phone.firewall_hint()
        if hint:
            box.append(Gtk.Label(wrap=True, justify=Gtk.Justification.CENTER, selectable=True,
                                 label="Your firewall blocks the phone. Open the port once, "
                                       f"in a terminal:\n\n{hint}"))
        view = Adw.ToolbarView(content=box)
        view.add_top_bar(Adw.HeaderBar())
        dialog = Adw.Dialog(title="Send to phone", content_width=420, child=view)
        dialog.connect("closed", lambda *_: transfer.stop())
        dialog.present(self)

    def _refresh_accounts(self) -> None:
        try:
            ok = SpotifyClient(self.cfg.spotify_client_id, self.cfg.spotify_redirect_uri).authorized
            self.acc_spotify.set_subtitle("Logged in" if ok else "Not logged in")
            self.acc_login.set_label("Log in again" if ok else "Log in")
        except NotAuthorized as e:
            self.acc_spotify.set_subtitle(str(e))
            self.acc_login.set_sensitive(False)
        if load_config().llm.provider == "ollama":
            anthropic_status = "Not needed: using a local model (Ollama)"
        elif os.environ.get("ANTHROPIC_API_KEY"):
            anthropic_status = "API key set" + (
                " (with workspace ID)" if os.environ.get("ANTHROPIC_WORKSPACE_ID") else "")
        else:
            anthropic_status = "ANTHROPIC_API_KEY missing in .env"
        self.acc_anthropic.set_subtitle(anthropic_status)
        creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        if creds and Path(creds).exists():
            self.acc_google.set_subtitle("Credentials file found")
        else:
            self.acc_google.set_subtitle("Not set up (see README → Google Cloud TTS)")

    def _spotify_login(self, _btn):
        self.acc_login.set_sensitive(False)
        self.toast("Approve the login in your browser…")

        def work():
            try:
                SpotifyClient(self.cfg.spotify_client_id, self.cfg.spotify_redirect_uri).login()
                msg = "Spotify login done"
            except Exception as e:  # noqa: BLE001
                msg = f"Spotify login failed: {e}"
            GLib.idle_add(lambda: (self.toast(msg), self._refresh_accounts(),
                                   self.acc_login.set_sensitive(True)) and False)
        threading.Thread(target=work, daemon=True).start()

    def _save_settings(self, _btn):
        def change(c):
            c.brk.every_n_tracks = int(self.s_every.get_value())
            c.brk.min_seconds = int(self.s_min.get_value())
            c.brk.max_seconds = max(int(self.s_max.get_value()), c.brk.min_seconds)
            c.brk.min_played_seconds = int(self.s_played.get_value())
            c.brk.lead_ms = int(self.s_lead.get_value())
            c.brk.transition = self.s_transition.items[self.s_transition.get_selected()]
            c.brk.jingle_fade = self.s_jingle_fade.get_active()
            c.brk.duck_level = int(self.s_duck.get_value())
            c.brk.jingle_start = self.s_jingle_start.items[self.s_jingle_start.get_selected()]
            c.brk.jingle_end = self.s_jingle_end.items[self.s_jingle_end.get_selected()]
            c.brk.bed = self.s_bed.items[self.s_bed.get_selected()]
            c.brk.bed_level = int(self.s_bed_level.get_value())
            c.tts.fallback = "piper" if self.s_fallback.get_active() else ""
            c.tts.google_monthly_char_limit = int(self.s_budget.get_value())
            c.llm.ollama_url = self.s_ollama_url.get_text().strip() or c.llm.ollama_url
            c.updates.check = self.s_updates.get_active()
        self._update_and_apply(change, "Settings saved.")
        self._load_ollama_models()

    # ---------- Host tab: language, name, personality, script writer, voice ----------

    def _build_host(self):
        c = self.cfg
        page = Adw.PreferencesPage()

        # 0. the station: its name and the hosts taking turns
        g = self.st_group = Adw.PreferencesGroup(title="Station")
        self.st_name = Adw.EntryRow(title="Station name (optional)", text=c.station.name,
                                    show_apply_button=True)
        self.st_name.connect("apply", lambda *_: self._update_and_apply(
            lambda cfg: setattr(cfg.station, "name", self.st_name.get_text().strip()),
            "Station saved."))
        self.st_say = Adw.EntryRow(title="How the station IDs say it (optional)",
                                   text=c.station.say_as, show_apply_button=True)
        self.st_say.set_tooltip_text('Spell it the way it sounds, e.g. "Segway F M!"')
        self.st_say.connect("apply", lambda *_: self._update_and_apply(
            lambda cfg: setattr(cfg.station, "say_as", self.st_say.get_text().strip()),
            "Saved."))
        self.st_every = _spin("Say the name every N breaks", 1, 20, 1, c.station.every,
                              "Counted by the app; every handover says it too")
        self._every_save = 0
        self.st_every.connect("notify::value", lambda *_: self._on_station_every())
        self.rot_switch = Adw.SwitchRow(title="Rotate hosts", active=c.rotation.enabled)
        self.rot_switch.connect("notify::active", lambda r, _p: self._update_and_apply(
            lambda cfg: setattr(cfg.rotation, "enabled", r.get_active()),
            "Hosts take turns." if r.get_active() else "One host stays on."))
        self.rot_minutes = _spin("Every N minutes", 5, 600, 5, c.rotation.minutes,
                                 "Each host's time on the mic, then the next one takes over")
        self._rot_save = 0
        self.rot_minutes.connect("notify::value", lambda *_: self._on_rot_minutes())
        for w in (self.st_name, self.st_say, self.st_every, self.rot_switch, self.rot_minutes):
            g.add(w)
        page.add(g)

        # 1. which host is on air
        g = Adw.PreferencesGroup(title="Hosts", description="Each host has their own name, "
                                                             "personality and voice.")
        self._filling = True
        # a plain DropDown, not a ComboRow: ComboRow hides its arrow with a single host
        self.h_drop = Gtk.DropDown(valign=Gtk.Align.CENTER)
        self.h_drop.connect("notify::selected", lambda d, _p: self._on_host_changed(d))
        self.h_host = Adw.ActionRow(title="Host")
        self.h_host.add_prefix(Gtk.Image(icon_name="avatar-default-symbolic"))
        self.h_host.add_suffix(self.h_drop)
        h_new = Adw.ButtonRow(title="New Host…", start_icon_name="list-add-symbolic")
        h_new.connect("activated", lambda *_: self._new_host_dialog())
        for w in (self.h_host, h_new):
            g.add(w)
        page.add(g)

        # 2. the selected host: everything here belongs to them (the title is their name)
        self.g_host = g = Adw.PreferencesGroup()
        self.h_name = Adw.EntryRow(title="Name (optional)", text=c.host.name, show_apply_button=True)
        self.h_name.connect("apply", lambda *_: self._save_host_text())
        self.h_personality = Adw.EntryRow(title="Personality", text=c.host.personality,
                                          show_apply_button=True)
        self.h_personality.connect("apply", lambda *_: self._save_host_text())
        self.voice_row = Adw.ActionRow(title="Voice")
        self.voice_row.add_prefix(Gtk.Image(icon_name="audio-input-microphone-symbolic"))
        self.exp_google = Adw.ExpanderRow(title="Natural voices", subtitle="Google · free tier")
        self.exp_piper = Adw.ExpanderRow(title="Local voices", subtitle="Piper · offline, more robotic")
        self.h_delete = Adw.ButtonRow(title="Delete Host", start_icon_name="user-trash-symbolic",
                                      css_classes=["destructive-action"])
        self.h_delete.connect("activated", lambda *_: self._confirm_delete_host())
        for w in (self.h_name, self.h_personality, self.voice_row, self.exp_google, self.exp_piper,
                  self.h_delete):
            g.add(w)
        page.add(g)
        self._fill_hosts()

        # 3. shared by every host
        g = Adw.PreferencesGroup(title="All hosts", description="The same for every host.")
        self.lang = _combo("Language", LANG_CODES, c.host.language,
                           [LANGUAGES[x] for x in LANG_CODES])
        self.lang.connect("notify::selected", lambda *_: self._on_lang_changed())
        self.volume = self._volume_scale()
        vol_row = Adw.ActionRow(title="Voice volume")
        vol_row.add_prefix(Gtk.Image(icon_name="audio-volume-high-symbolic"))
        vol_row.add_suffix(self.volume)
        self.test_btn = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER,
                                   css_classes=["flat"], tooltip_text="Play a sample at this volume")
        self.test_btn.connect("clicked", self._test_voice)
        vol_row.add_suffix(self.test_btn)
        for w in (self.lang, vol_row):
            g.add(w)
        page.add(g)

        g = Adw.PreferencesGroup(title="Script writer", description="The AI that writes what the host says.")
        self.writer = Adw.ComboRow(title="Model")
        self.writer.connect("notify::selected", lambda *_: self._on_writer_changed())
        g.add(self.writer)
        page.add(g)
        self._fill_writer([])
        self._load_ollama_models()

        self.v_rows: dict[Adw.ExpanderRow, list] = {self.exp_google: [], self.exp_piper: []}
        self._radio: Gtk.CheckButton | None = None
        self._load_voices()
        return page

    def _lang(self) -> str:
        return self.lang.items[self.lang.get_selected()]

    def _update_and_apply(self, change, message: str) -> None:
        """Load the saved config, apply `change(cfg)`, save, and restart the host if on air."""
        self.cfg = load_config()
        change(self.cfg)
        save_config(self.cfg)
        self.app.apply_changes()
        self.toast(message + (" Applying…" if self.app.running else ""))
        self._station_ids()

    def _station_ids(self, cfg: Config | None = None) -> None:
        """Show what the station IDs depend on, and make them if they're picked and missing."""
        cfg = cfg or self.cfg
        if not hasattr(self, "st_group"):
            return
        on = station_id.wanted(cfg)
        self.st_say.set_visible(on)
        if not cfg.station.say_as.strip():     # show how it's said now, not an empty field
            self.st_say.set_text(station_id.spoken(cfg, cfg.host.language))
        self.st_group.set_description(
            "Station IDs are on (Settings → Breaks): changing the station name or how it's said "
            "makes new ones in the background, about 10 seconds, with the host's voice engine "
            "(Google: about 700 characters)." + (" Segue FM's come with the app." if
                                                 station_id.is_default(cfg) else "")
            if on else None)

        def done(message):
            GLib.idle_add(lambda: self.toast(message) and False)
        if station_id.ensure(cfg, done):
            self.toast(f"Making station IDs for {cfg.station.name.strip()}…")

    def _on_lang_changed(self) -> None:
        lang = self._lang()
        if lang == load_config().host.language:
            return
        self._update_and_apply(lambda c: setattr(c.host, "language", lang),
                               f"Host speaks {LANGUAGES[lang]}.")
        self._load_voices()

    def _save_host_text(self) -> None:
        name = self.h_name.get_text().strip()
        personality = self.h_personality.get_text().strip()
        try:
            self._update_and_apply(
                lambda c: update_host(c.host, name, personality or c.host.personality), "Host saved.")
        except ValueError as e:
            self.toast(str(e))
        self._fill_hosts()

    # saved hosts: the selector switches name + personality together

    def _fill_hosts(self) -> None:
        host = self.cfg.host
        self._filling = True
        names = Gtk.StringList.new([n or "Unnamed host" for n in host.profiles])
        for drop in (self.h_drop, self.oa_drop):
            drop.items = list(host.profiles)
            drop.set_model(names)
            drop.set_selected(drop.items.index(host.name))
        self.h_delete.set_sensitive(len(host.profiles) > 1)
        self.rot_switch.set_sensitive(len(host.profiles) > 1)
        self.rot_switch.set_subtitle("" if len(host.profiles) > 1 else
                                     "Needs at least two hosts: add one with New Host…")
        label = host.name or "Unnamed host"
        self.g_host.set_title(label)
        self.g_host.set_description(f"Changes apply right away. Tick a voice for {label}, ▶ to hear "
                                    "it; each language keeps its own voice.")
        self._filling = False

    def _show_host(self) -> None:
        self.h_name.set_text(self.cfg.host.name)
        self.h_personality.set_text(self.cfg.host.personality)
        self._fill_hosts()

    def _on_host_changed(self, drop: Gtk.DropDown) -> None:
        if self._filling:
            return
        self._stop_sample()
        name = drop.items[drop.get_selected()]
        if self.app.running:   # on air: hand over with a farewell and an arrival break
            host = self.app.host
            if name != host.cfg.host.name or host.handover_to is not None:
                host.request_handover(name)
                self.toast(f"{name or 'Unnamed host'} stays on the mic." if host.handover_to is None
                           else f"{name or 'Unnamed host'} takes over after the next break.")
            # the dropdowns keep showing who's on the mic; "Next: …" shows the handover
            GLib.idle_add(lambda: self._fill_hosts() and False)
            return
        if name == load_config().host.name:
            return
        self._update_and_apply(lambda c: switch_host(c, name),
                               f"Host: {name or 'Unnamed host'}.")
        # Not now: replacing the dropdown's model inside its own selection signal crashes GTK.
        GLib.idle_add(lambda: (self._show_host(), self._load_voices()) and False)

    def _new_host_dialog(self) -> None:
        name = Adw.EntryRow(title="Name")
        names = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        names.append(name)
        # a personality is a few sentences: give it a real multi-line box
        text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=10, bottom_margin=10,
                            left_margin=12, right_margin=12, css_classes=["card"])
        text.get_buffer().set_text(DEFAULT_PERSONALITY)
        scroll = Gtk.ScrolledWindow(child=text, min_content_height=150, max_content_height=300,
                                    propagate_natural_height=True,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, width_request=520)
        box.append(names)
        box.append(Gtk.Label(label="Personality", xalign=0, css_classes=["heading"]))
        box.append(scroll)
        dialog = Adw.AlertDialog(heading="New Host", prefer_wide_layout=True, extra_child=box,
                                 body="Give the host a name, and describe how they talk.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("create", "Create")
        dialog.set_response_appearance("create", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_response_enabled("create", False)
        dialog.set_close_response("cancel")
        name.connect("changed", lambda *_: dialog.set_response_enabled(
            "create", bool(name.get_text().strip())))

        def on_response(_d, response):
            if response == "create":
                buf = text.get_buffer()
                self._new_host(name.get_text().strip(),
                               buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False).strip())
        dialog.connect("response", on_response)
        dialog.present(self)
        name.grab_focus()

    def _new_host(self, name: str, personality: str) -> None:
        try:
            self._update_and_apply(
                lambda c: add_host(c.host, name, personality or DEFAULT_PERSONALITY),
                f"New host: {name}.")
        except ValueError as e:
            self.toast(str(e))
            return
        self._show_host()

    def _confirm_delete_host(self) -> None:
        name = load_config().host.name
        dialog = Adw.AlertDialog(heading=f"Delete host {name or 'Unnamed host'}?",
                                 body="Its name and personality will be gone.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")
        dialog.connect("response", lambda _d, r: r == "delete" and self._delete_host(name))
        dialog.present(self)

    def _delete_host(self, name: str) -> None:
        try:
            self._update_and_apply(lambda c: delete_host(c.host, name), "Host deleted.")
        except ValueError as e:
            self.toast(str(e))
            return
        self._show_host()

    # script writer: one list of Claude models and local Ollama models

    def _fill_writer(self, ollama: list[str]) -> None:
        c = load_config()
        current = (f"anthropic:{c.llm.model}" if c.llm.provider == "anthropic"
                   else f"ollama:{c.llm.ollama_model}")
        options = list(CLAUDE_CHOICES)
        local = list(dict.fromkeys(ollama + ([c.llm.ollama_model] if c.llm.provider == "ollama" else [])))
        options += [(f"ollama:{m}", f"Local: {m}", LOCAL_NOTE) for m in local]
        if current not in [o[0] for o in options]:
            options.append((current, current.split(":", 1)[1], ""))
        self._writer_options = options
        self._writer_filling = True
        self.writer.set_model(Gtk.StringList.new([o[1] for o in options]))
        self.writer.set_selected([o[0] for o in options].index(current))
        self.writer.set_subtitle(options[self.writer.get_selected()][2])
        self._writer_filling = False

    def _load_ollama_models(self) -> None:
        from .script import ollama_models
        url = load_config().llm.ollama_url

        def work():
            try:
                found = ollama_models(url)
            except Exception:  # noqa: BLE001 - no Ollama is normal
                found = []
            GLib.idle_add(lambda: self._fill_writer(found) and False)
        threading.Thread(target=work, daemon=True).start()

    def _on_writer_changed(self) -> None:
        if self._writer_filling:
            return
        key, label, note = self._writer_options[self.writer.get_selected()]
        self.writer.set_subtitle(note)
        provider, model = key.split(":", 1)
        if provider == "anthropic" and not os.environ.get("ANTHROPIC_API_KEY"):
            self.toast("Claude needs an API key: Settings → Accounts → Run setup again.")

        def change(c):
            c.llm.provider = provider
            if provider == "anthropic":
                c.llm.model = model
            else:
                c.llm.ollama_model = model
        self._update_and_apply(change, f"Script writer: {label}.")

    # voices: Google and Piper in one radio group

    def _google_ready(self) -> bool:
        creds = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
        return bool(creds) and Path(creds).exists()

    def _load_voices(self) -> None:
        lang = self._lang()
        self._radio = None
        self._set_voice_rows(self.exp_google, voice_catalog.google_voices(lang))
        self._set_voice_rows(self.exp_piper, None)
        voices_dir = self.cfg.tts.piper_voices_dir

        def work():
            try:
                result, err = voice_catalog.piper_voices(lang, voices_dir), ""
            except Exception as e:  # noqa: BLE001
                result, err = None, f"Could not load the Piper voice list: {e}"
            GLib.idle_add(lambda: self._set_voice_rows(self.exp_piper, result, err) and False)
        threading.Thread(target=work, daemon=True).start()
        self._show_current_voice()

    def _show_current_voice(self) -> None:
        name = load_config().tts.voice_for(self._lang())
        engine = voice_engine(name)
        label = name.rsplit("-", 1)[-1] if engine == "google" else name
        self.voice_row.set_subtitle(f"{label} · {'Google' if engine == 'google' else 'Piper'}")
        self.exp_google.set_expanded(False)
        self.exp_piper.set_expanded(False)

    def _set_voice_rows(self, exp: Adw.ExpanderRow, voices: list | None, error: str = "") -> None:
        for row in self.v_rows[exp]:
            exp.remove(row)
        self.v_rows[exp] = []
        if voices is None:
            row = Adw.ActionRow(title=error or "Loading voice list…")
            exp.add_row(row)
            self.v_rows[exp].append(row)
            return
        lang = self._lang()
        current = load_config().tts.voice_for(lang)
        google = exp is self.exp_google
        usable = self._google_ready() or not google
        if google:
            exp.set_subtitle("Google · free tier" if usable else
                             "Google · needs Google Cloud set up (Settings → Accounts)")
        for v in voices:
            row = Adw.ActionRow(title=GLib.markup_escape_text(v.label), subtitle=v.detail)
            check = Gtk.CheckButton(active=v.name == current, valign=Gtk.Align.CENTER,
                                    sensitive=usable)
            if self._radio is None:
                self._radio = check
            else:
                check.set_group(self._radio)
            check.connect("toggled", self._on_voice_selected, v, lang)
            row.add_prefix(check)
            row.set_activatable_widget(check)
            play = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER,
                              css_classes=["flat"], tooltip_text="Play sample", sensitive=usable)
            play.connect("clicked", self._preview, v, lang)
            row.add_suffix(play)
            exp.add_row(row)
            self.v_rows[exp].append(row)

    def _on_voice_selected(self, check, voice, lang):
        if not check.get_active() or load_config().tts.voice_for(lang) == voice.name:
            return

        def change(c):
            c.tts.voices[lang] = voice.name
            c.tts.provider = voice.provider
        self._update_and_apply(change, f"{LANGUAGES[lang]} voice: {voice.label}.")
        self._show_current_voice()

    def _preview(self, btn, voice, lang):
        btn.set_child(Adw.Spinner())
        btn.set_sensitive(False)
        if voice.provider == "piper" and "MB download" in voice.detail:
            self.toast(f"Downloading {voice.label}…")
        tts_cfg = self.cfg.tts
        gen = self._sample_gen

        def work():
            try:
                path, err = voice_catalog.preview(voice, lang, tts_cfg), None
            except Exception as e:  # noqa: BLE001
                path, err = None, str(e)

            def done():
                btn.set_child(None)
                btn.set_icon_name("media-playback-start-symbolic")
                btn.set_sensitive(True)
                if err:
                    self.toast(f"Preview failed: {err[:120]}")
                elif gen == self._sample_gen:   # not cancelled meanwhile
                    self._play(path, sample=True)
                return False
            GLib.idle_add(done)
        threading.Thread(target=work, daemon=True).start()

    def _test_voice(self, btn) -> None:
        cfg = load_config()
        lang = self._lang()
        name = cfg.tts.voice_for(lang)
        self._preview(btn, voice_catalog.Voice(voice_engine(name), name, name, ""), lang)

    def _on_rot_minutes(self) -> None:
        """Save once the spinner settles, not on every click (each save restarts the host)."""
        if self._rot_save:
            GLib.source_remove(self._rot_save)

        def save():
            self._rot_save = 0
            minutes = int(self.rot_minutes.get_value())
            self._update_and_apply(lambda c: setattr(c.rotation, "minutes", minutes),
                                   f"Hosts swap every {minutes} minutes.")
            return False
        self._rot_save = GLib.timeout_add(800, save)

    def _on_station_every(self) -> None:
        """Like the rotation spinner: save once it settles."""
        if self._every_save:
            GLib.source_remove(self._every_save)

        def save():
            self._every_save = 0
            n = int(self.st_every.get_value())
            self._update_and_apply(lambda c: setattr(c.station, "every", n),
                                   "Station name in every break." if n == 1 else
                                   f"Station name every {n} breaks.")
            return False
        self._every_save = GLib.timeout_add(800, save)

    def _volume_scale(self) -> Gtk.Scale:
        """A volume slider; every slider shares one adjustment, so they move together."""
        if self.vol_adj is None:
            self.vol_adj = Gtk.Adjustment(value=self.cfg.audio_volume, lower=0, upper=100,
                                          step_increment=5, page_increment=10)
            self.vol_adj.connect("value-changed", self._on_volume)
        scale = Gtk.Scale(adjustment=self.vol_adj, width_request=200, valign=Gtk.Align.CENTER,
                          draw_value=True, value_pos=Gtk.PositionType.RIGHT)
        scale.set_format_value_func(lambda _s, v: f"{v:.0f} %")
        return scale

    def _on_volume(self, scale) -> None:
        v = int(round(scale.get_value()))
        for clip in (self.clip, getattr(self.app.host, "clip", None)):
            if clip is not None:
                clip.volume = v
        if self._volume_save:
            GLib.source_remove(self._volume_save)

        def save():
            self._volume_save = 0
            cfg = load_config()
            cfg.audio_volume = v
            save_config(cfg)
            self.cfg.audio_volume = v
            return False
        self._volume_save = GLib.timeout_add(600, save)

    # ---------- closing ----------

    def _on_close(self, _win) -> bool:
        if sys.platform == "darwin":   # Cmd+W / close button: keep running hidden; Cmd+Q quits
            from .macos import hide_app
            self.app.run_in_background()
            hide_app()
            return True
        if not self.app.running:
            self.app.quit_all()
            return False
        dialog = Adw.AlertDialog(
            heading="Keep the radio host on air?",
            body="The window closes but breaks keep happening. Click the microphone "
                 "in the tray (or open AI Radio Host again) to bring it back.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("quit", "Stop and Quit")
        dialog.add_response("keep", "Keep Running")
        dialog.set_response_appearance("quit", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_response_appearance("keep", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("keep")
        dialog.set_close_response("cancel")

        def on_response(_d, response):
            if response == "keep":
                self.app.run_in_background()
                self.set_visible(False)
            elif response == "quit":
                self.app.quit_all()
        dialog.connect("response", on_response)
        dialog.present(self)
        return True


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: Window | None = None
        self.host = None
        self.history: deque[dict] = deque(maxlen=50)   # recent breaks, across host restarts
        self.thread: threading.Thread | None = None
        self.held = False
        self.tray = None
        self.log_handler: GuiLogHandler | None = None
        self._restart_pending = False
        self.relaunch = False

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def do_startup(self):
        Adw.Application.do_startup(self)
        Ducker.recover()
        # A volume left lowered while Spotify was closed: retry for the app's lifetime (cheap with
        # no state file); only off air, on air the loop retries on its own thread, never mid-duck.
        GLib.timeout_add_seconds(10, lambda: self.running or Ducker.recover() or True)
        css = Gtk.CssProvider()
        css.load_from_string(CSS)
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        if sys.platform == "darwin":   # the tray needs D-Bus; on macOS the window hides instead
            # Cmd+Q quits everything (GTK's macOS menu "Quit" item also calls app.quit);
            # Cmd+W hides the window and the host keeps running in the background.
            for name, accel, callback in (
                    ("quit", "<Meta>q", lambda *_: self.quit_all()),
                    ("close-window", "<Meta>w", lambda *_: self.window and self.window.close())):
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", callback)
                self.add_action(action)
                self.set_accels_for_action(f"app.{name}", [accel])
            self._mac_was_active = True
            GLib.timeout_add(300, self._mac_follow_activation)
            return
        try:
            from .tray import TrayIcon
            self.tray = TrayIcon(on_activate=self.activate, on_toggle_air=self._tray_toggle,
                                 on_break=self.request_break, on_quit=self.quit_all)
        except Exception as e:  # noqa: BLE001 - no tray is fine
            log.warning("No tray icon: %s", e)

    def _mac_follow_activation(self) -> bool:
        """Cmd+Tab only activates an app, it never restores a minimized window
        ("Keep Running" minimizes it), so bring the window back whenever we come to the front."""
        from .macos import app_is_active
        active = app_is_active()
        if active and not self._mac_was_active and self.window is not None:
            self.window.unminimize()
            self.window.present()
        self._mac_was_active = active
        return True

    def request_break(self) -> None:
        if self.running:
            self.host.request_break()
            if self.window:
                self.window.toast("The host will talk at the end of this song")

    def _tray_toggle(self) -> None:
        if self.window is None:
            self.activate()
        self.window.onair.set_active(not self.running)

    def do_activate(self):
        if self.window is None:
            self.window = Window(self)
            if self.log_handler is None:
                self.log_handler = GuiLogHandler(self.window.append_log)
                self.log_handler.setLevel(logging.INFO)
                logging.getLogger().addHandler(self.log_handler)
            else:
                self.log_handler.sink = self.window.append_log
        if self.held:
            self.release()
            self.held = False
        self.window.present()

    def reset_all(self) -> None:
        """Stop the host, wipe settings and keys, and reopen a fresh window (which starts
        the setup wizard because nothing is configured anymore)."""
        from .config import reset_all
        self.stop_host()
        if self.thread is not None:
            self.thread.join(timeout=5)
        self.host = None
        removed = reset_all()
        log.info("Reset: removed %s and the saved keys", ", ".join(p.name for p in removed) or "nothing")
        old = self.window
        self.window = None
        self.activate()
        if old is not None:
            old.destroy()

    def apply_changes(self) -> None:
        """Settings changed: restart the host (if on air) once it isn't talking."""
        if not self.running or self._restart_pending:
            return
        self._restart_pending = True
        GLib.timeout_add(400, self._restart_when_quiet)

    def _restart_when_quiet(self) -> bool:
        if not self.running:
            self._restart_pending = False
            return False
        if self.host.talking is not None:
            return True  # never cut the host off mid-sentence; try again shortly
        old = self.host
        old.stop()
        self.thread.join(timeout=5)
        error = self.start_host(load_config())
        self._restart_pending = False
        if error:
            log.error("Couldn't apply the change: %s", error)
            if self.window:
                self.window.toast(f"Couldn't apply: {error}")
        else:
            self.host.counter, self.host.force_break = old.counter, old.force_break
            if self.host.cfg.host.name == old.cfg.host.name:   # same host: the rotation goes on
                self.host.on_mic_since, self.host.arriving_from = old.on_mic_since, old.arriving_from
                if old.handover_to in self.host.cfg.host.profiles:
                    self.host.handover_to = old.handover_to
            log.info("Applied new settings")
        return False

    def restart(self) -> bool:
        """Quit and start again (after an update), but never cut the host off mid-sentence."""
        if self.running and self.host.talking is not None:
            GLib.timeout_add(500, self.restart)
            return False
        self.relaunch = True
        self.quit_all()
        return False

    def run_in_background(self) -> None:
        if not self.held:
            self.hold()
            self.held = True

    def start_host(self, cfg: Config) -> str | None:
        from .__main__ import build_host
        try:
            self.host = build_host(cfg, dry_run=False)   # dry runs: `radiohost run --dry-run`
        except (NotAuthorized, ValueError, AudioError) as e:
            return str(e)
        self.host.history = self.history

        def run():
            try:
                self.host.run()
            except Exception:  # noqa: BLE001
                log.exception("Radio host crashed")
        self.thread = threading.Thread(target=run, name="radiohost-loop", daemon=True)
        self.thread.start()
        return None

    def stop_host(self) -> None:
        if self.host is not None:
            self.host.stop()

    def quit_all(self) -> None:
        self.stop_host()
        if self.thread is not None:
            self.thread.join(timeout=5)
        if self.window and self.window.clip:
            self.window.clip.stop()
        if self.held:
            self.release()
            self.held = False
        if self.tray is not None:
            self.tray.close()
            self.tray = None
        self.quit()


def main() -> int:
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(message)s",
                            datefmt="%H:%M:%S")
        for noisy in ("httpx", "httpcore", "httpx2", "httpcore2", "anthropic", "urllib3", "google"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
    app = App()
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: app.quit_all() or False)
    code = app.run([sys.argv[0]])
    if app.relaunch:
        from .updates import relaunch
        relaunch()
    return code


if __name__ == "__main__":
    sys.exit(main())
