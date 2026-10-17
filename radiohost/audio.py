"""Play a clip locally (PipeWire/Pulse on Linux, afplay on macOS), cancellable."""

from __future__ import annotations

import logging
import random
import shlex
import shutil
import subprocess
from pathlib import Path

log = logging.getLogger("radiohost")

CANDIDATES = (["pw-play"], ["paplay"], ["mpv", "--no-video", "--really-quiet"], ["afplay"])
SOUNDS = Path(__file__).resolve().parent / "sounds"   # made by tools/make_jingles.py
AUDIO_FILES = {".wav", ".mp3", ".ogg", ".oga", ".opus", ".flac", ".m4a", ".aac"}
# break.jingle_start / jingle_end: "" = built-in, "none" = silence, "station-id" = the station's
# IDs (see station_id.py), or your own file or folder
BUILT_IN = {"start": ("chime.wav", "sweep.wav"), "end": ("sting.wav",)}
_last: dict[str, Path] = {}


def jingle_choices(setting: str, which: str, station_ids: list[Path] = ()) -> list[Path]:
    """Every sound the setting may play ("start" or "end" of the break)."""
    if setting == "none":
        return []
    built_in = [SOUNDS / name for name in BUILT_IN[which]]
    if not setting:
        return built_in
    if setting == "station-id":
        if not station_ids:
            log.info("Station IDs not ready yet; using the built-in sound")
        return list(station_ids) or built_in
    path = Path(setting).expanduser()
    if path.is_dir():
        found = sorted(f for f in path.iterdir() if f.is_file() and f.suffix.lower() in AUDIO_FILES)
        if found:
            return found
        log.warning("No sound files in %s; using the built-in ones", path)
    elif path.is_file():
        return [path]
    else:
        log.warning("Jingle %s not found; using the built-in one", path)
    return built_in


def pick_jingle(setting: str, which: str, station_ids: list[Path] = ()) -> Path | None:
    """A random sound for this break, not the same one as last time if there's a choice."""
    choices = jingle_choices(setting, which, station_ids)
    if len(choices) > 1:
        choices = [c for c in choices if c != _last.get(which)]
    if not choices:
        return None
    _last[which] = random.choice(choices)
    return _last[which]


class AudioError(Exception):
    pass


class ClipPlayer:
    def __init__(self, command: str = "", volume: int = 100):
        self.custom = bool(command)
        if command:
            self.cmd = shlex.split(command)
        else:
            self.cmd = next((c for c in CANDIDATES if shutil.which(c[0])), None)
        if not self.cmd:
            raise AudioError("no audio player found (install pipewire, pulseaudio-utils or mpv)")
        self.volume = volume  # percent; read at the start of each clip
        self._proc: subprocess.Popen | None = None

    def _volume_args(self) -> list[str]:
        v = max(0, min(100, int(self.volume))) / 100
        if self.custom:
            return []
        return {"pw-play": [f"--volume={v:.2f}"], "paplay": [f"--volume={int(v * 65536)}"],
                "mpv": [f"--volume={int(v * 100)}"], "afplay": ["-v", f"{v:.2f}"]}.get(self.cmd[0], [])

    def start(self, path: Path) -> None:
        self.stop()
        try:
            self._proc = subprocess.Popen([*self.cmd, *self._volume_args(), str(path)],
                                          stdout=subprocess.DEVNULL,
                                          stderr=subprocess.PIPE)
        except OSError as e:
            raise AudioError(f"{self.cmd[0]}: {e}") from e

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def failed(self) -> str | None:
        """stderr if the last clip exited with an error."""
        if self._proc is None or self._proc.poll() in (None, 0):
            return None
        return (self._proc.stderr.read() or b"").decode(errors="replace").strip()[:300] or "error"

    def stop(self) -> None:
        if self.running():
            self._proc.terminate()
            try:
                self._proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._proc.kill()
