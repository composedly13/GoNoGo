"""Export the training CSV for Part 3 (contract 7.1). Standard library only.

    python scripts/rpi5/export_features.py /var/lib/gonogo/gonogo.sqlite3 \
        --journal /var/lib/gonogo/journal/events-*.jsonl \
        --p0-evidence "<ledger entry>" --out /home/gonogo/export-20261015

Writes ``features_v1.csv`` (labels 0/1 only), ``excluded.csv`` (rows that
could not be labeled, with the reason), and ``manifest.json``. The output is
a dataset: it must not go into Git. Inside this repository only ignored
paths (``tmp/``, ``experiments/runs/``, ``experiments/results/``,
``datasets/``) are accepted. Stop the hub first (``systemctl stop gonogo-hub``)
so the database does not change while it is read.

Refuses to run on mock data unless ``--allow-mock`` is given, and the
manifest then says ``"mock": true``. Real data needs ``--p0-evidence``,
because Source Attribution must pass the Kill Test before data is collected
for training.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from rpi5.app.journal import read_journal  # noqa: E402
from train.export import ExportRefused, collect, write  # noqa: E402

IGNORED_OUTPUTS = ("tmp", "experiments/runs", "experiments/results", "datasets")


def check_out_dir(out: Path) -> None:
    resolved = out.resolve()
    try:
        relative = resolved.relative_to(ROOT)
    except ValueError:
        return  # outside the repository
    if not any(relative.as_posix() == p or relative.as_posix().startswith(p + "/")
               for p in IGNORED_OUTPUTS):
        raise ExportRefused(f"output inside the repository must be under {', '.join(IGNORED_OUTPUTS)}")


def code_revision() -> str:
    try:
        done = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True,
                              text=True, timeout=5, check=True)
        return done.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export features_v1.csv for training")
    parser.add_argument("db", help="Recorder SQLite file (opened read-only)")
    parser.add_argument("--out", required=True, help="output directory (never committed)")
    parser.add_argument("--journal", nargs="*", default=None,
                        help="hub journal files; MQTT/ESP outages become observation breaks")
    parser.add_argument("--no-journal-check", action="store_true",
                        help="export without outage checks (recorded in the manifest)")
    parser.add_argument("--pause-s", type=float, default=60.0,
                        help="A pause length used by the hub (hub.toml safety.pause_s)")
    parser.add_argument("--allow-mock", action="store_true", help="accept mock receipts")
    parser.add_argument("--p0-evidence", default="", help="ledger entry of the passed Kill Test")
    args = parser.parse_args(argv)

    try:
        if not args.journal and not args.no_journal_check:
            raise ExportRefused("pass --journal files, or --no-journal-check to export without "
                                "outage checks")
        if args.pause_s <= 0:
            raise ExportRefused("--pause-s must be positive")
        out = Path(args.out)
        check_out_dir(out)
        events = None
        if args.journal:
            events = [e for path in args.journal for e in read_journal(path)]
        result = collect(args.db, journal_events=events, pause_s=args.pause_s)
        if result.mock and not args.allow_mock:
            raise ExportRefused("database holds mock receipts; pass --allow-mock for a rehearsal")
        if not result.mock and not args.p0_evidence.strip():
            raise ExportRefused("real data needs --p0-evidence (Source Kill Test ledger entry)")
        manifest = write(result, out, manifest={
            "pause_s": args.pause_s,
            "source_db": Path(args.db).name,
            "journals": [Path(p).name for p in (args.journal or [])],
            "p0_evidence": args.p0_evidence or None,
            "code_revision": code_revision(),
        })
    except ExportRefused as exc:
        print(f"export refused: {exc}", file=sys.stderr)
        return 2
    if manifest["mock"]:
        print("MOCK export — 모의 데이터입니다. 학습·성능 보고에 쓰지 마세요.")
    print(f"rows={manifest['rows']} labels={manifest['labels']} excluded={manifest['excluded']}")
    print(f"written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
