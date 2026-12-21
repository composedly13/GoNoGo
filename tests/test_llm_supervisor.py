"""LLM runtime supervision and fallback chain (fake backends, no model)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from agent import (  # noqa: E402
    BackendError,
    HoldRequest,
    HoldResolutionStatus,
    HoldService,
    InteractionEvidence,
    LlmState,
    LlmSupervisor,
    RawAnswer,
)
from gate import DEMO_HOLD_ACTIONS, HoldAction  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.llm import DeferredSpawn, run_now  # noqa: E402

GOOD = '{"pattern": "one_change", "action": "wait"}'


class FakeBackend:
    model_id = "fake"

    def __init__(self, answers=None, raise_with=None):
        self.answers = list(answers or [GOOD])
        self.raise_with = raise_with
        self.calls = 0

    def complete(self, request, timeout_s):
        self.calls += 1
        if self.raise_with is not None:
            raise self.raise_with
        return RawAnswer(self.answers[min(self.calls - 1, len(self.answers) - 1)], self.model_id)


def request(clock: VirtualClock) -> HoldRequest:
    evidence = (InteractionEvidence(uuid4(), "CASE", "case:a", "ON", False, True, 1.5),
                InteractionEvidence(uuid4(), "CASE", "case:b", "OFF", True, False, 38.5))
    now = clock()
    return HoldRequest(uuid4(), uuid4(), uuid4(), evidence, DEMO_HOLD_ACTIONS, now, now + 2.5,
                       demo_scope=True)


class SupervisorTests(unittest.TestCase):
    def test_disabled_without_backend(self) -> None:
        sup = LlmSupervisor(None, None)
        self.assertEqual(sup.state, LlmState.DISABLED)
        self.assertEqual(sup.allow_call(), (False, "llm_disabled"))

    def test_health_states_and_warmup(self) -> None:
        clock = VirtualClock()
        health = {"value": "down"}
        backend = FakeBackend()
        changes = []
        sup = LlmSupervisor(backend, lambda: health["value"], clock=clock,
                            on_change=lambda s, info: changes.append(s))
        self.assertEqual(sup.check_once(), LlmState.DOWN)
        health["value"] = "loading"
        self.assertEqual(sup.check_once(), LlmState.LOADING)
        health["value"] = "ok"
        self.assertEqual(sup.check_once(), LlmState.READY)
        self.assertEqual(backend.calls, 1)  # warm-up exactly once
        sup.check_once()
        self.assertEqual(backend.calls, 1)
        self.assertEqual(changes, ["down", "loading", "ready"])
        health["value"] = "down"  # server restarted: warm again when back
        sup.check_once()
        health["value"] = "ok"
        sup.check_once()
        self.assertEqual(backend.calls, 2)

    def test_failed_warmup_keeps_it_down(self) -> None:
        sup = LlmSupervisor(FakeBackend(raise_with=BackendError("URLError")), lambda: "ok")
        self.assertEqual(sup.check_once(), LlmState.DOWN)
        self.assertIn("warmup", sup.last_error)

    def test_circuit_opens_after_three_failures_and_half_opens(self) -> None:
        clock = VirtualClock()
        sup = LlmSupervisor(FakeBackend(), lambda: "ok", clock=clock, cooldown_s=30)
        sup.check_once()
        for _ in range(3):
            sup.record(False, "timeout")
        self.assertEqual(sup.allow_call(), (False, "llm_circuit_open"))
        clock.advance(31)
        self.assertEqual(sup.allow_call(), (True, None))  # one trial call
        sup.record(True)
        self.assertEqual(sup.state, LlmState.READY)

    def test_restarted_server_starts_with_a_clean_failure_count(self) -> None:
        clock = VirtualClock()
        health = {"value": "ok"}
        sup = LlmSupervisor(FakeBackend(), lambda: health["value"], clock=clock)
        sup.check_once()
        for _ in range(3):
            sup.record(False, "TimeoutError")
        health["value"] = "down"
        sup.check_once()
        health["value"] = "ok"  # restarted and warmed up again
        self.assertEqual(sup.check_once(), LlmState.READY)
        sup.record(False, "TimeoutError")  # one failure must not re-trip at once
        self.assertEqual(sup.allow_call(), (True, None))

    def test_not_called_holds_are_marked(self) -> None:
        clock = VirtualClock(10)
        backend = FakeBackend()
        sup = LlmSupervisor(backend, lambda: "down", clock=clock)
        sup.check_once()
        service = HoldService(backend, clock=clock, spawn=run_now, supervisor=sup)
        self.assertFalse(service.submit(request(clock)).called)
        ready = HoldService(backend, clock=clock, spawn=run_now)
        self.assertTrue(ready.submit(request(clock)).called)


class HoldFallbackTests(unittest.TestCase):
    def test_down_model_is_not_called_and_hold_resolves_to_wait(self) -> None:
        clock = VirtualClock(10)
        backend = FakeBackend()
        sup = LlmSupervisor(backend, lambda: "down", clock=clock)
        sup.check_once()
        service = HoldService(backend, clock=clock, spawn=run_now, supervisor=sup)
        req = request(clock)
        record = service.submit(req)
        self.assertEqual((record.error, backend.calls, service.calls_total), ("llm_down", 0, 0))
        result = service.poll(req.request_id, current_episode_id=req.episode_id, rule_no_go=False)
        self.assertEqual(result.action, HoldAction.WAIT)

    def test_second_hold_while_one_is_in_flight_is_not_queued(self) -> None:
        clock = VirtualClock(10)
        spawn = DeferredSpawn()
        backend = FakeBackend()
        service = HoldService(backend, clock=clock, spawn=spawn)
        first, second = request(clock), request(clock)
        service.submit(first)
        record = service.submit(second)
        self.assertEqual(record.error, "llm_busy")
        spawn.run_all()
        self.assertEqual(backend.calls, 1)
        third = service.submit(request(clock))  # free again
        self.assertIsNone(third.error)

    def test_backend_failures_trip_the_circuit_then_skip_calls(self) -> None:
        clock = VirtualClock(10)
        backend = FakeBackend(raise_with=BackendError("timeout"))
        sup = LlmSupervisor(backend, lambda: "ok", clock=clock)
        sup._warm = True  # pretend warm-up already happened
        sup._state = LlmState.READY
        service = HoldService(backend, clock=clock, spawn=run_now, supervisor=sup)
        for _ in range(3):
            service.submit(request(clock))
        calls = backend.calls
        record = service.submit(request(clock))
        self.assertEqual(record.error, "llm_circuit_open")
        self.assertEqual(backend.calls, calls)

    def test_unexpected_backend_exception_never_hangs_a_hold(self) -> None:
        clock = VirtualClock(10)
        service = HoldService(FakeBackend(raise_with=KeyError("x")), clock=clock, spawn=run_now)
        req = request(clock)
        record = service.submit(req)
        self.assertTrue(record.done.is_set())
        self.assertEqual(record.error, "internal:KeyError")
        result = service.poll(req.request_id, current_episode_id=req.episode_id, rule_no_go=False)
        self.assertEqual((result.status, result.action), (HoldResolutionStatus.TIMEOUT, HoldAction.WAIT))

    def test_malformed_answers_count_as_failures(self) -> None:
        clock = VirtualClock(10)
        backend = FakeBackend(answers=["not json"])
        sup = LlmSupervisor(backend, lambda: "ok", clock=clock)
        sup._warm = True
        sup._state = LlmState.READY
        service = HoldService(backend, clock=clock, spawn=run_now, supervisor=sup)
        for _ in range(3):
            service.submit(request(clock))
        self.assertEqual(sup.state, LlmState.CIRCUIT_OPEN)


if __name__ == "__main__":
    unittest.main()
