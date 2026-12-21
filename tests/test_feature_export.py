"""Training export end to end on mock runs (temporary files only, never a dataset).

The CSV is read back with the same column rules ``np.loadtxt`` applies
(comma split, unquoted integers in usecols 4..73); numpy itself is not
installed here.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "rpi5"))

import export_features  # noqa: E402
from gate import SafetyPolicy  # noqa: E402
from rpi5.app import simulate  # noqa: E402
from rpi5.app.hub import HubConfig  # noqa: E402
from rpi5.app.journal import EventJournal  # noqa: E402
from rpi5.mocks.demo_room import MOCK_EPOCH  # noqa: E402
from train.export import COLUMNS  # noqa: E402


class Run:
    """Mock room recorded like a collection session, with a journal and clean shutdown."""

    def __init__(self, tmp: Path, *, auto_pause: bool) -> None:
        self.db = tmp / "hub.sqlite3"
        self.clock, self.recorder, self.hub, self.room = simulate.build(str(self.db), ai=False,
                                                                       llm=False)
        if not auto_pause:
            self.hub.config = HubConfig(safety=SafetyPolicy(user_allows_auto_pause=False))
        self.journal = EventJournal(tmp / "journal",
                                    utc_clock=lambda: MOCK_EPOCH + timedelta(seconds=self.clock()))
        self.hub.subscribe(self.journal.write)

    def finish(self) -> None:
        self.hub.close()
        self.journal.close()
        self.recorder.close()


def collection_session(run: Run) -> None:
    room = run.room
    room.scene("A")
    room.run_for(1.0)
    room.press_local("OFF")  # A turns the light back ON, then quiet
    room.run_for(20.0)
    room.lie_down()          # B OFF -> A ON -> B OFF ... (no pause: user permission off)
    room.run_for(7.0)
    room.stand_up()
    room.run_for(20.0)


class FeatureExportTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def export(self, run: Run, *extra: str) -> tuple[int, str]:
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = export_features.main([str(run.db), "--out", str(self.tmp / "out"),
                                         "--journal", str(run.journal.path), *extra])
        return code, err.getvalue()

    def read(self, name: str) -> list[list[str]]:
        with (self.tmp / "out" / name).open(encoding="utf-8", newline="") as handle:
            return list(csv.reader(handle))

    def test_collection_session_gives_0_and_1_with_the_online_feature_bytes(self) -> None:
        run = Run(self.tmp, auto_pause=False)
        collection_session(run)
        run.finish()
        self.assertEqual(self.export(run, "--allow-mock")[0], 0)

        rows = self.read("features_v1.csv")
        self.assertEqual(tuple(rows[0]), COLUMNS)
        body = rows[1:]
        labels = [int(r[-1]) for r in body]
        self.assertIn(0, labels)
        self.assertIn(1, labels)
        # np.loadtxt(usecols=range(4, 74)) view: every field an unquoted integer.
        numeric = [[int(v) for v in r[4:74]] for r in body]
        self.assertTrue(all(len(r) == 70 for r in numeric))
        self.assertTrue(all(0 <= v <= 127 for r in numeric for v in r[1:69]))

        with contextlib.closing(sqlite3.connect(run.db)) as db:
            stored = {(seq,): bytes(blob) for seq, blob in db.execute(
                "SELECT t.seq, f.features FROM feature_vectors AS f "
                "JOIN interaction_traces AS t ON t.interaction_id = f.interaction_id")}
        for row in body:
            self.assertEqual(bytes(int(v) for v in row[5:73]), stored[(int(row[2]),)])

        manifest = json.loads((self.tmp / "out" / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["mock"])
        self.assertEqual(manifest["journal_check"], "checked")
        self.assertEqual(manifest["numpy_usecols"], list(range(4, 74)))
        self.assertEqual(manifest["rows"], len(body))
        excluded = self.read("excluded.csv")[1:]
        self.assertEqual(sum(manifest["excluded"].values()), len(excluded))
        self.assertEqual(len(body) + len(excluded), len(stored))

    def test_pause_makes_the_cut_off_repeat_null_not_0(self) -> None:
        run = Run(self.tmp, auto_pause=True)
        collection_session(run)
        run.finish()
        self.assertEqual(self.export(run, "--allow-mock")[0], 0)
        reasons = {r[-1] for r in self.read("excluded.csv")[1:]}
        self.assertTrue(reasons & {"a_pause", "history_a_pause"})
        labels = [int(r[-1]) for r in self.read("features_v1.csv")[1:]]
        self.assertNotIn(1, labels)  # the pause stopped the loop before a 2nd alternation

    def test_demo_script_is_almost_all_null_because_of_interventions(self) -> None:
        run = Run(self.tmp, auto_pause=True)
        simulate.run_demo(run.room)
        run.finish()
        self.assertEqual(self.export(run, "--allow-mock")[0], 0)
        self.assertEqual(len(self.read("features_v1.csv")), 1)  # header only

    def test_refusals(self) -> None:
        run = Run(self.tmp, auto_pause=False)
        collection_session(run)
        run.finish()
        code, err = self.export(run)
        self.assertEqual(code, 2)
        self.assertIn("mock", err)
        self.assertFalse((self.tmp / "out").exists())

        with contextlib.closing(sqlite3.connect(run.db)) as db, db:
            db.execute("UPDATE raw_receipts SET transport = 'mqtt'")
        code, err = self.export(run)
        self.assertEqual((code, "p0-evidence" in err), (2, True))
        self.assertEqual(self.export(run, "--p0-evidence", "ledger-test")[0], 0)

        with contextlib.redirect_stderr(io.StringIO()):
            inside = export_features.main([str(run.db), "--out", str(ROOT / "docs" / "x"),
                                           "--no-journal-check", "--p0-evidence", "x"])
            no_journal = export_features.main([str(run.db), "--out", str(self.tmp / "o2"),
                                               "--p0-evidence", "x"])
        self.assertEqual((inside, no_journal), (2, 2))
        self.assertFalse((ROOT / "docs" / "x").exists())

    def test_old_database_without_feature_vectors_is_refused(self) -> None:
        run = Run(self.tmp, auto_pause=False)
        run.finish()
        with contextlib.closing(sqlite3.connect(run.db)) as db:
            db.execute("PRAGMA user_version = 1")
        self.assertEqual(self.export(run, "--allow-mock")[0], 2)


if __name__ == "__main__":
    unittest.main()
