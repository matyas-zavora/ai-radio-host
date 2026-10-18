#!/usr/bin/env python3
"""Make the Segue FM station IDs that ship with the app (radiohost/sounds/station-id/*.mp3).

    python tools/make_station_ids.py

Uses the same generator the app uses for other station names (radiohost/station_id.py), with
Google's Chirp 3 HD voices (needs GOOGLE_APPLICATION_CREDENTIALS, e.g. in .env; about 1,000
characters of the free tier) and ffmpeg to encode MP3, which every audio player here can play
(pw-play/paplay through libsndfile, mpv, and afplay on macOS).
"""

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from radiohost import station_id  # noqa: E402
from radiohost.config import LANGUAGES, Config  # noqa: E402


def main() -> None:
    out = station_id.BUILT_IN_DIR
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.mp3"):
        old.unlink()
    for lang in LANGUAGES:
        cfg = Config()
        cfg.host.language = lang
        with tempfile.TemporaryDirectory() as tmp:
            n = station_id.generate(station_id.make_speaker(cfg), lang,
                                    station_id.DEFAULT_SAY[lang], Path(tmp))
            for wav in sorted(Path(tmp).glob("*.wav")):
                subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(wav),
                                "-ac", "1", "-b:a", "96k", str(out / wav.with_suffix(".mp3").name)],
                               check=True)
        print(f"{lang}: {n} clips")
    size = sum(f.stat().st_size for f in out.glob("*.mp3"))
    print(f"{out}: {size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
