"""Mock Hold LLM backends. Their answers are scripted, never a live model.

With a synchronous spawn and a VirtualClock, ``delay_s`` moves virtual time
forward so the 2.5 s deadline can be tested deterministically.
"""

from __future__ import annotations

from collections.abc import Callable

from agent.backend import BackendError, RawAnswer
from agent.contracts import HoldRequest

from .clock import VirtualClock


class ScriptedLlmBackend:
    model_id = "mock-scripted"

    def __init__(
        self,
        clock: VirtualClock,
        answer: str | Callable[[HoldRequest], str] = '{"pattern": "one_change", "action": "wait"}',
        *,
        delay_s: float = 0.8,
        fail: bool = False,
        advance_clock: bool = True,
    ) -> None:
        self._clock = clock
        self.answer = answer
        self.delay_s = delay_s
        self.fail = fail
        self.advance_clock = advance_clock
        self.requests: list[HoldRequest] = []

    def complete(self, request: HoldRequest, timeout_s: float) -> RawAnswer:
        self.requests.append(request)
        if self.advance_clock:
            self._clock.advance(self.delay_s)
        if self.fail:
            raise BackendError("mock_failure")
        text = self.answer(request) if callable(self.answer) else self.answer
        return RawAnswer(text, self.model_id)


class DeferredSpawn:
    """Collect jobs and run them when the test says so (simulates slow LLM)."""

    def __init__(self) -> None:
        self.jobs: list[Callable[[], None]] = []

    def __call__(self, job: Callable[[], None]) -> None:
        self.jobs.append(job)

    def run_all(self) -> None:
        jobs, self.jobs = self.jobs, []
        for job in jobs:
            job()


class RealTimeBackend:
    """Wrap a real backend (e.g. llama-server) for a VirtualClock room.

    The call runs synchronously and virtual time advances by the measured
    wall-clock time, so a real model's latency is judged honestly against
    the Hold deadline and the next Rule No-Go.
    """

    def __init__(self, backend, clock: VirtualClock) -> None:
        import time

        self._backend = backend
        self._clock = clock
        self._wall = time.monotonic
        self.model_id = getattr(backend, "model_id", "real")
        self.wall_latencies: list[float] = []

    def complete(self, request: HoldRequest, timeout_s: float) -> RawAnswer:
        start = self._wall()
        try:
            return self._backend.complete(request, timeout_s)
        finally:
            elapsed = self._wall() - start
            self.wall_latencies.append(elapsed)
            self._clock.advance(elapsed)


def run_now(job: Callable[[], None]) -> None:
    job()


class VirtualTimeSpawn:
    """Run each job ``delay_s`` of virtual time after submission.

    Models a background LLM thread without stalling the simulated room:
    call ``run_due()`` on every simulation step.
    """

    def __init__(self, clock: VirtualClock, delay_s: float) -> None:
        self._clock = clock
        self.delay_s = delay_s
        self._queue: list[tuple[float, Callable[[], None]]] = []

    def __call__(self, job: Callable[[], None]) -> None:
        self._queue.append((self._clock() + self.delay_s, job))

    def run_due(self) -> None:
        due = [item for item in self._queue if item[0] <= self._clock()]
        for item in due:
            self._queue.remove(item)
            item[1]()
