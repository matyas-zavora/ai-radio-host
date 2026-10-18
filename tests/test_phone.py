"""Sending settings to the phone: one encrypted download, then nothing."""

import base64
import json
import threading
import urllib.parse

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from radiohost import phone
from radiohost.config import Config


def test_one_encrypted_download_then_closed(monkeypatch, tmp_path):
    key_file = tmp_path / "gcp.json"
    key_file.write_text('{"type": "service_account"}')
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(key_file))
    done = threading.Event()
    results = []
    t = phone.Transfer(phone.payload(Config()), lambda ok: (results.append(ok), done.set()),
                       host="127.0.0.1").start()
    q = urllib.parse.parse_qs(urllib.parse.urlparse(t.qr).query)
    url = f"http://{q['a'][0]}/{q['t'][0]}"
    assert httpx.get(f"http://{q['a'][0]}/wrong").status_code == 404
    body = httpx.get(url).content
    assert b"sk-test" not in body                       # never in the clear on the network
    key = base64.urlsafe_b64decode(q["k"][0] + "==")
    data = json.loads(AESGCM(key).decrypt(body[:12], body[12:], None))
    assert data["claude_key"] == "sk-test" and data["google_key"] == '{"type": "service_account"}'
    assert data["station"] == "Segue FM"
    assert done.wait(5) and results == [True]
    try:
        httpx.get(url, timeout=1)
        assert False, "the server should be gone"
    except httpx.HTTPError:
        pass


def test_expires_unused():
    results = []
    t = phone.Transfer({"v": 1}, results.append, host="127.0.0.1")
    t.start()
    t.stop()            # what the 2-minute timer does
    t.stop()            # twice is harmless
    assert results == [False]
