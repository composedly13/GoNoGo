"""One long-lived ``chip-tool interactive`` process per Controller.

Why: spawning chip-tool per Command re-establishes CASE each time (seconds).
One session per Controller keeps the CASE session, subscribes to the light's
OnOff attribute on *that Controller's* Fabric, and sends Commands.

Each automation reads the light only from its own Controller's subscription,
so A and B stay independent. Untested against a real chip-tool build: the
log patterns below follow chip-tool's ``[TOO]`` output and must be checked
on the Pi (see the session handoff).
"""

from __future__ import annotations

import re
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from matter.automations import CommandIntent

from .base import CommandOutcome, ControllerIdentity

_ONOFF_REPORT = re.compile(r"\bOnOff:\s*(TRUE|FALSE)\b", re.IGNORECASE)
_STATUS = re.compile(r"Received Command Response Status for .*Cluster\s*=\s*0x0000_0006.*Status\s*=\s*0x([0-9A-Fa-f]+)")
_FAILURE = re.compile(r"(Run command failure|CHIP Error|Error: .*timeout|Timeout)", re.IGNORECASE)


@dataclass(frozen=True)
class LightReport:
    on: bool
    at_s: float


class ChipToolSession:
    def __init__(
        self,
        identity: ControllerIdentity,
        *,
        binary: str = "chip-tool",
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        clock: Callable[[], float] = time.monotonic,
        command_timeout_s: float = 5.0,
        on_line: Callable[[str, str], None] | None = None,
    ) -> None:
        self.identity = identity
        self._binary = binary
        self._popen = popen
        self._clock = clock
        self._timeout_s = command_timeout_s
        self._on_line = on_line or (lambda alias, line: None)
        self._proc: subprocess.Popen | None = None
        self._reader: threading.Thread | None = None
        self._lock = threading.Condition()
        self._pending: str | None = None
        self._result: tuple[bool, str | None] | None = None
        self.report: LightReport | None = None
        self.alive = False

    # -- process -------------------------------------------------------
    def _common(self) -> list[str]:
        opts = ["--commissioner-name", self.identity.alias,
                "--commissioner-nodeid", str(self.identity.controller_node_id)]
        if self.identity.storage_dir:
            opts += ["--storage-directory", self.identity.storage_dir]
        return opts

    def argv(self) -> list[str]:
        return [self._binary, "interactive", "start", *self._common()]

    def start(self) -> None:
        self._proc = self._popen(
            self.argv(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, bufsize=1, encoding="utf-8", errors="replace",
        )
        self.alive = True
        self._reader = threading.Thread(target=self._read, name=f"chip-{self.identity.alias}",
                                        daemon=True)
        self._reader.start()

    def stop(self) -> None:
        if self._proc is not None:
            try:
                self._write("quit")
            except OSError:
                pass
            if self._proc.poll() is None:
                self._proc.terminate()
        self.alive = False

    def _write(self, line: str) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise OSError("chip-tool session not started")
        self._proc.stdin.write(line + "\n")
        self._proc.stdin.flush()

    def _read(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        reason = "chip_tool_exited"
        try:
            for raw in self._proc.stdout:
                line = raw.rstrip("\n")
                self._on_line(self.identity.alias, line)
                self.feed_line(line)
        except Exception as exc:  # noqa: BLE001 - a dead reader must mark the session dead
            reason = f"reader_error:{exc.__class__.__name__}"
            if self._proc.poll() is None:
                self._proc.terminate()  # the hub restarts a session that is not alive
        finally:
            with self._lock:
                self.alive = False
                if self._pending is not None:
                    self._result = (False, reason)
                self._lock.notify_all()

    def feed_line(self, line: str) -> None:
        """Parse one output line (public for tests)."""

        match = _ONOFF_REPORT.search(line)
        if match:
            self.report = LightReport(match.group(1).upper() == "TRUE", self._clock())
            return
        with self._lock:
            if self._pending is None:
                return
            status = _STATUS.search(line)
            if status:
                code = int(status.group(1), 16)
                self._result = (code == 0, None if code == 0 else f"status_0x{code:02X}")
                self._lock.notify_all()
            elif _FAILURE.search(line):
                self._result = (False, line.strip()[-200:])
                self._lock.notify_all()

    # -- Matter operations ----------------------------------------------
    def subscribe_onoff(self, min_s: int = 0, max_s: int = 10) -> None:
        self._write(
            f"onoff subscribe on-off {min_s} {max_s} {self.identity.light_node_id} "
            f"{self.identity.endpoint} {' '.join(self._common())}"
        )

    @property
    def light_on(self) -> bool | None:
        return self.report.on if self.report is not None and self.alive else None

    def send(self, intent: CommandIntent, now_s: float) -> CommandOutcome:
        if intent.controller_alias != self.identity.alias:
            raise ValueError("intent routed to the wrong Controller")
        if intent.command not in ("ON", "OFF"):
            raise ValueError("demo Controllers send only ON or OFF")
        started = self._clock()
        with self._lock:
            self._pending = intent.command
            self._result = None
        try:
            self._write(
                f"onoff {intent.command.lower()} {self.identity.light_node_id} "
                f"{self.identity.endpoint} {' '.join(self._common())}"
            )
            with self._lock:
                self._lock.wait_for(lambda: self._result is not None, timeout=self._timeout_s)
                result = self._result or (False, "timeout")
        except OSError as exc:
            result = (False, f"os_error:{exc.__class__.__name__}")
        finally:
            with self._lock:
                self._pending = None
        finished = self._clock()
        return CommandOutcome(intent.intent_id, self.identity.alias, intent.command,
                              result[0], now_s, now_s + (finished - started), result[1])
