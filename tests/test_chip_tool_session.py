"""chip-tool interactive session tests against a mock process (no Matter)."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from matter.automations import CommandIntent  # noqa: E402
from matter.controllers import ChipToolSession, ControllerIdentity  # noqa: E402
from rpi5.mocks.chip_tool import MockChipToolFactory, SharedMockLight  # noqa: E402

ALPHA = ControllerIdentity("alpha", 0xA001, 0x1001, 1, "/var/lib/gonogo/controller-a")
BETA = ControllerIdentity("beta", 0xB001, 0x2001, 1, "/var/lib/gonogo/controller-b")


def intent(alias: str, command: str) -> CommandIntent:
    return CommandIntent(uuid4(), "A" if alias == "alpha" else "B", alias, command, 0.0, 1.5)


def wait_until(predicate, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.005)
    return predicate()


class ChipToolSessionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.light = SharedMockLight(on=False)
        self.factory = MockChipToolFactory(self.light)
        self.a = ChipToolSession(ALPHA, popen=self.factory, command_timeout_s=0.5)
        self.b = ChipToolSession(BETA, popen=self.factory, command_timeout_s=0.5)
        for s in (self.a, self.b):
            s.start()
            s.subscribe_onoff(0, 10)
        self.addCleanup(self.a.stop)
        self.addCleanup(self.b.stop)

    def test_argv_and_command_lines_carry_this_controllers_identity(self) -> None:
        argv = self.a.argv()
        self.assertEqual(argv[:3], ["chip-tool", "interactive", "start"])
        self.assertIn("alpha", argv)
        self.assertIn(str(0xA001), argv)
        self.a.send(intent("alpha", "ON"), 1.5)
        line = self.factory.processes["alpha"].written[-1]
        self.assertTrue(line.startswith(f"onoff on {0x1001} 1 "))
        self.assertIn("--commissioner-name alpha", line)

    def test_each_session_sees_the_light_through_its_own_subscription(self) -> None:
        self.assertTrue(wait_until(lambda: self.a.light_on is False and self.b.light_on is False))
        outcome = self.a.send(intent("alpha", "ON"), 1.5)
        self.assertTrue(outcome.accepted)
        self.assertTrue(wait_until(lambda: self.a.light_on is True and self.b.light_on is True))
        self.b.send(intent("beta", "OFF"), 3.0)
        self.assertTrue(wait_until(lambda: self.a.light_on is False and self.b.light_on is False))
        self.assertEqual(self.light.commands, [("alpha", "ON"), ("beta", "OFF")])

    def test_failure_line_and_timeout_are_reported(self) -> None:
        self.factory.fail_aliases.add("gamma")
        gamma = ChipToolSession(ControllerIdentity("gamma", 0xC001, 0x3001), popen=self.factory,
                                command_timeout_s=0.3)
        gamma.start()
        self.addCleanup(gamma.stop)
        outcome = gamma.send(intent("gamma", "ON"), 0.0)
        self.assertFalse(outcome.accepted)
        self.assertIn("CHIP Error", outcome.error)
        silent = ChipToolSession(ALPHA, popen=lambda argv, **kw: _Silent(), command_timeout_s=0.2)
        silent.start()
        self.assertEqual(silent.send(intent("alpha", "ON"), 0.0).error, "timeout")
        silent.stop()

    def test_dead_session_reports_unknown_light(self) -> None:
        self.assertTrue(wait_until(lambda: self.a.light_on is False))
        self.factory.processes["alpha"].kill()
        self.assertTrue(wait_until(lambda: not self.a.alive))
        self.assertIsNone(self.a.light_on)

    def test_reader_fault_marks_the_session_dead_so_the_hub_restarts_it(self) -> None:
        class Proc:
            terminated = False

            class stdout:  # noqa: N801 - mimics a pipe whose decode fails
                def __iter__(self):
                    raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte")

            stdout = stdout()
            stdin = None

            def poll(self):
                return None if not self.terminated else -15

            def terminate(self):
                self.terminated = True

        proc = Proc()
        broken = ChipToolSession(ControllerIdentity("delta", 0xD001, 0x4001),
                                 popen=lambda argv, **kw: proc)
        broken.start()
        self.assertTrue(wait_until(lambda: not broken.alive))
        self.assertTrue(proc.terminated)

    def test_wrong_routing_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.a.send(intent("beta", "OFF"), 0.0)


class _Silent:
    """A process that never answers."""

    def __init__(self) -> None:
        import queue

        self._q: queue.Queue = queue.Queue()

        class _Out:
            def __iter__(inner):
                while True:
                    item = self._q.get()
                    if item is None:
                        return
                    yield item

        class _In:
            def write(inner, data):
                return len(data)

            def flush(inner):
                pass

        self.stdout = _Out()
        self.stdin = _In()

    def poll(self):
        return None

    def terminate(self):
        self._q.put(None)


if __name__ == "__main__":
    unittest.main()
