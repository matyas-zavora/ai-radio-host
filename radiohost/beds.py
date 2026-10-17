"""Music beds: a quiet loop under the host in jingle mode, mixed into the host's clip when the
break is prepared, so it lasts exactly as long as the talking (no second player to keep in sync).
The built-in loops are made by tools/make_beds.py."""

from __future__ import annotations

import logging
import random
from pathlib import Path

import numpy as np

from .audio import SOUNDS
from .station_id import R, read_wav, write_wav

log = logging.getLogger("radiohost")

BEDS = SOUNDS / "beds"
LEAD, TAIL = 1.0, 2.0          # seconds of music before the first word and after the last
_last: Path | None = None


def choices(setting: str) -> list[Path]:
    """break.bed: "" = the built-in loops, "none" = no music under the host."""
    return [] if setting == "none" else sorted(BEDS.glob("*.wav"))


def pick(setting: str) -> Path | None:
    """A random bed, not the same one as last time."""
    global _last
    beds = choices(setting)
    if len(beds) > 1:
        beds = [b for b in beds if b != _last]
    _last = random.choice(beds) if beds else None
    return _last


def _envelope(x: np.ndarray) -> np.ndarray:
    """How loud the voice is, smoothed (10 ms frames, ~0.3 s moving average)."""
    fr = R // 100
    frames = np.sqrt(np.add.reduceat(x ** 2, np.arange(0, len(x), fr)) / fr)
    smooth = np.convolve(frames, np.ones(30) / 30, mode="same")
    return np.interp(np.arange(len(x)) / fr, np.arange(len(smooth)), smooth)


def mix_under(voice_path: Path, bed_path: Path, level_percent: int) -> Path:
    """Rewrite the host's clip with the bed looped under it: in a beat before the first word,
    a little lower while the host speaks, fading out after the last word."""
    voice = read_wav(voice_path)
    loop = read_wav(bed_path)
    total = int((LEAD + TAIL) * R) + len(voice)
    bed = np.tile(loop, total // len(loop) + 1)[:total]
    t = np.arange(total) / R
    end = LEAD + len(voice) / R
    bed *= np.minimum(1, t / 0.6) * np.clip(1 - (t - end) / TAIL, 0, 1)
    vpad = np.zeros(total)
    vpad[int(LEAD * R):int(LEAD * R) + len(voice)] = voice
    env = _envelope(vpad)
    peak = np.abs(voice).max() or 1.0
    bed *= level_percent / 100 * peak * (1 - 0.4 * env / (env.max() or 1))
    mix = vpad + bed
    if (m := np.abs(mix).max()) > 0.99:
        mix *= 0.99 / m
    write_wav(voice_path, mix)
    log.info("Music under the host: %s", bed_path.stem)
    return voice_path
