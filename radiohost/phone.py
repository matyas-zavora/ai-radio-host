"""Send the settings and the Claude key to the Android app in a QR code.

Everything is in the code itself (compressed), so no network or firewall is involved.
Anyone who photographs the code gets the key, so it's shown only while the dialog is open.
"""

from __future__ import annotations

import base64
import json
import os
import zlib

from .config import Config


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
    return "seguefm://import?d=" + base64.urlsafe_b64encode(packed).rstrip(b"=").decode()


def read_qr(text: str) -> dict:
    """The phone's side, here for the tests."""
    d = text.split("?d=", 1)[1]
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(d + "=" * (-len(d) % 4))))
