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

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import Config

KEY = bytes.fromhex("864ac473f983065e3818991cdeeb503a47b6e235c37a22ab76c3ea577b81f566")   # the same in PcImport.kt


def payload(cfg: Config) -> dict:
    """What the phone needs: the key, and the settings it has an equivalent for.
    shortcut: no Google key (it would make the code too dense); add it with Google voices on the phone."""
    return {
        "v": 1,
        "claude_key": os.environ.get("ANTHROPIC_API_KEY", ""),
        "workspace_id": os.environ.get("ANTHROPIC_WORKSPACE_ID", ""),
        "model": cfg.llm.model, "effort": cfg.llm.effort,
        "language": cfg.host.language, "host_name": cfg.host.name,
        "personality": cfg.host.personality,
        "station": cfg.station.name, "station_every": cfg.station.every,
        "every_n": cfg.brk.every_n_tracks, "transition": cfg.brk.transition,
    }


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
