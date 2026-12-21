"""chip-tool subprocess sink for one Controller (alpha or beta).

Untested against a real chip-tool build: the SDK pin, binary path, and the
commissioned light node IDs come from local configuration on the Pi. The
runner is injected so tests never start a process or touch Matter.
"""

from __future__ import annotations

import subprocess
import time
from collections.abc import Callable, Sequence

from matter.automations import CommandIntent

from .base import CommandOutcome, ControllerIdentity

Runner = Callable[[Sequence[str], float], tuple[int, str]]


def build_onoff_argv(binary: str, identity: ControllerIdentity, command: str) -> list[str]:
    if command not in ("ON", "OFF"):
        raise ValueError("demo Controllers send only ON or OFF")
    argv = [
        binary,
        "onoff",
        command.lower(),
        str(identity.light_node_id),
        str(identity.endpoint),
        "--commissioner-name",
        identity.alias,
        "--commissioner-nodeid",
        str(identity.controller_node_id),
    ]
    if identity.storage_dir:
        argv += ["--storage-directory", identity.storage_dir]
    return argv


def _run(argv: Sequence[str], timeout_s: float) -> tuple[int, str]:
    completed = subprocess.run(
        list(argv), capture_output=True, text=True, timeout=timeout_s, check=False
    )
    return completed.returncode, (completed.stderr or "")[-400:]


class ChipToolCommandSink:
    def __init__(
        self,
        identity: ControllerIdentity,
        *,
        binary: str = "chip-tool",
        timeout_s: float = 5.0,
        runner: Runner = _run,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.identity = identity
        self._binary = binary
        self._timeout_s = timeout_s
        self._runner = runner
        self._clock = clock

    def send(self, intent: CommandIntent, now_s: float) -> CommandOutcome:
        if intent.controller_alias != self.identity.alias:
            raise ValueError("intent routed to the wrong Controller")
        argv = build_onoff_argv(self._binary, self.identity, intent.command)
        started = self._clock()
        try:
            code, detail = self._runner(argv, self._timeout_s)
        except subprocess.TimeoutExpired:
            code, detail = -1, "timeout"
        except OSError as exc:
            code, detail = -1, f"os_error:{exc.__class__.__name__}"
        finished = self._clock()
        return CommandOutcome(
            intent.intent_id,
            self.identity.alias,
            intent.command,
            code == 0,
            now_s,
            now_s + (finished - started),
            None if code == 0 else (detail.strip() or f"exit_{code}"),
        )
