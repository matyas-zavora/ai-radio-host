"""Station IDs: a short music bed with the station's name and a slogan, like a real station's
jingle ("Seg-Seg-Se-Se-Segue FM! You pick the music. We do the talking.").

The ones for Segue FM ship with the app (radiohost/sounds/station-id, made by
tools/make_station_ids.py). For any other station name they are made here, once, in the
background: two voices x three slogans x two openings for the host's language, kept in the
cache until the name, how it's said, the language or the voice engine changes.

The music is synthesized and the voice effects are plain numpy, so nothing beyond numpy and
the app's own text-to-speech is needed.
"""

from __future__ import annotations

import hashlib
import logging
import shutil
import tempfile
import threading
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from .audio import SOUNDS
from .config import CACHE_DIR, Config, voice_engine

log = logging.getLogger("radiohost")

R = 44100
VERSION = 1                                  # bump when the sound changes: old caches are remade
BUILT_IN_DIR = SOUNDS / "station-id"
CACHE_ROOT = CACHE_DIR / "station-id"
DEFAULT_NAME = "Segue FM"
DEFAULT_SAY = {"en": "Segway F M!", "cs": "Segvej ef em!"}
# Each slogan has two halves; the second one goes through the small-radio effect.
SLOGANS = {
    "en": {"talking": ("You pick the music.", "We do the talking."),
           "likeradio": ("Like radio.", "But it's yours."),
           "always": ("Always on.", "Always yours.")},
    "cs": {"talking": ("Ty vybíráš hudbu.", "My mluvíme."),
           "likeradio": ("Tvoje rádio.", "Tvoje hudba."),
           "always": ("Bez přestávky.", "Jen pro tebe.")},
}
GOOGLE_VOICES = {"female": "Zephyr", "male": "Fenrir"}     # Chirp 3 HD, in the host's locale
VOICE_FX = {"female": "bright", "male": "deep", "piper": "bright"}
INTROS = ("stabs", "arp")
SETTING = "station-id"                       # the value of break.jingle_start / jingle_end

Speak = Callable[[str, str], np.ndarray]     # (text, voice kind) -> mono audio at R


# ---------- which clips, and where ----------

def is_default(cfg: Config) -> bool:
    """Segue FM (or no name) said the default way: the clips that ship with the app."""
    return cfg.station.name.strip().casefold() in ("", DEFAULT_NAME.casefold()) \
        and cfg.station.say_as.strip() in ("", *DEFAULT_SAY.values())


def wanted(cfg: Config) -> bool:
    """Station IDs only play in jingle mode, when picked as the sound before or after the host."""
    return cfg.brk.transition == "jingle" and SETTING in (cfg.brk.jingle_start, cfg.brk.jingle_end)


def spoken(cfg: Config, lang: str) -> str:
    """What the voice reads for the name: 'How to say it', or the name itself."""
    if is_default(cfg):        # each language's own spelling, whichever one the field shows
        return DEFAULT_SAY.get(lang, DEFAULT_SAY["en"])
    if cfg.station.say_as.strip():
        return cfg.station.say_as.strip()
    return cfg.station.name.strip() + "!"


def _engine(cfg: Config, lang: str) -> str:
    return voice_engine(cfg.tts.voice_for(lang))


def folder(cfg: Config) -> Path:
    if is_default(cfg):
        return BUILT_IN_DIR
    lang = cfg.host.language
    key = f"{VERSION}|{spoken(cfg, lang)}|{lang}|{_engine(cfg, lang)}"
    if _engine(cfg, lang) == "piper":
        key += "|" + cfg.tts.piper_voices.get(lang, "")
    return CACHE_ROOT / hashlib.sha1(key.encode()).hexdigest()[:12]


def available(cfg: Config) -> list[Path]:
    """The finished clips for the host's language (empty while they are still being made)."""
    d = folder(cfg)
    if not (d / "done").exists() and d != BUILT_IN_DIR:
        return []
    lang = cfg.host.language
    return sorted(p for p in d.glob(f"{lang}-*") if p.suffix in (".mp3", ".wav"))


# ---------- making them in the background ----------

_lock = threading.Lock()
_making: set[Path] = set()


