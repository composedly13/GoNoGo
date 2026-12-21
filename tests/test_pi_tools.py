"""Laptop tests for the Pi-side measurement tools (journal, report, Kill Test).

The Kill Test runs against a mock light that emits proposed trace/1 JSON; a
pass here proves the tool's bookkeeping, not Source Attribution on hardware.
"""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import time
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "rpi5"))

import kill_test  # noqa: E402
import report  # noqa: E402
from matter.controllers import CommandOutcome  # noqa: E402
from rpi5.app import simulate  # noqa: E402
from rpi5.app.journal import EventJournal, read_journal  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.demo_room import MOCK_FABRICS, MockLight  # noqa: E402

EXPECTED = {name: (fab, peer) for name, (fab, peer, _) in MOCK_FABRICS.items()}


class JournalAndReportTests(unittest.TestCase):
    def test_mock_demo_journal_summarizes_and_is_labelled_mock(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            clock, recorder, hub, room = simulate.build(str(Path(tmp) / "r.sqlite3"), ai=True, llm=True)
            journal = EventJournal(Path(tmp) / "journal")
            hub.subscribe(journal.write)
            simulate.run_demo(room)
            journal.close()
            recorder.close()
            events = read_journal(journal.path)
            self.assertEqual(len(events), len(hub.events))
            summary = report.summarize(events)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                report.main([str(journal.path)])
        self.assertEqual(summary["modes"], ["mock"])
        self.assertEqual(summary["decisions"]["C"], {"Go": 2, "Hold": 1, "No-Go": 2})
        self.assertEqual(summary["llm_calls"], {"C": 1})
        self.assertTrue(summary["V6_pause_latency_s"].startswith("n=2"))
        self.assertEqual(summary["V6_a_on_while_paused"], 0)
        self.assertEqual(summary["V8_hold_status"], {"accepted": 1})
        self.assertIn("MOCK journal", out.getvalue())

    def test_not_called_hold_is_not_counted_as_an_llm_call_or_timeout(self) -> None:
        events = [
            {"kind": "hold_requested", "scene": "C", "data": {"llm_called": False}},
            {"kind": "hold_resolved", "scene": "C",
             "data": {"status": "timeout", "llm_called": False, "error": "llm_down"}},
        ]
        summary = report.summarize(events)
        self.assertEqual(summary["llm_calls"], {})
        self.assertEqual(summary["V8_hold_status"], {"not_called:llm_down": 1})

    def test_torn_last_line_is_ignored(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            path = Path(tmp) / "e.jsonl"
            path.write_text('{"kind": "trace"}\n{"kind": "deci', encoding="utf-8")
            self.assertEqual(read_journal(path), [{"kind": "trace"}])


class KillTestHarness:
    """Mock light + scripted faults for the Kill Test bookkeeping."""

    def __init__(self, *, misattribute_at=None, drop_at=None, duplicate_at=None) -> None:
        self.clock = VirtualClock(0.0)
        self.light = MockLight(self.clock, on=False)
        self.pending: list[tuple[float, bytes]] = []
        self.n = 0
        self.misattribute_at = misattribute_at
        self.drop_at = drop_at
        self.duplicate_at = duplicate_at
        self.usb: list[bytes] = []

    def send(self, controller: str, command: str) -> CommandOutcome:
        index = self.n
        self.n += 1
        source = controller
        if index == self.misattribute_at:
            source = "beta" if controller == "alpha" else "alpha"
        payload = self.light.apply(source, command)
        # USB mirror (contract 5.1.8): every Trace the device made, between log lines.
        self.usb += [b"I (1234) wifi: rssi -52\r", b"TRACE " + payload + b"\r"]
        if index != self.drop_at:
            self.pending.append((self.clock(), payload))
            if index == self.duplicate_at:
                self.pending.append((self.clock(), payload))
        return CommandOutcome(uuid4(), controller, command, True, self.clock(), self.clock())

    def collect(self, gap: float):
        self.clock.advance(gap)
        out, self.pending = self.pending, []
        return out


class KillTestToolTests(unittest.TestCase):
    def run_tool(self, harness: KillTestHarness, cycles: int = 30) -> dict:
        return kill_test.run_kill_test(send=harness.send, collect=harness.collect,
                                       expected=EXPECTED, cycles=cycles, gap_s=2.0,
                                       clock=harness.clock)

    def test_clean_run_passes_with_90_commands(self) -> None:
        result = self.run_tool(KillTestHarness())
        self.assertTrue(result["passed"])
        self.assertEqual(result["commands"], 90)
        self.assertEqual(result["verdicts"]["ok"], 90)

    def test_one_misattribution_fails(self) -> None:
        result = self.run_tool(KillTestHarness(misattribute_at=41))
        self.assertFalse(result["passed"])
        self.assertEqual(result["verdicts"]["misattributed"], 1)
        self.assertEqual(result["steps"][41]["verdict"], "misattributed")

    def test_one_missing_trace_fails(self) -> None:
        result = self.run_tool(KillTestHarness(drop_at=7))
        self.assertFalse(result["passed"])
        self.assertEqual(result["verdicts"]["missing"], 1)

    def test_qos1_redelivery_is_ignored_not_counted_as_extra(self) -> None:
        result = self.run_tool(KillTestHarness(duplicate_at=3))
        self.assertTrue(result["passed"])
        self.assertEqual(result["duplicates_ignored"], 1)

    def test_local_traces_are_kept_apart(self) -> None:
        harness = KillTestHarness()
        original = harness.collect

        def collect(gap):
            out = original(gap)
            if harness.n == 2:
                out.append((harness.clock(), harness.light.apply("LOCAL", "OFF")))
            return out

        harness.collect = collect
        result = self.run_tool(harness, cycles=1)
        self.assertEqual(result["non_case_traces"], 1)
        self.assertTrue(result["passed"])


class KillTestDeviceCounterTests(unittest.TestCase):
    """Agreed alternative to the USB mirror (issue #15): the light's own counters."""

    START = {"device_id": "esp32s3-457b3c", "boot_id": "3b870d17", "last_seq": 95,
             "trace_dropped": 0, "button_presses": 0}

    def views(self, n_case: int, n_local: int, boot: str = "3b870d17") -> list[dict]:
        out = [{"device": "esp32s3-457b3c", "boot": boot, "seq": 96 + i, "source_class": "CASE"}
               for i in range(n_case)]
        out += [{"device": "esp32s3-457b3c", "boot": boot, "seq": 96 + n_case + i,
                 "source_class": "LOCAL"} for i in range(n_local)]
        return out

    def test_counters_matching_the_arrivals_pass(self) -> None:
        end = {**self.START, "last_seq": 195, "button_presses": 10}
        out = kill_test.compare_counters(self.START, end, self.views(90, 10), 10)
        self.assertTrue(out["passed"])
        self.assertEqual((out["seq_delta"], out["traces_received"], out["button_delta"]), (100, 100, 10))

    def test_a_trace_the_device_made_but_mqtt_lost_fails(self) -> None:
        end = {**self.START, "last_seq": 186, "button_presses": 0}
        out = kill_test.compare_counters(self.START, end, self.views(90, 0)[:-1])
        self.assertFalse(out["passed"])
        self.assertEqual((out["seq_delta"], out["traces_received"]), (91, 89))

    def test_press_without_trace_drop_or_reboot_fails(self) -> None:
        for end in ({**self.START, "last_seq": 105, "button_presses": 11},
                    {**self.START, "last_seq": 105, "button_presses": 10, "trace_dropped": 1},
                    {**self.START, "boot_id": "c0ffee00", "last_seq": 10, "button_presses": 10}):
            with self.subTest(end=end):
                self.assertFalse(kill_test.compare_counters(self.START, end, self.views(0, 10), 10)["passed"])

    def test_an_extra_press_is_fine_when_its_trace_arrived(self) -> None:
        end = {**self.START, "last_seq": 106, "button_presses": 11}
        out = kill_test.compare_counters(self.START, end, self.views(0, 11), 10)
        self.assertTrue(out["passed"])                       # 11 presses, 11 LOCAL Traces
        short = kill_test.compare_counters(self.START, {**end, "last_seq": 104, "button_presses": 9},
                                           self.views(0, 9), 10)
        self.assertFalse(short["passed"])                    # fewer than asked for

    def test_missing_status_is_not_a_pass(self) -> None:
        self.assertFalse(kill_test.compare_counters(None, self.START, [])["passed"])


class KillTestMirrorTests(unittest.TestCase):
    """Contract 6.4: ESP USB mirror vs MQTT, keyed by (device_id, boot_id, seq)."""

    def run_tool(self, harness: KillTestHarness, mirror=None) -> dict:
        return kill_test.run_kill_test(
            send=harness.send, collect=harness.collect, expected=EXPECTED, cycles=10,
            gap_s=2.0, clock=harness.clock, mirror=mirror or (lambda: harness.usb))

    def test_clean_run_matches_the_mirror(self) -> None:
        result = self.run_tool(KillTestHarness(duplicate_at=4))
        self.assertTrue(result["passed"])
        self.assertEqual(result["contract_6_4"], "mqtt+usb")
        self.assertEqual((result["mirror"]["mirror_traces"], result["mirror"]["mqtt_traces"]),
                         (30, 30))

    def test_trace_printed_but_never_delivered_is_named(self) -> None:
        harness = KillTestHarness(drop_at=7)
        result = self.run_tool(harness)
        self.assertFalse(result["passed"])
        self.assertEqual(result["mirror"]["missing_in_mqtt"], [["esp32s3-a1b2c3", "5e1f0a3c", 8]])

    def test_mirror_line_lost_and_device_seq_hole_fail(self) -> None:
        harness = KillTestHarness()
        result = self.run_tool(harness, mirror=lambda: [
            line for line in harness.usb if b'"seq":5,' not in line])
        self.assertFalse(result["passed"])
        self.assertEqual(result["mirror"]["missing_in_mirror"], [["esp32s3-a1b2c3", "5e1f0a3c", 5]])
        self.assertEqual(result["mirror"]["device_seq_gaps"], 1)

    def test_source_differs_between_paths(self) -> None:
        harness = KillTestHarness()
        result = self.run_tool(harness, mirror=lambda: [
            line.replace(b'"command_kind":"ON"', b'"command_kind":"OFF"', 1)
            if b'"seq":3,' in line else line for line in harness.usb])
        self.assertEqual(result["mirror"]["source_mismatch"], [["esp32s3-a1b2c3", "5e1f0a3c", 3]])
        self.assertFalse(result["passed"])

    def test_without_mirror_the_report_says_mqtt_only(self) -> None:
        harness = KillTestHarness()
        result = kill_test.run_kill_test(send=harness.send, collect=harness.collect,
                                         expected=EXPECTED, cycles=1, gap_s=2.0,
                                         clock=harness.clock)
        self.assertEqual((result["contract_6_4"], result["passed"]), ("mqtt_only", True))

    def test_console_bytes_split_anywhere_become_lines(self) -> None:
        splitter = kill_test.LineSplitter(limit=16)
        lines = []
        for chunk in (b"TRA", b"CE {\"a\"", b": 1}\r\nlog\n", b"x" * 20, b"\nTRACE {}"):
            lines += splitter.feed(chunk)
        self.assertEqual(kill_test.mirror_payloads(lines), [b'{"a": 1}'])
        self.assertEqual(splitter.overflows, 1)

    @unittest.skipUnless(hasattr(__import__("os"), "openpty"), "needs a POSIX pty")
    def test_reader_on_a_serial_port(self) -> None:
        import os

        from model.clients.serial_posix import PosixSerialTransport

        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        reader = kill_test.MirrorReader(PosixSerialTransport(os.ttyname(slave), lower_modem_lines=True))
        os.close(slave)
        reader.start()
        os.write(master, b"boot log\r\nTRACE {\"seq\": 1}\r\n")
        deadline = time.monotonic() + 2
        lines: list[bytes] = []
        while len(lines) < 2 and time.monotonic() < deadline:
            lines += reader.drain()
            time.sleep(0.02)
        lines += reader.stop()
        self.assertEqual(kill_test.mirror_payloads(lines), [b'{"seq": 1}'])


if __name__ == "__main__":
    unittest.main()
