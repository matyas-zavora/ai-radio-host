"""Send the settings and keys to the Android app.

The QR code holds only this computer's address, a one-time token and a fresh AES-256 key.
The phone fetches the data over the local network, encrypted with that key, so nobody
without the QR code can read it. One download, then the server stops; or after 2 minutes.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import Config

log = logging.getLogger(__name__)

TIMEOUT = 120   # seconds the QR code stays valid
PORT = 47823    # fixed, so a firewall can let it in once (firewall_hint)


def payload(cfg: Config) -> dict:
    """What the phone needs: keys, and the settings it has an equivalent for."""
    google = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    try:
        google_key = Path(google).expanduser().read_text() if google else ""
    except OSError:
        google_key = ""
    return {
        "v": 1,
        "claude_key": os.environ.get("ANTHROPIC_API_KEY", ""),
        "workspace_id": os.environ.get("ANTHROPIC_WORKSPACE_ID", ""),
        "google_key": google_key,
        "model": cfg.llm.model, "effort": cfg.llm.effort,
        "language": cfg.host.language, "host_name": cfg.host.name,
        "personality": cfg.host.personality,
        "station": cfg.station.name, "station_every": cfg.station.every,
        "every_n": cfg.brk.every_n_tracks, "transition": cfg.brk.transition,
    }


def local_ip() -> str:
    """The address other devices on the network reach this computer at (no packet is sent)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]


def firewall_hint() -> str | None:
    """The command that opens PORT, if firewalld is running and blocks it (no root needed to ask)."""
    import shutil
    import subprocess
    if not shutil.which("firewall-cmd"):
        return None
    try:
        r = subprocess.run(["firewall-cmd", "--query-port", f"{PORT}/tcp"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.stdout.strip() != "no":   # "yes", or firewalld not running
        return None
    return (f"sudo firewall-cmd --permanent --add-port={PORT}/tcp && "
            "sudo firewall-cmd --reload")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Transfer:
    """One encrypted download for the phone. `qr` is the text to show as a QR code."""

    def __init__(self, data: dict, on_done: Callable[[bool], None] = lambda ok: None,
                 host: str | None = None):
        key, self.token = AESGCM.generate_key(256), secrets.token_urlsafe(16)
        nonce = os.urandom(12)
        self._body = nonce + AESGCM(key).encrypt(nonce, json.dumps(data).encode(), None)
        self._on_done = on_done
        self._sent = threading.Event()
        transfer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                ok = hmac.compare_digest(self.path, "/" + transfer.token) and not transfer._sent.is_set()
                if not ok:
                    self.send_error(404)
                    return
                transfer._sent.set()
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(transfer._body)))
                self.end_headers()
                self.wfile.write(transfer._body)
                threading.Thread(target=transfer.stop, args=(True,), daemon=True).start()

            def log_message(self, *a):   # no request lines (with the token) in the log
                pass

        try:
            self._server = HTTPServer(("0.0.0.0", PORT), Handler)
        except OSError:   # in use (another transfer?): any free port
            self._server = HTTPServer(("0.0.0.0", 0), Handler)
        ip = host or local_ip()
        self.qr = (f"seguefm://import?a={ip}:{self._server.server_port}"
                   f"&t={self.token}&k={_b64(key)}")
        self._timer = threading.Timer(TIMEOUT, self.stop, args=(False,))
        self._stopped = threading.Lock()

    def start(self) -> "Transfer":
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self._timer.start()
        log.info("Waiting for the phone (%ds)", TIMEOUT)
        return self

    def stop(self, ok: bool = False) -> None:
        if not self._stopped.acquire(blocking=False):
            return   # already stopped
        self._timer.cancel()
        self._server.shutdown()
        self._server.server_close()
        log.info("Phone transfer %s", "done" if ok else "closed")
        self._on_done(ok)
