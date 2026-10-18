"""Sending settings to the phone: all in the QR code, small enough to scan off a screen."""

import segno

from radiohost import phone
from radiohost.config import Config


def test_everything_fits_a_scannable_code(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "x" * 95)   # a real key's length
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_" + "y" * 24)
    cfg = Config()
    cfg.host.personality = "a long personality " * 20
    text = phone.qr_text(phone.payload(cfg))
    data = phone.read_qr(text)
    assert data["claude_key"].startswith("sk-ant-") and data["station"] == "Segue FM"
    assert "google_key" not in data
    assert "sk-ant" not in text and "Segue" not in text   # a QR reader shows only noise
    assert segno.make(text, error="m").version <= 20   # stays easy to scan from a monitor
