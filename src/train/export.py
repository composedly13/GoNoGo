"""Training export: Pi Recorder SQLite -> ``features_v1.csv`` (contract 7.1).

Standard library only, so it runs on the Pi or a laptop. Part 3 reads the CSV
with numpy:

* columns are in contract order, ``device_id, boot_id, seq, timestamp,
  session_id, f00..f67, label``;
* ``session_id`` is an integer, for session-level splits (7.2);
* every label is 0 or 1. Rows that cannot be labeled go to ``excluded.csv``
  with a reason, never into the training file;
* ``np.loadtxt(path, delimiter=",", skiprows=1, usecols=range(4, 74),
  dtype=np.int16)`` returns session_id, f00..f67, and label.

Features are the bytes the hub stored at decision time (``feature_vectors``),
not a recomputation, so training data matches what the Tiny AI saw.
"""

from __future__ import annotations

import bisect
import contextlib
import csv
import hashlib
import json
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from trace.interaction import resolve_direction

from .labels import HORIZON_MS, Break, LabelRecord, label_sample

FEATURE_SPEC = 1
N_FEATURES = 68
COLUMNS = ("device_id", "boot_id", "seq", "timestamp", "session_id",
           *(f"f{i:02d}" for i in range(N_FEATURES)), "label")
NUMPY_USECOLS = (4, 4 + 1 + N_FEATURES + 1)  # range(4, 74)
EXCLUDED_COLUMNS = ("interaction_id", "device_id", "boot_id", "seq", "timestamp", "session_id",
                    "reason")
LABEL_RULE = "pi5-nrf54-contract 6.2/6.2a/6.2b (v1.1 proposal, Part 2-3 content agreement)"


class ExportRefused(RuntimeError):
    """The export would mislabel its data (mock as real, unverified Source, old DB)."""


def _seconds(stamp: str) -> float:
    at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    if at.tzinfo is None:
        raise ValueError(f"timestamp without timezone: {stamp}")
    return at.timestamp()


@dataclass
class ExportResult:
    rows: list[tuple] = field(default_factory=list)
    excluded: list[tuple] = field(default_factory=list)
    sessions: list[dict] = field(default_factory=list)
    mock: bool = False
    reasons: Counter = field(default_factory=Counter)
    labels: Counter = field(default_factory=Counter)
    journal_check: str = "not_checked"


def journal_breaks(events: Iterable[dict]) -> list[Break]:
    """Observation outages from the hub journal (MQTT input down, ESP offline)."""

    breaks: list[Break] = []
    open_since: dict[str, float] = {}
    for event in events:
        if event.get("kind") != "input_status" or "utc" not in event:
            continue
        data = event.get("data") or {}
        source, state = str(data.get("source", "")), data.get("state")
        if source == "mqtt":
            key, down, device = "mqtt", state != "connected", None
        elif source.startswith("esp:") and state in ("online", "offline"):
            # Other ESP notes (e.g. trace_dropped) are not reachability changes.
            key, down, device = source, state == "offline", source[4:]
        else:
            continue
        at = _seconds(event["utc"])
        if down and key not in open_since:
            open_since[key] = at
        elif not down and key in open_since:
            breaks.append(Break(open_since.pop(key), at, "input_outage", device))
    for key, start in open_since.items():
        breaks.append(Break(start, float("inf"), "input_outage",
                            None if key == "mqtt" else key[4:]))
    return breaks


def collect(db_path: str | Path, *, journal_events: Sequence[dict] | None,
            pause_s: float, horizon_ms: int = HORIZON_MS) -> ExportResult:
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True)) as db:
        return _collect(db, journal_events=journal_events, pause_s=pause_s,
                        horizon_ms=horizon_ms)


