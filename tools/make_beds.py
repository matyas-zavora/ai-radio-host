#!/usr/bin/env python3
"""Make the built-in music beds (radiohost/sounds/beds/*.wav): seamless loops that play quietly
under the host in jingle mode.

    python tools/make_beds.py

Eb major (the station IDs' relative major), I - V - vi - IV, four bars each. Synthesized with
the station-ID helpers; written at 22.05 kHz mono to keep the package small. WAV, not MP3: an MP3
encoder pads the ends with silence, which would click at every repeat.
"""

import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from radiohost import station_id as s  # noqa: E402

R = s.R
OUT = ROOT / "radiohost" / "sounds" / "beds"
rng = np.random.default_rng(5)
PROG = [(155.6, 196.0, 233.1, 311.1), (116.5, 146.8, 174.6, 233.1),     # Eb, Bb
        (130.8, 155.6, 196.0, 261.6), (103.8, 130.8, 155.6, 207.7)]     # Cm, Ab


def chord(notes, sec, cutoff, attack):
    x = s._secs(sec)
    c = sum(s._saw(f, sec, rng) for f in notes) / len(notes)
    env = np.minimum(1, x / attack) * np.minimum(1, (sec - x) / 0.4)
    return s.lowpass(s.lowpass(c, cutoff), cutoff) * env


def kick(amp):
    x = s._secs(0.3)
    return amp * np.sin(2 * np.pi * np.cumsum(45 + 60 * np.exp(-x * 25)) / R) * np.exp(-x * 10)


def hat(amp, decay=70):
    x = s._secs(0.05 if decay > 30 else 0.15)
    return amp * s.highpass(rng.uniform(-1, 1, len(x)), 7000) * np.exp(-x * decay)


def clap(amp):
    x = s._secs(0.15)
    burst = sum(np.exp(-np.maximum(0, x - d) * 40) * (x >= d) for d in (0, 0.01, 0.02))
    return amp * s.highpass(s.lowpass(rng.uniform(-1, 1, len(x)), 5000), 900) * burst / 3


def bass(f, sec, amp):
    x = s._secs(sec)
    return amp * np.sin(2 * np.pi * f * x) * np.minimum(1, x / 0.005) * np.minimum(1, (sec - x) / 0.02)


def house(buf, beat):
    for i, ch in enumerate(PROG):
        for k in range(4):
            at = (i * 4 + k) * beat
            s.place(buf, kick(0.5), at)
            s.place(buf, hat(0.15), at + beat / 2)
            s.place(buf, chord(ch, 0.22, 1800, 0.01) * 0.7, at + beat / 2)


def house_bright(buf, beat):
    house(buf, beat)
    for i, ch in enumerate(PROG):
        for k in range(4):
            at = (i * 4 + k) * beat
            if k in (1, 3):
                s.place(buf, clap(0.25), at)
            s.place(buf, bass(ch[0] / 2, beat * 0.45, 0.45), at + beat / 2)


def disco(buf, beat):
    for i, ch in enumerate(PROG):
        s.place(buf, chord([f * 2 for f in ch], 4 * beat, 2200, 0.15) * 0.35, i * 4 * beat)
        for k in range(4):
            at = (i * 4 + k) * beat
            s.place(buf, kick(0.55), at)
            s.place(buf, hat(0.2, 18), at + beat / 2)
            if k in (1, 3):
                s.place(buf, clap(0.2), at)
            for e in range(2):
                s.place(buf, bass(ch[0] / 2 * (2 if e else 1), beat * 0.4, 0.5), at + e * beat / 2)


STYLES = {"house": (124, house), "house-bright": (124, house_bright), "disco": (118, disco)}


def render(bpm, draw):
    """Four bars; whatever rings past the end wraps to the start, so the loop is seamless."""
    beat = 60 / bpm
    n = int(16 * beat * R) // 2 * 2            # even, for the 2:1 downsample
    buf = np.zeros(n + 3 * R)
    draw(buf, beat)
    out = buf[:n].copy()
    out[: len(buf) - n] += buf[n:]
    out = s._norm(out, 0.9)
    return (out[0::2] + out[1::2]) / 2          # 44.1 -> 22.05 kHz (fine for a quiet bed)


def main() -> None:
    import wave
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (bpm, draw) in STYLES.items():
        x = render(bpm, draw)
        with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(R // 2)
            w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
        print(f"{name}: {len(x) / (R // 2):.1f} s loop")


if __name__ == "__main__":
    main()
