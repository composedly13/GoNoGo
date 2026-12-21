"""Small LLM runtime supervision: health, warm-up, circuit breaker.

Fallback chain for a Hold (the hub never blocks on the model):
1. model healthy, answer valid and in time  -> allowed action
2. answer late / invalid / backend error    -> Rule default ``wait`` (resolve_hold)
3. model loading / down / circuit open      -> no call at all, immediate ``wait``
4. a later Rule No-Go always supersedes a pending Hold
Switching to the backup model is a configuration change, never automatic,
so a demo run stays deterministic.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from enum import StrEnum
from uuid import uuid4

from gate.decisions import HoldAction

from .backend import BackendError, HoldBackend
from .contracts import HoldRequest, InteractionEvidence
from .prompt import parse_answer


class LlmState(StrEnum):
    DISABLED = "disabled"
    UNKNOWN = "unknown"
    LOADING = "loading"
    READY = "ready"
    DOWN = "down"
    CIRCUIT_OPEN = "circuit_open"


HealthProbe = Callable[[], str]  # returns "ok" | "loading" | "down"


def http_health_probe(endpoint: str, timeout_s: float = 1.0) -> HealthProbe:
    url = endpoint.rstrip("/") + "/health"

    def probe() -> str:
        try:
            with urllib.request.urlopen(url, timeout=timeout_s) as response:
                body = json.loads(response.read(4096) or b"{}")
                return "ok" if body.get("status", "ok") == "ok" else "loading"
        except urllib.error.HTTPError as exc:
            return "loading" if exc.code == 503 else "down"
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return "down"

    return probe


def warmup_request(now_s: float) -> HoldRequest:
    """Hold-shaped request with neutral synthetic evidence (fills the prompt cache)."""

    evidence = (
        InteractionEvidence(uuid4(), "CASE", "case:warmup:1", "ON", False, True, 1.0),
        InteractionEvidence(uuid4(), "CASE", "case:warmup:2", "OFF", True, False, 40.0),
    )
    return HoldRequest(uuid4(), uuid4(), uuid4(), evidence,
                       frozenset({HoldAction.WAIT, HoldAction.NOTIFY, HoldAction.IGNORE}),
                       now_s, now_s + 30.0, demo_scope=True)


class LlmSupervisor:
    def __init__(
        self,
        backend: HoldBackend | None,
        probe: HealthProbe | None,
        *,
        clock: Callable[[], float] = time.monotonic,
        failure_threshold: int = 3,
        cooldown_s: float = 30.0,
        on_change: Callable[[str, dict], None] | None = None,
    ) -> None:
        self._backend = backend
        self._probe = probe
        self._clock = clock
        self._threshold = failure_threshold
        self._cooldown_s = cooldown_s
        self._on_change = on_change or (lambda state, info: None)
        self._lock = threading.Lock()
        self._state = LlmState.DISABLED if backend is None else LlmState.UNKNOWN
        self._failures = 0
        self._open_until: float | None = None
        self._warm = False
        self.warmup_s: float | None = None
        self.last_error: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # -- state ------------------------------------------------------------
    @property
    def state(self) -> LlmState:
        with self._lock:
            if self._state is LlmState.CIRCUIT_OPEN and self._open_until is not None \
                    and self._clock() >= self._open_until:
                return LlmState.READY  # half-open: allow one trial call
            return self._state

    def _set(self, state: LlmState, **info) -> None:
        with self._lock:
            changed = state is not self._state
            self._state = state
        if changed:
            self._on_change(state.value, info)

    def allow_call(self) -> tuple[bool, str | None]:
        state = self.state
        if state is LlmState.READY:
            return True, None
        return False, f"llm_{state.value}"

    def record(self, ok: bool, error: str | None = None) -> None:
        with self._lock:
            if ok:
                self._failures = 0
                self._open_until = None
                trip = False
                reopened = self._state is LlmState.CIRCUIT_OPEN
            else:
                self._failures += 1
                self.last_error = error
                trip = self._failures >= self._threshold
                reopened = False
        if ok and reopened:
            self._set(LlmState.READY)
        if trip:
            with self._lock:
                self._open_until = self._clock() + self._cooldown_s
            self._set(LlmState.CIRCUIT_OPEN, failures=self._failures, error=error)

    def status(self) -> dict:
        return {"state": self.state.value, "warm": self._warm, "warmup_s": self.warmup_s,
                "failures": self._failures, "last_error": self.last_error,
                "prefix_cache": bool(getattr(self._backend, "prefix_ready", False))}

    # -- health + warm-up -----------------------------------------------------
    def check_once(self) -> LlmState:
        if self._backend is None or self._probe is None:
            return self.state
        result = self._probe()
        if result == "down":
            self._warm = False
            if self.state is not LlmState.CIRCUIT_OPEN:
                self._set(LlmState.DOWN)
        elif result == "loading":
            self._warm = False
            self._set(LlmState.LOADING)
        else:
            if not self._warm:
                self._warmup()
            else:
                if self.state in (LlmState.UNKNOWN, LlmState.DOWN, LlmState.LOADING):
                    self._set(LlmState.READY)
                # A failed restore (saved state lost) dropped the fast path; rebuild it once.
                # Only then: a server without --slot-save-path is not retried every check.
                error = getattr(self._backend, "prefix_error", None) or ""
                if error.startswith("restore:") and hasattr(self._backend, "prepare"):
                    self._backend.prepare()
        return self.state

    def _warmup(self) -> None:
        # Once per (re)start: build the saved fixed-prompt state, then one Hold-shaped call
        # (it also loads every weight page). The model then stays resident (mlock).
        prepare = getattr(self._backend, "prepare", None)
        if prepare is not None:
            prepare()
        start = self._clock()
        try:
            answer = self._backend.complete(warmup_request(start), 30.0)
        except BackendError as exc:
            self.last_error = f"warmup:{exc}"
            self._set(LlmState.DOWN, error=self.last_error)
            return
        self.warmup_s = round(self._clock() - start, 3)
        if parse_answer(answer.text) is None:
            self.last_error = "warmup:malformed_answer"
        with self._lock:
            # A freshly (re)started server starts with a clean failure count.
            self._failures = 0
            self._open_until = None
        self._warm = True
        self._set(LlmState.READY, warmup_s=self.warmup_s)

    def start(self, interval_s: float = 5.0) -> None:
        if self._backend is None:
            return

        def loop() -> None:
            while not self._stop.is_set():
                try:
                    self.check_once()
                except Exception as exc:  # noqa: BLE001 - supervision must not die
                    self.last_error = f"supervisor:{exc.__class__.__name__}"
                self._stop.wait(interval_s)

        self._thread = threading.Thread(target=loop, name="llm-supervisor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
