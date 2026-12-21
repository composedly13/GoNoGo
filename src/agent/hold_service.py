"""Asynchronous Hold path: never blocks Matter handling or the Rule Gate.

``submit`` starts one backend call and returns immediately. ``poll`` turns
the outcome into a ``HoldResolution`` through ``resolve_hold``: an answer
after the 2.5 s deadline, after a Rule No-Go, or after a scene reset is
recorded but never applied. Call counts are kept per scene and in total.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from .backend import BackendError, HoldBackend
from .contracts import (
    HoldRequest,
    HoldResolution,
    HoldResolutionStatus,
    HoldResponse,
    resolve_hold,
)
from .prompt import parse_answer
from .supervisor import LlmSupervisor

Spawn = Callable[[Callable[[], None]], None]
_NOT_APPLIED = frozenset({
    HoldResolutionStatus.TIMEOUT,
    HoldResolutionStatus.STALE,
    HoldResolutionStatus.SUPERSEDED_BY_NO_GO,
})


def _thread_spawn(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="hold-llm", daemon=True).start()


@dataclass
class HoldRecord:
    request: HoldRequest
    response: HoldResponse | None = None
    model_id: str | None = None
    raw_text: str | None = None
    error: str | None = None
    resolution: HoldResolution | None = None
    late_response: HoldResponse | None = None
    called: bool = False  # True only when the model was actually asked
    done: threading.Event = field(default_factory=threading.Event)


class HoldService:
    def __init__(
        self,
        backend: HoldBackend | None,
        *,
        clock: Callable[[], float],
        spawn: Spawn = _thread_spawn,
        supervisor: LlmSupervisor | None = None,
    ) -> None:
        self._backend = backend
        self._clock = clock
        self._spawn = spawn
        self.supervisor = supervisor
        self._in_flight: HoldRecord | None = None
        self._lock = threading.Lock()
        self._records: dict[UUID, HoldRecord] = {}
        self.calls_total = 0
        self.calls_scene = 0

    @property
    def enabled(self) -> bool:
        return self._backend is not None

    def new_scene(self) -> None:
        self.calls_scene = 0

    MAX_RECORDS = 200

    def submit(self, request: HoldRequest) -> HoldRecord:
        record = HoldRecord(request)
        with self._lock:
            self._records[request.request_id] = record
            while len(self._records) > self.MAX_RECORDS:
                oldest = next(iter(self._records))
                if self._records[oldest].resolution is None:
                    break  # never drop an unresolved request
                del self._records[oldest]
        if self._backend is None:
            record.error = "llm_disabled"
            record.done.set()
            return record
        if self.supervisor is not None:
            allowed, why = self.supervisor.allow_call()
            if not allowed:
                record.error = why  # no call: immediate Rule default (wait)
                record.done.set()
                return record
        with self._lock:
            busy = self._in_flight is not None and not self._in_flight.done.is_set()
            if not busy:
                self._in_flight = record
        if busy:
            record.error = "llm_busy"  # one Hold at a time on a 4-core Pi
            record.done.set()
            return record
        self.calls_total += 1
        self.calls_scene += 1
        record.called = True
        backend = self._backend

        def job() -> None:
            timeout = max(0.0, request.deadline_mono_s - self._clock())
            try:
                answer = backend.complete(request, timeout)
            except BackendError as exc:
                record.error = str(exc) or "backend_error"
                if self.supervisor is not None:
                    self.supervisor.record(False, record.error)
                record.done.set()
                return
            except Exception as exc:  # noqa: BLE001 - never leave a Hold hanging
                record.error = f"internal:{exc.__class__.__name__}"
                if self.supervisor is not None:
                    self.supervisor.record(False, record.error)
                record.done.set()
                return
            received = self._clock()
            record.raw_text = answer.text
            record.model_id = answer.model_id
            parsed = parse_answer(answer.text)
            if self.supervisor is not None:
                self.supervisor.record(parsed is not None, None if parsed else "malformed_answer")
            action, reason = parsed if parsed else ("<malformed>", "")
            record.response = HoldResponse(
                request.request_id, request.episode_id, action, reason, received
            )
            record.done.set()

        self._spawn(job)
        return record

    def poll(
        self, request_id: UUID, *, current_episode_id: UUID, rule_no_go: bool
    ) -> HoldResolution:
        record = self._records[request_id]
        final = record.resolution
        if final is not None and final.status is not HoldResolutionStatus.PENDING:
            if final.status in _NOT_APPLIED and record.response is not None:
                record.late_response = record.response  # kept for the log only
            return final
        now = self._clock()
        response = record.response if record.done.is_set() else None
        if record.done.is_set() and response is None:
            # Backend failed or LLM disabled: the Rule default is ``wait``.
            resolution = resolve_hold(
                record.request, None, current_episode_id=current_episode_id,
                now_mono_s=max(now, record.request.deadline_mono_s), rule_no_go=rule_no_go,
            )
        else:
            resolution = resolve_hold(
                record.request, response, current_episode_id=current_episode_id,
                now_mono_s=now, rule_no_go=rule_no_go,
            )
        record.resolution = resolution
        return resolution

    def record(self, request_id: UUID) -> HoldRecord:
        return self._records[request_id]