def _collect(db: sqlite3.Connection, *, journal_events, pause_s, horizon_ms) -> ExportResult:
    if db.execute("PRAGMA user_version").fetchone()[0] < 2:
        raise ExportRefused("recorder database predates stored feature vectors (schema v2)")
    result = ExportResult()
    result.mock = db.execute(
        "SELECT 1 FROM raw_receipts WHERE transport = 'mock' LIMIT 1").fetchone() is not None

    rows = db.execute(
        "SELECT t.interaction_id, t.device_id, t.boot_id, t.seq, t.timestamp_utc, t.mono_ms, "
        "t.source_class, t.source_token, t.command_kind, t.resolved_target, t.pre_state, "
        "t.post_state, t.result, r.received_at_utc FROM interaction_traces AS t "
        "JOIN raw_receipts AS r ON r.receipt_id = t.first_receipt_id"
    ).fetchall()
    records: dict[str, LabelRecord] = {}
    stamps: dict[str, str] = {}
    for (iid, device, boot, seq, stamp, mono, cls, token, command, target, pre, post, res,
         received) in rows:
        records[iid] = LabelRecord(iid, device, boot, target, seq, mono, _seconds(received), cls,
                                   token, resolve_direction(command, bool(post)), pre != post,
                                   res == "SUCCESS")
        stamps[iid] = stamp
    by_device: dict[tuple[str, str], list[LabelRecord]] = {}
    for record in records.values():
        by_device.setdefault((record.device_id, record.boot_id), []).append(record)

    features = {iid: (spec, blob, first) for iid, spec, blob, first in db.execute(
        "SELECT interaction_id, feature_spec, features, lookback_first_interaction_id "
        "FROM feature_vectors")}
    episode_of = dict(db.execute("SELECT interaction_id, episode_id FROM gate_decisions"))

    # Sessions = episodes in start order; hub runs start with a scene-less episode.
    episodes = db.execute(
        "SELECT episode_id, scene_code, started_at_utc, ended_at_utc FROM episodes "
        "ORDER BY started_at_utc, rowid").fetchall()
    session_of = {eid: index for index, (eid, *_rest) in enumerate(episodes, start=1)}
    run_starts = sorted(_seconds(start) for _eid, scene, start, _end in episodes if scene is None)

    activity = [r.received_s for r in records.values()]
    for (stamp,) in db.execute(
            "SELECT decided_at_utc FROM gate_decisions UNION ALL "
            "SELECT recorded_at_utc FROM operation_markers UNION ALL "
            "SELECT applied_at_utc FROM automation_actions WHERE applied_at_utc IS NOT NULL "
            "UNION ALL SELECT ended_at_utc FROM episodes WHERE ended_at_utc IS NOT NULL "
            "UNION ALL SELECT received_at_utc FROM raw_receipts"):
        activity.append(_seconds(stamp))

    # Observation of one hub run reaches its last recorded activity (or clean shutdown).
    bounds = [float("-inf"), *run_starts[1:], float("inf")]
    run_end = [float("-inf")] * (len(bounds) - 1)
    for t in activity:
        index = bisect.bisect_right(bounds, t) - 1
        run_end[index] = max(run_end[index], t)

    def observed_until(at_s: float) -> float:
        index = bisect.bisect_right(bounds, at_s) - 1
        return max(run_end[index], at_s)

    breaks = _db_breaks(db, records, pause_s)
    if journal_events is not None:
        breaks.extend(journal_breaks(journal_events))
        result.journal_check = "checked"

    session_rows: Counter = Counter()
    for record in sorted(records.values(), key=lambda r: (r.device_id, r.boot_id, r.mono_ms)):
        iid = record.key
        session = session_of.get(episode_of.get(iid))
        base = (record.device_id, record.boot_id, record.seq, stamps[iid])
        stored = features.get(iid)
        if stored is None:
            reason = "no_online_features"
        elif stored[0] != FEATURE_SPEC or len(stored[1]) != N_FEATURES:
            reason = "feature_spec_mismatch"
        elif session is None:
            reason = "no_decision_session"
        else:
            first = records.get(stored[2], record)
            label = label_sample(record, by_device[(record.device_id, record.boot_id)], breaks,
                                 lookback_start_s=first.received_s,
                                 observed_until_s=observed_until(record.received_s),
                                 horizon_ms=horizon_ms)
            if label.value is not None:
                result.rows.append((*base, session, *stored[1], label.value))
                result.labels[label.value] += 1
                session_rows[session] += 1
                continue
            reason = label.reason
        result.excluded.append((iid, *base, "" if session is None else session, reason))
        result.reasons[reason] += 1

    result.sessions = [
        {"session_id": session_of[eid], "episode_id": eid, "scene": scene,
         "started_at_utc": start, "ended_at_utc": end, "rows": session_rows[session_of[eid]]}
        for eid, scene, start, end in episodes
    ]
    return result


