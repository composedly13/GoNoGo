"""Thread boundary between the hub loop and the dashboard server.

The hub is single-threaded. HTTP handler threads never call it directly:
they enqueue ``OperatorCommand``s, which the hub loop executes between
ticks. Hub events fan out to dashboard clients through ``EventBus``.
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from .hub import Hub, HubEvent


def event_to_dict(event: HubEvent) -> dict[str, Any]:
    return asdict(event)


class EventBus:
    """Fan-out with a replay buffer; a slow client is dropped, never blocks."""

    def __init__(self, replay: int = 300, client_queue: int = 1000) -> None:
        self._lock = threading.Lock()
        self._history: deque[dict[str, Any]] = deque(maxlen=replay)
        self._clients: list[queue.Queue] = []
        self._client_queue = client_queue

    def publish(self, message: dict[str, Any]) -> None:
        with self._lock:
            if message.get("type") == "event":
                self._history.append(message)
            dead = []
            for client in self._clients:
                try:
                    client.put_nowait(message)
                except queue.Full:
                    dead.append(client)
            for client in dead:
                self._clients.remove(client)

    def subscribe(self) -> tuple[queue.Queue, list[dict[str, Any]]]:
        client: queue.Queue = queue.Queue(maxsize=self._client_queue)
        with self._lock:
            self._clients.append(client)
            return client, list(self._history)

    def is_subscribed(self, client: queue.Queue) -> bool:
        with self._lock:
            return client in self._clients

    def unsubscribe(self, client: queue.Queue) -> None:
        with self._lock:
            if client in self._clients:
                self._clients.remove(client)


@dataclass
class OperatorCommand:
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    actor: str = "operator"
    result: dict[str, Any] | None = None
    done: threading.Event = field(default_factory=threading.Event)
    cancelled: bool = False
    started: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def claim(self) -> bool:
        """Loop side: start the command unless the caller already gave up."""

        with self._lock:
            if self.cancelled:
                return False
            self.started = True
            return True

    def cancel(self) -> bool:
        """Caller side: cancel only if the loop has not started it."""

        with self._lock:
            if self.started:
                return False
            self.cancelled = True
            return True


class HubLoop:
    """Run hub ticks (and an optional mock room) and execute operator commands."""

    def __init__(
        self,
        hub: Hub,
        bus: EventBus,
        *,
        handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]],
        step: Callable[[float], None],
        tick_s: float = 0.1,
        state_every_s: float = 0.5,
    ) -> None:
        self.hub = hub
        self.bus = bus
        self._handlers = handlers
        self._step = step
        self._tick_s = tick_s
        self._state_every_s = state_every_s
        self._commands: queue.Queue[OperatorCommand] = queue.Queue()
        self._stop = threading.Event()
        self.errors = 0
        hub.subscribe(lambda e: bus.publish({"type": "event", "event": event_to_dict(e)}))
        self._state: dict[str, Any] = {}
        self.refresh_state()

    def refresh_state(self) -> dict[str, Any]:
        """Take a snapshot on the loop thread and publish it; never raises."""

        try:
            state = {**self.hub.snapshot(), "hub_errors": self.errors}
        except Exception as exc:  # noqa: BLE001 - a broken snapshot must not stop the loop
            self._report("state", exc)
            return self._state
        self._state = state
        self.bus.publish({"type": "state", "state": state})
        return state

    def submit(self, command: OperatorCommand, timeout_s: float = 2.0) -> dict[str, Any]:
        if command.name not in self._handlers:
            return {"ok": False, "error": "unknown_command"}
        self._commands.put(command)
        if not command.done.wait(timeout_s):
            if command.cancel():
                return {"ok": False, "error": "hub_busy_not_applied"}  # skipped; safe to retry
            # Already running: it will be applied, so never tell the operator otherwise.
            if not command.done.wait(timeout_s):
                return {"ok": False, "error": "hub_busy_still_applying"}
        return command.result or {"ok": False}

    @property
    def state(self) -> dict[str, Any]:
        """Last snapshot taken on the loop thread (HTTP threads read this, not the hub)."""

        return self._state

    def stop(self) -> None:
        self._stop.set()

    def run_once(self, dt_s: float) -> None:
        ran = False
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                break
            ran = True
            if not command.claim():
                command.result = {"ok": False, "error": "cancelled"}
                command.done.set()
                continue
            try:
                command.result = {"ok": True, **self._handlers[command.name](command.args)}
            except (ValueError, KeyError) as exc:
                command.result = {"ok": False, "error": str(exc)}
            except Exception as exc:  # noqa: BLE001 - one bad command must not stop the hub
                command.result = {"ok": False, "error": f"internal:{exc.__class__.__name__}"}
                self._report("command", exc)
            command.done.set()
        if ran:
            self.refresh_state()  # the screen reflects an operator action at once
        try:
            self._step(dt_s)
        except Exception as exc:  # noqa: BLE001 - keep ticking; the error is shown on screen
            self._report("tick", exc)

    def _report(self, where: str, exc: Exception) -> None:
        self.errors += 1
        self.bus.publish({"type": "error", "where": where, "error": exc.__class__.__name__,
                          "detail": str(exc)[:200]})

    def run(self) -> None:
        last = time.monotonic()
        next_state = last
        while not self._stop.is_set():
            now = time.monotonic()
            self.run_once(now - last)
            last = now
            if now >= next_state:
                self.refresh_state()
                next_state = now + self._state_every_s
            time.sleep(self._tick_s)
