"""Hold-only local Small LLM boundary; no model runtime is loaded here."""

from .backend import BackendError, HoldBackend, LlamaServerBackend, RawAnswer
from .contracts import (
    DEMO_ACTIONS,
    HoldRequest,
    HoldResolution,
    HoldResolutionStatus,
    HoldResponse,
    InteractionEvidence,
    resolve_hold,
)
from .hold_service import HoldRecord, HoldService
from .prompt import build_messages, parse_answer
from .supervisor import LlmState, LlmSupervisor, http_health_probe

__all__ = (
    "BackendError",
    "DEMO_ACTIONS",
    "HoldBackend",
    "HoldRecord",
    "HoldRequest",
    "HoldResolution",
    "HoldResolutionStatus",
    "HoldResponse",
    "HoldService",
    "InteractionEvidence",
    "LlamaServerBackend",
    "LlmState",
    "LlmSupervisor",
    "RawAnswer",
    "build_messages",
    "http_health_probe",
    "parse_answer",
    "resolve_hold",
)
