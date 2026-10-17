"""Play a clip locally (PipeWire/Pulse on Linux, afplay on macOS), cancellable."""

from __future__ import annotations

import logging
import random
import shlex
import shutil
import subprocess
import wave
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


def sound_seconds(path: Path) -> float:
    """How long a sound file plays, read from its header: WAV, MP3, FLAC, Ogg (Vorbis/Opus);
    anything else via ffprobe if it's installed. 0.0 if unknown."""
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
            size = f.seek(0, 2)
            f.seek(max(0, size - 64 * 1024))
            tail = f.read()
        if head[:4] == b"RIFF":
            with wave.open(str(path)) as w:
                return w.getnframes() / float(w.getframerate())
        if head[:4] == b"fLaC":
            info = head[8:26]                     # STREAMINFO
            rate = int.from_bytes(info[10:13], "big") >> 4
            total = int.from_bytes(info[13:18], "big") & 0xFFFFFFFFF
            return total / rate if rate else 0.0
        if head[:4] == b"OggS":
            i = tail.rfind(b"OggS")
            granule = int.from_bytes(tail[i + 6:i + 14], "little")
            if (j := head.find(b"OpusHead")) >= 0:
                pre_skip = int.from_bytes(head[j + 10:j + 12], "little")
                return max(0, granule - pre_skip) / 48000
            if (j := head.find(b"\x01vorbis")) >= 0:
                rate = int.from_bytes(head[j + 12:j + 16], "little")
                return granule / rate if rate else 0.0
        if head[4:8] == b"ftyp":                                       # MP4 / M4A
            for box in (head, tail):           # the movie header is at the start or the end
                if (j := box.find(b"mvhd")) >= 0:
                    v = box[j + 4]
                    scale_at, length = (j + 24, 8) if v == 1 else (j + 16, 4)
                    scale = int.from_bytes(box[scale_at:scale_at + 4], "big")
                    dur = int.from_bytes(box[scale_at + 4:scale_at + 4 + length], "big")
                    return dur / scale if scale else 0.0
        if head[:3] == b"ID3" or Path(path).suffix.lower() == ".mp3":
            if seconds := _mp3_seconds(head, size):
                return seconds
    except (OSError, wave.Error, EOFError, ValueError):
        return 0.0
    return _ffprobe_seconds(path)


_MP3_KBPS = {1: (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320),     # MPEG-1
             2: (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)}         # MPEG-2/2.5
_MP3_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def _mp3_seconds(head: bytes, size: int) -> float:
    """Layer III only: the Xing/Info frame count (VBR and LAME CBR), else bitrate and size."""
    start = 0
    if head[:3] == b"ID3":                         # ID3v2 tag before the audio
        start = 10 + int.from_bytes(bytes(b & 0x7F for b in head[6:10]), "big")
    for i in range(start, min(len(head) - 4, start + 4096)):
        if head[i] != 0xFF or (head[i + 1] & 0xE6) != 0xE2:   # sync + layer III
            continue
        version, rate_i, kbps_i = (head[i + 1] >> 3) & 3, (head[i + 2] >> 2) & 3, head[i + 2] >> 4
        if version == 1 or rate_i == 3 or kbps_i in (0, 15):
            continue
        rate = _MP3_RATES[version][rate_i]
        samples = 1152 if version == 3 else 576
        kbps = _MP3_KBPS[1 if version == 3 else 2][kbps_i]
        xing = max(head.find(b"Xing", i, i + 64), head.find(b"Info", i, i + 64))
        if xing > 0 and head[xing + 7] & 1:         # has the frame count
            return int.from_bytes(head[xing + 8:xing + 12], "big") * samples / rate
        return (size - i) * 8 / (kbps * 1000)
    return 0.0


def _ffprobe_seconds(path: Path) -> float:
    if not shutil.which("ffprobe"):
        return 0.0
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                              "-of", "csv=p=0", str(path)], capture_output=True, text=True,
                             timeout=5).stdout
        return float(out.strip() or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 0.0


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
