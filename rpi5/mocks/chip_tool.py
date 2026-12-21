"""Mock ``chip-tool interactive`` processes sharing one mock light.

Each Controller gets its own fake process. Commands change the shared light,
and every subscribed session receives an ``OnOff:`` report, the way two
Fabrics subscribed to one device would. Output lines imitate chip-tool's
``[TOO]`` log format; real chip-tool output must still be checked on the Pi.
"""

from __future__ import annotations

import queue
import re
import threading
from collections.abc import Callable

_CMD = re.compile(r"^onoff (on|off) (\d+) (\d+)")
_SUB = re.compile(r"^onoff subscribe on-off")


class SharedMockLight:
    def __init__(self, on: bool = False) -> None:
        self.on = on
        self._lock = threading.Lock()
        self._subscribers: list[Callable[[bool], None]] = []
        self.commands: list[tuple[str, str]] = []
        self.on_command: Callable[[str, str], None] | None = None  # e.g. emit an ESP Trace

    def subscribe(self, callback: Callable[[bool], None]) -> None:
        with self._lock:
            self._subscribers.append(callback)
        callback(self.on)

    def command(self, alias: str, command: str) -> None:
        with self._lock:
            self.on = command == "ON"
            self.commands.append((alias, command))
            subscribers = list(self._subscribers)
        if self.on_command is not None:
            self.on_command(alias, command)
        for callback in subscribers:
            callback(self.on)


class _Stdout:
    def __init__(self) -> None:
        self.lines: queue.Queue[str | None] = queue.Queue()

    def __iter__(self):
        while True:
            line = self.lines.get()
            if line is None:
                return
            yield line


class _Stdin:
    def __init__(self, handle: Callable[[str], None]) -> None:
        self._handle = handle

    def write(self, data: str) -> int:
        for line in data.splitlines():
            if line.strip():
                self._handle(line.strip())
        return len(data)

    def flush(self) -> None:
        pass


class MockChipToolProcess:
    def __init__(self, light: SharedMockLight, alias: str, *, fail_commands: bool = False) -> None:
        self.light = light
        self.alias = alias
        self.fail_commands = fail_commands
        self.stdout = _Stdout()
        self.stdin = _Stdin(self._handle)
        self._returncode: int | None = None
        self.written: list[str] = []

    def _emit(self, line: str) -> None:
        self.stdout.lines.put(line + "\n")

    def _report(self, on: bool) -> None:
        if self._returncode is None:
            self._emit("[1760000000.000] [1234:1234] [DMG] ReportDataMessage =")
            self._emit(f"[1760000000.001] [1234:1234] [TOO]   OnOff: {'TRUE' if on else 'FALSE'}")

    def _handle(self, line: str) -> None:
        self.written.append(line)
        if line == "quit":
            self.kill()
            return
        if _SUB.match(line):
            self.light.subscribe(self._report)
            return
        match = _CMD.match(line)
        if match:
            if self.fail_commands:
                self._emit("[1760000000.002] [1234:1234] [TOO] Run command failure: CHIP Error 0x00000032: Timeout")
                return
            self.light.command(self.alias, match.group(1).upper())
            self._emit(
                "[1760000000.003] [1234:1234] [DMG] Received Command Response Status for "
                "Endpoint=1 Cluster=0x0000_0006 Command=0x0000_0001 Status=0x0"
            )

    def poll(self) -> int | None:
        return self._returncode

    def terminate(self) -> None:
        self.kill()

    def kill(self) -> None:
        if self._returncode is None:
            self._returncode = 0
            self.stdout.lines.put(None)

    def wait(self) -> int:
        return self._returncode or 0


class MockChipToolFactory:
    """Popen-compatible factory: one MockChipToolProcess per Controller alias."""

    def __init__(self, light: SharedMockLight) -> None:
        self.light = light
        self.processes: dict[str, MockChipToolProcess] = {}
        self.fail_aliases: set[str] = set()

    def __call__(self, argv, **_kwargs) -> MockChipToolProcess:
        alias = argv[argv.index("--commissioner-name") + 1]
        proc = MockChipToolProcess(self.light, alias, fail_commands=alias in self.fail_aliases)
        self.processes[alias] = proc
        return proc
