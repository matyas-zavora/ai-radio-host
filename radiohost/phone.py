"""Send the settings and the Claude key to the Android app in a QR code.

Everything is in the code itself (compressed, then AES-GCM), so no network or firewall is
involved. The key is built into both apps, so a QR reader shows only noise.
shortcut: the app is open source, so the key is public: this hides the data from a casual scan,
not from someone who reads the code; use a PIN-derived key if that ever matters.
"""

from __future__ import annotations

import base64
import json
import os
import zlib
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import Config, voice_engine

KEY = bytes.fromhex("864ac473f983065e3818991cdeeb503a47b6e235c37a22ab76c3ea577b81f566")   # the same in PcImport.kt


def payload(cfg: Config) -> dict:
    """What the phone needs: the key, and the settings it has an equivalent for.
    Voices: Google ones carry over; a Piper voice becomes "" (the phone's own voice)."""
    h, b = cfg.host, cfg.brk
    voices = {lang: {name: v for name, v in by_host.items() if voice_engine(v) == "google"}
              for lang, by_host in h.voices.items()}
    return {
        "v": 2,
        "claude_key": os.environ.get("ANTHROPIC_API_KEY", ""),
        "workspace_id": os.environ.get("ANTHROPIC_WORKSPACE_ID", ""),
        "model": cfg.llm.model, "effort": cfg.llm.effort,
        "language": h.language, "host_name": h.name, "personality": h.personality,
        "hosts": [{"name": n, "personality": p,
                   "voices": {lang: by[n] for lang, by in voices.items() if by.get(n)}}
                  for n, p in (h.profiles or {h.name: h.personality}).items()],
        "station": cfg.station.name, "station_every": cfg.station.every,
        "rotation": cfg.rotation.enabled, "rotation_minutes": cfg.rotation.minutes,
        "every_n": b.every_n_tracks, "transition": b.transition, "jingle_fade": b.jingle_fade,
        # a sound file of your own stays on the PC: the phone plays its built-in sounds instead
        "jingle_start": b.jingle_start if b.jingle_start in ("", "none", "station-id") else "",
        "jingle_end": b.jingle_end if b.jingle_end in ("", "none", "station-id") else "",
        "bed": "none" if b.bed == "none" else "", "bed_level": b.bed_level,
    }


def google_payload() -> dict | None:
    """The Google voices key, for a second code. Only what signing in needs: the account's address
    and the key's two primes (256 bytes; the phone rebuilds the rest), so the code stays scannable."""
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    try:
        sa = json.loads(Path(path).expanduser().read_text())
        key = serialization.load_pem_private_key(sa["private_key"].encode(), None)
        nums = key.private_numbers()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    size = (key.key_size + 15) // 16   # bytes per prime
    if nums.public_numbers.e != 65537:   # the phone assumes the usual exponent
        return None
    pq = nums.p.to_bytes(size, "big") + nums.q.to_bytes(size, "big")
    return {"v": 2, "google_email": sa["client_email"], "google_pq": base64.b64encode(pq).decode()}


def qr_text(data: dict) -> str:
    packed = zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 9)
    nonce = os.urandom(12)
    sealed = nonce + AESGCM(KEY).encrypt(nonce, packed, None)
    return "seguefm://import?e=" + base64.urlsafe_b64encode(sealed).rstrip(b"=").decode()


def read_qr(text: str) -> dict:
    """The phone's side, here for the tests."""
    e = text.split("?e=", 1)[1]
    sealed = base64.urlsafe_b64decode(e + "=" * (-len(e) % 4))
    return json.loads(zlib.decompress(AESGCM(KEY).decrypt(sealed[:12], sealed[12:], None)))
