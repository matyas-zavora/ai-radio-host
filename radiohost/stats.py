"""Usage statistics: one JSON line per event in a local file, never sent anywhere.
Counts and costs only, no song names (Spotify's terms restrict storing their data)."""

from __future__ import annotations

import calendar
import json
import logging
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import STATE_DIR

log = logging.getLogger(__name__)

FILE = STATE_DIR / "stats.jsonl"
SKIPS = {"late": "Not ready in time", "music": "The music changed",
         "error": "Something failed", "handover": "Handover came too late"}
DAYS = 30   # the chart
_lock = threading.Lock()


def record(kind: str, **fields) -> None:
    """kind: "made" (AI + voice spent), "played", "skipped" (why = a SKIPS key), "air" (s)."""
    line = json.dumps({"k": kind, "t": round(time.time()), **fields})
    with _lock:   # breaks are made on worker threads
        try:
            FILE.parent.mkdir(parents=True, exist_ok=True)
            with FILE.open("a") as f:
                f.write(line + "\n")
        except OSError as e:
            log.warning("Couldn't save statistics: %s", e)


def load(path: Path | None = None) -> list[dict]:
    try:
        lines = (path or FILE).read_text().splitlines()
    except OSError:
        return []
    events = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:   # a line cut off by a crash
            continue
        if isinstance(e, dict) and "k" in e and "t" in e:
            events.append(e)
    return events


def reset() -> None:
    with _lock:
        FILE.unlink(missing_ok=True)


def summary(events: list[dict], now: datetime | None = None) -> dict:
    now = now or datetime.now()
    today = now.date()
    week = today - timedelta(days=today.weekday())
    month = today.replace(day=1)
    days = {today - timedelta(days=i): [0, 0] for i in range(DAYS - 1, -1, -1)}  # [played, skipped]
    s = {"today": 0, "week": 0, "all": 0, "skipped": 0, "air": 0.0, "made": 0, "cost": 0.0,
         "cost_month": 0.0, "tokens": [0, 0], "reasons": Counter(), "models": Counter(),
         "hosts": defaultdict(lambda: {"breaks": 0, "air": 0.0, "farewell": 0, "arrival": 0})}
    for e in events:
        day = date.fromtimestamp(e["t"])
        k = e["k"]
        if k == "played":
            s["all"] += 1
            s["today"] += day == today
            s["week"] += day >= week
            h = s["hosts"][e.get("host", "")]
            h["breaks"] += 1
            if e.get("type") in ("farewell", "arrival"):
                h[e["type"]] += 1
            if day in days:
                days[day][0] += 1
        elif k == "skipped":
            s["skipped"] += 1
            s["reasons"][SKIPS.get(e.get("why"), "Something failed")] += 1
            if day in days:
                days[day][1] += 1
        elif k == "made":
            cost = float(e.get("cost", 0))
            s["made"] += 1
            s["cost"] += cost
            s["cost_month"] += cost if day >= month else 0
            s["models"][e.get("model", "?")] += cost
            s["tokens"][0] += int(e.get("in", 0))
            s["tokens"][1] += int(e.get("out", 0))
        elif k == "air":
            s["air"] += float(e.get("s", 0))
            s["hosts"][e.get("host", "")]["air"] += float(e.get("s", 0))
    tried = s["all"] + s["skipped"]
    s["days"] = days
    s["played_share"] = s["all"] / tried if tried else None
    s["cost_per_break"] = s["cost"] / s["made"] if s["made"] else 0.0
    s["cost_per_day"] = s["cost_month"] / today.day
    s["month_estimate"] = s["cost_per_day"] * calendar.monthrange(today.year, today.month)[1]
    s["top_model"] = s["models"].most_common(1)[0][0] if s["cost"] else None
    return s