def ensure(cfg: Config, done: Callable[[str], None] | None = None) -> bool:
    """Start making the clips if they're wanted and missing. `done(message)` is called from the
    worker thread when finished. Returns True if work was started."""
    if not wanted(cfg) or is_default(cfg) or available(cfg):
        return False
    target = folder(cfg)
    with _lock:
        if target in _making:
            return False
        _making.add(target)

    def work():
        try:
            n = generate(make_speaker(cfg), cfg.host.language, spoken(cfg, cfg.host.language),
                         target, voices=_voices(cfg))
            with _lock:
                busy = set(_making)                      # another thread may still be making one
            for old in CACHE_ROOT.iterdir():             # earlier names: no longer needed
                if old.is_dir() and old != target and old not in busy:
                    shutil.rmtree(old, ignore_errors=True)
            msg = f"{n} station IDs for {cfg.station.name.strip()} are ready."
        except Exception as e:   # TTS errors, disk full: breaks use the plain sounds meanwhile
            log.warning("Could not make station IDs: %s", e)
            msg = f"Couldn't make the station IDs: {e}"
        finally:
            with _lock:
                _making.discard(target)
        log.info(msg)
        if done:
            done(msg)
    threading.Thread(target=work, name="radiohost-station-id", daemon=True).start()
    return True


def _voices(cfg: Config) -> tuple[str, ...]:
    return ("female", "male") if _engine(cfg, cfg.host.language) == "google" else ("piper",)


def make_speaker(cfg: Config) -> Speak:
    """Google's Zephyr/Fenrir voices in the host's locale, or the host's Piper voice."""
    from .tts import GoogleTTS, PiperTTS

    lang = cfg.host.language
    host_voice = cfg.tts.voice_for(lang)
    locale = "-".join(host_voice.split("-")[:2]) if _engine(cfg, lang) == "google" else ""
    engines: dict[str, object] = {}

    def speak(text: str, kind: str) -> np.ndarray:
        if kind not in engines:
            engines[kind] = (GoogleTTS(f"{locale}-Chirp3-HD-{GOOGLE_VOICES[kind]}",
                                       cfg.tts.google_monthly_char_limit) if kind in GOOGLE_VOICES
                             else PiperTTS(cfg.tts.piper_voices[lang], cfg.tts.piper_voices_dir))
        with tempfile.TemporaryDirectory() as tmp:
            path = engines[kind].synthesize(text, Path(tmp) / "say.wav")
            return read_wav(path)
    return speak


