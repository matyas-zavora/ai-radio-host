#!/usr/bin/env python3
"""Synthesize the built-in break jingles into radiohost/sounds/ (stdlib only, no third-party audio).

    python tools/make_jingles.py

chime.wav  three-note station chime (the default intro)
sweep.wav  rising tone sweep over a soft noise "whoosh"
sting.wav  short two-note outro sting, played after the host's clip
"""

from __future__ import annotations

import array
import math
import random
import wave
from pathlib import Path

RATE = 22050
PEAK = 0.5   # about -6 dBFS, so the sounds sit near a spoken clip, not above it
OUT = Path(__file__).resolve().parent.parent / "radiohost" / "sounds"


def bell(freq: float, start: float, length: float, buf: list[float], amp: float = 1.0) -> None:
    """A soft bell: a few partials with exponential decay, mixed into buf."""
    partials = ((1.0, 1.0), (2.0, 0.35), (3.0, 0.12), (4.2, 0.05))
    i0 = int(start * RATE)
    for n in range(int(length * RATE)):
        if i0 + n >= len(buf):
            break
        t = n / RATE
        attack = min(1.0, t / 0.008)
        v = sum(a * math.sin(2 * math.pi * freq * k * t) * math.exp(-t * (2.5 + 1.5 * k))
                for k, a in partials)
        buf[i0 + n] += amp * attack * v


def chime() -> list[float]:
    buf = [0.0] * int(2.3 * RATE)
    for i, f in enumerate((783.99, 659.25, 1046.50)):   # G5, E5, C6
        bell(f, i * 0.32, 2.3 - i * 0.32, buf)
    return buf


def sweep() -> list[float]:
    rng = random.Random(7)
    length = 1.6
    buf, phase, low = [], 0.0, 0.0
    for n in range(int(length * RATE)):
        t = n / RATE
        x = t / length
        env = math.sin(math.pi * min(1.0, x * 1.15)) ** 2   # swell up, then away
        freq = 250 * (2400 / 250) ** min(1.0, x / 0.85)    # exponential rise
        phase += 2 * math.pi * freq / RATE
        tone = 0.6 * math.sin(phase)
        cutoff = 0.02 + 0.25 * x                          # the whoosh opens up as it rises
        low += cutoff * (rng.uniform(-1, 1) - low)
        buf.append(env * (tone + 1.4 * low))
    buf += [0.0] * int(0.3 * RATE)
    bell(1567.98, length - 0.3, 0.6, buf, amp=0.5)        # small ping at the top (G6)
    return buf


def sting() -> list[float]:
    buf = [0.0] * int(1.2 * RATE)
    bell(523.25, 0.0, 1.2, buf)          # C5
    bell(783.99, 0.14, 1.06, buf)        # G5
    return buf


def write(name: str, samples: list[float]) -> Path:
    peak = max(abs(s) for s in samples) or 1.0
    fade_in, fade_out = int(0.005 * RATE), int(0.08 * RATE)   # no clicks at either end
    out = array.array("h")
    for n, s in enumerate(samples):
        g = min(1.0, n / fade_in, (len(samples) - 1 - n) / fade_out)
        out.append(int(max(-1.0, min(1.0, s / peak * PEAK * g)) * 32767))
    path = OUT / name
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(RATE)
        wf.writeframes(out.tobytes())   # array is native-endian; WAV wants little-endian
    return path


if __name__ == "__main__":
    import sys
    assert sys.byteorder == "little", "run on a little-endian machine (or byteswap first)"
    OUT.mkdir(parents=True, exist_ok=True)
    for name, make in (("chime.wav", chime), ("sweep.wav", sweep), ("sting.wav", sting)):
        p = write(name, make())
        print(f"{p}: {p.stat().st_size // 1024} KB")
