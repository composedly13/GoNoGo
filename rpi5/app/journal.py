"""Append-only JSONL journal of hub events (measurement source for V3-V8).

One file per UTC day under ``<state_dir>/journal``. Each line is one
``HubEvent`` plus the Pi wall-clock time it was written. Raw receipts stay
in SQLite; this file is the timeline the report script reads.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from .hub import HubEvent


class EventJournal:
    def __init__(self, directory: str | Path, *,
                 utc_clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self._dir = Path(directory)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._utc = utc_clock
        self._lock = threading.Lock()
        self._day: str | None = None
        self._handle: TextIO | None = None
        self.path: Path | None = None

    def _file(self, now: datetime) -> TextIO:
        day = now.strftime("%Y%m%d")
        if day != self._day or self._handle is None:
            if self._handle is not None:
                self._handle.close()
            self.path = self._dir / f"events-{day}.jsonl"
            self._handle = self.path.open("a", encoding="utf-8")
            self._day = day
        return self._handle

    def write(self, event: HubEvent) -> None:
        now = self._utc()
        record = {"utc": now.isoformat(timespec="milliseconds"), **asdict(event)}
        line = json.dumps(record, ensure_ascii=False, default=str)
        with self._lock:
            handle = self._file(now)
            handle.write(line + "\n")
            handle.flush()

    def close(self) -> None:
        with self._lock:
            if self._handle is not None:
                self._handle.close()
                self._handle = None


def read_journal(path: str | Path) -> list[dict]:
    events = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # a torn last line after a crash
    return events