def _db_breaks(db: sqlite3.Connection, records: dict[str, LabelRecord],
               pause_s: float) -> list[Break]:
    breaks: list[Break] = []
    releases = sorted(_seconds(at) for (at,) in db.execute(
        "SELECT applied_at_utc FROM automation_actions WHERE action_kind = 'release_pause' "
        "AND status = 'applied' AND applied_at_utc IS NOT NULL"))
    for (at,) in db.execute(
            "SELECT applied_at_utc FROM automation_actions WHERE action_kind = "
            "'pause_next_generation' AND status = 'applied' AND applied_at_utc IS NOT NULL"):
        start = _seconds(at)
        end = min([start + pause_s, *(r for r in releases if r >= start)])
        breaks.append(Break(start, end, "a_pause"))
    for kind, at in db.execute("SELECT marker_kind, recorded_at_utc FROM operation_markers"):
        breaks.append(Break(_seconds(at), _seconds(at), kind))
    for (at,) in db.execute(
            "SELECT r.received_at_utc FROM receipt_assessments AS a "
            "JOIN raw_receipts AS r ON r.receipt_id = a.receipt_id WHERE a.validity = 'invalid'"):
        breaks.append(Break(_seconds(at), _seconds(at), "invalid_receipt"))
    for at, device in db.execute(
            "SELECT r.received_at_utc, t.device_id FROM receipt_assessments AS a "
            "JOIN raw_receipts AS r ON r.receipt_id = a.receipt_id "
            "JOIN interaction_traces AS t ON t.interaction_id = a.interaction_id "
            "WHERE a.sequence_status = 'conflict'"):
        breaks.append(Break(_seconds(at), _seconds(at), "conflicting_record", device))
    first_seen: dict[tuple[str, str], float] = {}
    for record in records.values():
        key = (record.device_id, record.boot_id)
        first_seen[key] = min(first_seen.get(key, record.received_s), record.received_s)
    per_device: dict[str, list[float]] = {}
    for (device, _boot), at in first_seen.items():
        per_device.setdefault(device, []).append(at)
    for device, starts in per_device.items():
        for at in sorted(starts)[1:]:  # every boot after the first one seen
            breaks.append(Break(at, at, "reboot", device))
    return breaks


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write(result: ExportResult, out_dir: Path, *, manifest: dict) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    data_path, excluded_path = out_dir / "features_v1.csv", out_dir / "excluded.csv"
    for path, header, rows in ((data_path, COLUMNS, result.rows),
                               (excluded_path, EXCLUDED_COLUMNS, result.excluded)):
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
    full = {
        "format": "features_v1.csv", "feature_spec": FEATURE_SPEC, "columns": list(COLUMNS),
        "numpy_usecols": list(range(*NUMPY_USECOLS)), "label_rule": LABEL_RULE,
        "horizon_s": HORIZON_MS / 1000, "rows": len(result.rows),
        "labels": {str(k): v for k, v in sorted(result.labels.items())},
        "excluded": dict(sorted(result.reasons.items())), "sessions": result.sessions,
        "mock": result.mock, "journal_check": result.journal_check,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        **manifest,
        "files": {"features_v1.csv": _sha256(data_path), "excluded.csv": _sha256(excluded_path)},
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(full, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return full
