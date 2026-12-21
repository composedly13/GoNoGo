"""Controller identity and the sink that turns a Routine intent into a send.

A Controller's own configuration is *what we intended to send*, never proof
of the Source the device received. The received Source still comes only
from the device Trace and the Source Attribution evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from matter.automations import CommandIntent

_ALIAS = re.compile(r"[a-z][a-z0-9_-]{0,31}\Z")


@dataclass(frozen=True)
class ControllerIdentity:
    alias: str
    controller_node_id: int
    light_node_id: int
    endpoint: int = 1
    storage_dir: str | None = None

    def __post_init__(self) -> None:
        if not _ALIAS.fullmatch(self.alias):
            raise ValueError("controller alias must be a short lowercase name")
        for name in ("controller_node_id", "light_node_id"):
            value = getattr(self, name)
            if type(value) is not int or not 0 < value < 2**64:
                raise ValueError(f"{name} must be a 64-bit node ID")
        if type(self.endpoint) is not int or not 0 <= self.endpoint <= 0xFFFE:
            raise ValueError("endpoint out of range")


@dataclass(frozen=True)
class CommandOutcome:
    intent_id: object
    controller_alias: str
    command: str
    accepted: bool
    started_mono_s: float
    finished_mono_s: float
    error: str | None = None

    @property
    def latency_s(self) -> float:
        return self.finished_mono_s - self.started_mono_s


class CommandSink(Protocol):
    def send(self, intent: CommandIntent, now_s: float) -> CommandOutcome: ...


@dataclass
class RecordingCommandSink:
    """Test/mock sink: records intents and reports them accepted. No Matter I/O."""

    identity: ControllerIdentity
    sent: list[CommandIntent] = field(default_factory=list)

    def send(self, intent: CommandIntent, now_s: float) -> CommandOutcome:
        if intent.controller_alias != self.identity.alias:
            raise ValueError("intent routed to the wrong Controller")
        self.sent.append(intent)
        return CommandOutcome(
            intent.intent_id, self.identity.alias, intent.command, True, now_s, now_s
        )
