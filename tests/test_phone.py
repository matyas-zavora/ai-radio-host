"""Sending settings to the phone: all in the QR code, small enough to scan off a screen."""

import base64
import json

import segno
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from radiohost import phone
from radiohost.config import Config, add_host


def test_everything_fits_a_scannable_code(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-" + "x" * 95)   # a real key's length
    monkeypatch.setenv("ANTHROPIC_WORKSPACE_ID", "wrkspc_" + "y" * 24)
    cfg = Config()
    cfg.host.profiles = {"Felix": "a long personality " * 15}
    cfg.host.name, cfg.host.personality = "Felix", cfg.host.profiles["Felix"]
    add_host(cfg.host, "Sunny", "another long personality " * 12)
    cfg.host.voices = {"en": {"Felix": "en-US-Chirp3-HD-Achird", "Sunny": "en_US-amy-medium"}}
    cfg.brk.jingle_start = "/home/me/jingles"
    text = phone.qr_text(phone.payload(cfg))
    data = phone.read_qr(text)
    assert data["claude_key"].startswith("sk-ant-") and data["station"] == "Segue FM"
    assert [h["voices"] for h in data["hosts"]] == [{"en": "en-US-Chirp3-HD-Achird"}, {}]   # no Piper
    assert data["jingle_start"] == "" and "google_key" not in data   # own files stay on the PC
    assert "sk-ant" not in text and "Segue" not in text   # a QR reader shows only noise
    assert segno.make(text, error="m").version <= 22   # stays easy to scan from a monitor


def test_google_key_goes_in_its_own_code(tmp_path, monkeypatch):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    (tmp_path / "sa.json").write_text(json.dumps({"client_email": "tts@x.iam.gserviceaccount.com",
                                                  "private_key": pem}))
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "sa.json"))
    text = phone.qr_text(phone.google_payload())
    data = phone.read_qr(text)
    pq = base64.b64decode(data["google_pq"])
    p, q = int.from_bytes(pq[:128], "big"), int.from_bytes(pq[128:], "big")
    assert data["google_email"].startswith("tts@") and p * q == key.private_numbers().public_numbers.n
    assert "PRIVATE" not in text and segno.make(text, micro=False).version <= 18   # scannable off a screen
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(tmp_path / "missing.json"))
    assert phone.google_payload() is None
