"""nRF link status for the screen, link maintenance, and a Pi<->nRF integration run.

The integration test puts a mock board behind a real POSIX pty, so the hub
uses the same serial path as on the Pi. It is not hardware evidence.
"""

from __future__ import annotations

import os
import select
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from model.clients import NrfInferenceClient  # noqa: E402
from rpi5.app import simulate  # noqa: E402
from rpi5.app.nrf_link import link_view, maintain_link  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.nrf_device import MockNrfBehavior, MockNrfTransport  # noqa: E402


def mock_client(**behavior) -> NrfInferenceClient:
    clock = VirtualClock()
    return NrfInferenceClient(MockNrfTransport(clock, MockNrfBehavior(**behavior)), clock=clock)


class LinkStatusTests(unittest.TestCase):
    def test_compatible_board_reports_firmware_model_and_round_trip(self) -> None:
        client = mock_client(fw_build=0x402)
        self.assertTrue(client.handshake())
        client.infer(bytes(68))
        view = link_view(client, kind="device", configured=True)
        self.assertEqual((view["ready"], view["compatible"], view["fw_build"]), (True, True, "0x402"))
        self.assertEqual((view["feature_spec"], view["n_features"]), (1, 68))
        self.assertEqual(view["engines"], ["neuton"])
        self.assertEqual(view["model_id"], "0x0000F00D")
        self.assertIsNotNone(view["last_rtt_ms"])

    def test_feature_spec_mismatch_is_shown_as_incompatible(self) -> None:
        client = mock_client(feature_spec=2)
        self.assertFalse(client.handshake())
        view = link_view(client, kind="device", configured=True)
        self.assertEqual((view["ready"], view["compatible"], view["last_failure"]),
                         (False, False, "feature_spec_mismatch"))
        self.assertEqual(view["expected"], {"feature_spec": 1, "n_features": 68})

    def test_no_device_and_not_configured(self) -> None:
        self.assertEqual(link_view(None, kind="device", configured=True)["last_failure"], "no_device")
        self.assertIsNone(link_view(None, kind="device", configured=False))

    def test_maintenance_reports_a_missing_port_then_connects(self) -> None:
        notes, attached = [], []
        clock = VirtualClock()
        state = {"plugged": False}

        def open_transport():
            if not state["plugged"]:
                raise OSError("no such device")
            return MockNrfTransport(clock, MockNrfBehavior())

        kwargs = dict(clock=clock, timeout_s=0.15, note=lambda **kw: notes.append(kw),
                      attach=attached.append)
        client = maintain_link(None, open_transport, **kwargs)
        self.assertIsNone(client)
        self.assertEqual(notes[-1]["state"], "unavailable")
        state["plugged"] = True
        client = maintain_link(client, open_transport, **kwargs)
        self.assertTrue(client.ready)
        self.assertEqual((notes[-1]["state"], attached), ("ready", [client]))
        self.assertIs(maintain_link(client, open_transport, **kwargs), client)  # ping only


@unittest.skipUnless(os.name == "posix" and hasattr(os, "openpty"), "needs a POSIX pty")
class PiNrfIntegrationTests(unittest.TestCase):
    """Mock room -> Feature Builder -> PosixSerialTransport -> pty -> mock board."""

    def test_demo_runs_against_a_board_on_a_serial_port(self) -> None:
        master, slave = os.openpty()
        stop = threading.Event()
        board = MockNrfTransport(VirtualClock(), MockNrfBehavior(latency_s=0.0, fw_build=0x402))

        def serve_board() -> None:
            while not stop.is_set():
                ready, _, _ = select.select([master], [], [], 0.05)
                if not ready:
                    continue
                board.write(os.read(master, 4096))
                while True:
                    reply = board.read(0.0)
                    if not reply:
                        break
                    os.write(master, reply)

        thread = threading.Thread(target=serve_board, daemon=True)
        thread.start()
        self.addCleanup(lambda: (stop.set(), thread.join(1), os.close(master), os.close(slave)))
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            clock, recorder, hub, room = simulate.build(
                str(Path(tmp) / "i.sqlite3"), ai=True, llm=False, nrf_device=os.ttyname(slave))
            try:
                simulate.run_demo(room)
                view = hub.snapshot()["devices"]["nrf"]
            finally:
                recorder.close()
        sources = {e.data["ai"]["ai_source"] for e in hub.events if e.kind == "decision"}
        self.assertEqual(sources, {"nrf"})
        self.assertEqual((view["kind"], view["ready"], view["compatible"], view["fw_build"]),
                         ("device", True, True, "0x402"))
        self.assertGreater(board.infer_count, 0)


if __name__ == "__main__":
    unittest.main()