def generate(speak: Speak, lang: str, name: str, out: Path,
             voices: tuple[str, ...] = ("female", "male")) -> int:
    """Write every clip for one language into `out` (WAV). Returns how many."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "done").unlink(missing_ok=True)
    said: dict[tuple[str, str], np.ndarray] = {}

    def say(text, kind):
        if (text, kind) not in said:
            said[(text, kind)] = trim(speak(text, kind))
        return said[(text, kind)]

    count = 0
    slogans = SLOGANS.get(lang, SLOGANS["en"])
    for kind in voices:
        for slogan, (first, second) in slogans.items():
            for intro in INTROS:
                clip = make_clip(say(name, kind), say(first, kind), say(second, kind),
                                 VOICE_FX[kind], intro)
                write_wav(out / f"{lang}-{kind}-{slogan}-{intro}.wav", clip)
                count += 1
    (out / "done").touch()
    return count


# ---------- audio helpers ----------

def read_wav(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError(f"{path.name}: only 16-bit WAV is supported")
    x = np.frombuffer(raw, "<i2").astype(float) / 32768
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if rate != R:
        x = np.interp(np.arange(0, len(x), rate / R), np.arange(len(x)), x)
    return x


def write_wav(path: Path, x: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(R)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def _secs(sec: float) -> np.ndarray:
    return np.arange(int(sec * R)) / R


def _norm(x: np.ndarray, peak: float = 1.0) -> np.ndarray:
    m = np.abs(x).max() if len(x) else 0
    return x * (peak / m) if m else x


def place(buf: np.ndarray, clip: np.ndarray, at: float) -> None:
    """Mix clip into buf starting at `at` seconds (parts outside buf are dropped)."""
    i = int(at * R)
    if i < 0:
        clip, i = clip[-i:], 0
    n = min(len(clip), len(buf) - i)
    if n > 0:
        buf[i:i + n] += clip[:n]


def lowpass(x: np.ndarray, cutoff) -> np.ndarray:
    """One-pole lowpass; cutoff (Hz) may be an array, for sweeps."""
    a = 1 - np.exp(-2 * np.pi * np.broadcast_to(cutoff, x.shape) / R)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y


def highpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    return x - lowpass(x, cutoff)


def peak_eq(x: np.ndarray, freq: float, gain_db: float, q: float = 1.0) -> np.ndarray:
    """A peaking EQ band (the usual biquad)."""
    a_ = 10 ** (gain_db / 40)
    w = 2 * np.pi * freq / R
    alpha = np.sin(w) / (2 * q)
    b0, b1, b2 = 1 + alpha * a_, -2 * np.cos(w), 1 - alpha * a_
    a0, a1, a2 = 1 + alpha / a_, -2 * np.cos(w), 1 - alpha / a_
    b0, b1, b2, a1, a2 = b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0
    y = np.empty_like(x)
    x1 = x2 = y1 = y2 = 0.0
    for i in range(len(x)):
        v = b0 * x[i] + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2
        x2, x1, y2, y1 = x1, x[i], y1, v
        y[i] = v
    return y


def compress(x: np.ndarray, threshold: float, ratio: float, attack_ms: float = 3,
             release_ms: float = 80, makeup: float = 3) -> np.ndarray:
    att, rel = np.exp(-1 / (attack_ms * R / 1000)), np.exp(-1 / (release_ms * R / 1000))
    env = np.empty_like(x)
    e = 0.0
    for i, v in enumerate(np.abs(x)):
        e = att * e + (1 - att) * v if v > e else rel * e + (1 - rel) * v
        env[i] = e
    over = np.maximum(env, threshold)
    gain = (threshold * (over / threshold) ** (1 / ratio)) / over
    return x * gain * makeup


def echo(x: np.ndarray, in_gain: float, out_gain: float, delays_ms, decays) -> np.ndarray:
    pad = int(max(delays_ms) * R / 1000)
    y = np.concatenate([x, np.zeros(pad)]) * in_gain
    dry = y.copy()
    for d, k in zip(delays_ms, decays):
        n = int(d * R / 1000)
        y[n:] += dry[:len(dry) - n] * k
    return y * out_gain


def trim(x: np.ndarray, db: float = -45) -> np.ndarray:
    """Cut the silence TTS leaves before and after the words."""
    loud = np.flatnonzero(np.abs(x) > 10 ** (db / 20))
    return x[loud[0]:loud[-1] + 1] if len(loud) else x


def voice_fx(x: np.ndarray, kind: str, wet: bool = True) -> np.ndarray:
    """deep (a little lower, punchy), bright (presence, punchy) or radio (a small speaker)."""
    if kind == "deep":
        x = np.interp(np.arange(0, len(x), 0.92), np.arange(len(x)), x)   # 8 % lower
        x = peak_eq(peak_eq(highpass(x, 80), 250, -3), 3500, 5)
        x = compress(x, 0.08, 6)
    elif kind == "bright":
        x = peak_eq(highpass(x, 120), 4000, 5)
        x = compress(x, 0.08, 6)
    else:   # radio
        x = lowpass(lowpass(highpass(highpass(x, 400), 400), 3200), 3200)
        x = _norm(peak_eq(x, 1500, 4))
        x = 0.7 * x + 0.3 * np.round(x * 512) / 512                     # a touch of grit
        x = compress(x, 0.1, 5)
        return echo(x, 0.8, 0.5, [40], [0.2]) if wet else x
    return echo(x, 0.8, 0.6, [90, 180], [0.3, 0.15]) if wet else x


# ---------- the music ----------

BPM = 128
B = 60 / BPM


def _saw(freq: float, sec: float, rng) -> np.ndarray:
    x = _secs(sec)
    out = np.zeros_like(x)
    detune = (0.0, -0.11, 0.09, -0.05, 0.06)
    for d in detune:
        out += 2 * ((x * freq * 2 ** (d / 12) + rng.random()) % 1) - 1
    return out / len(detune)


def _chord(notes, sec, bright, rng) -> np.ndarray:
    x = _secs(sec)
    c = sum(_saw(f, sec, rng) for f in notes) / len(notes)
    return lowpass(c, 300 + bright * np.exp(-x * 4)) * np.exp(-x * 1.2)


def _kick() -> np.ndarray:
    x = _secs(0.35)
    f = 50 + 120 * np.exp(-x * 30)
    return np.sin(2 * np.pi * np.cumsum(f) / R) * np.exp(-x * 9)


def _hat(rng) -> np.ndarray:
    x = _secs(0.06)
    n = rng.uniform(-1, 1, len(x))
    return highpass(n, 6000) * np.exp(-x * 60) * 0.35


HITS = {"stabs": 1.5, "arp": 2.0}            # seconds of opening before the big hit
_beds: dict[tuple[str, int], np.ndarray] = {}


def bed(intro: str, beats: int) -> np.ndarray:
    """Opening, the hit (sub boom + chord stab), `beats` beats under the voice, an outro sting.
    Mixed, with a little room echo. Seeded, so the same arguments give the same music."""
    if (intro, beats) in _beds:
        return _beds[(intro, beats)]
    rng = np.random.default_rng(3)
    hit = HITS[intro]
    buf = np.zeros(int((hit + B * (beats + 1) + 2.2) * R))
    cm = [261.6, 311.1, 392.0, 466.2]
    if intro == "stabs":
        for k, at in enumerate((hit - 3 * B, hit - 2 * B, hit - B)):
            place(buf, _kick() * 0.9, at)
            place(buf, _chord(cm, 0.22, 4000, rng) * (0.45 + 0.1 * k), at)
    else:   # arp: a rising arpeggio in 16ths
        notes = [261.6, 311.1, 392.0, 523.3]
        for i in range(16):
            f = notes[i % 4] * 2 ** (i // 8)
            pluck = _chord([f, f * 2], 0.2, 1500 + 5000 * i / 16, rng) * np.exp(-_secs(0.2) * 6)
            place(buf, pluck * (0.2 + 0.3 * i / 16), hit - (16 - i) * B / 4)
    xb = _secs(1.8)
    boom = np.sin(2 * np.pi * np.cumsum(60 * np.exp(-xb * 1.5) + 30) / R) * np.exp(-xb * 2.5)
    place(buf, boom * 1.1, hit)
    place(buf, rng.uniform(-1, 1, int(0.25 * R)) * np.exp(-_secs(0.25) * 25) * 0.6, hit)
    place(buf, _chord([261.6, 311.1, 392.0, 587.3], 2.5, 6000, rng) * 1.2, hit)
    for k in range(beats):
        at = hit + B * (k + 1)
        place(buf, _kick() * 0.9, at)
        place(buf, _hat(rng), at + B / 2)
        place(buf, _chord([207.7, 311.1, 392.0], 0.25, 2500, rng) * 0.5, at + B / 2)
    end = hit + B * (beats + 1)
    for i, f in enumerate((523.3, 622.3, 784.0)):
        place(buf, _chord([f, f * 2], 0.3, 5000, rng) * 0.5, end + i * 0.09)
    place(buf, _chord([261.6, 392.0, 523.3, 784.0], 1.6, 7000, rng), end + 0.3)
    place(buf, boom[: int(0.8 * R)] * 0.7, end + 0.3)
    music = echo(_norm(buf, 0.8), 0.8, 0.5, [60, 113, 170], [0.35, 0.25, 0.15])
    _beds[(intro, beats)] = music
    return music


# ---------- one clip ----------

def first_syllable(dry: np.ndarray) -> int:
    """Samples up to the first dip after the first vowel ("Seg|ue"). 0 if there's no clear one."""
    fr = R // 100
    e = np.array([np.sqrt(np.mean(dry[i:i + fr] ** 2)) for i in range(0, min(len(dry), int(0.7 * R)), fr)])
    if len(e) < 5 or not e.max():
        return 0
    e = e / e.max()
    loud = np.flatnonzero(e > 0.6)
    if not len(loud):
        return 0
    start = loud[0]
    after = e[start:start + 25]
    dip = start + int(np.argmin(after))
    if e[dip] > 0.4 or dip * fr < 0.1 * R:      # no real gap between syllables
        return 0
    return dip * fr


def make_clip(name: np.ndarray, first: np.ndarray, second: np.ndarray, fx: str,
              intro: str) -> np.ndarray:
    """name / first / second: the trimmed, dry voice. Returns the finished clip (peak 0.9)."""
    dry_name = voice_fx(name, fx, wet=False)
    a = _norm(voice_fx(name, fx)) * 0.95
    b = _norm(voice_fx(first, fx)) * 0.85
    c = _norm(voice_fx(second, "radio")) * 0.85
    v = np.concatenate([a, np.zeros(int(0.3 * R)), b, np.zeros(int(0.25 * R)), c])
    beats = max(6, int(np.ceil((len(v) / R + 0.4) / B)))
    music = bed(intro, beats).copy()
    hit = HITS[intro]
    at = hit + 0.15
    # duck the music under the voice
    env = np.zeros_like(music)
    place(env, np.abs(v), at)
    env = lowpass(lowpass(env, 8), 8)
    mix = music * (1 - 0.65 * env / (env.max() or 1))
    place(mix, v, at)
    # the roll: "Seg - Seg - Se-Se-" running straight into the full name
    cut = first_syllable(dry_name)
    if cut:
        syl = a[:cut]
        t = at
        steps = (B / 2, B / 2, B / 4, B / 4)
        t -= sum(steps)
        for step in steps:
            piece = syl[: min(len(syl), int(step * R * 0.95))].copy()
            fade = min(len(piece), int(0.01 * R))
            piece[len(piece) - fade:] *= np.linspace(1, 0, fade)
            place(mix, piece * 0.95, t)
            t += step
    return _norm(mix, 0.9)
