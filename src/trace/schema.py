"""Dependency-free constants for the initial Interaction Trace contract."""

REQUIRED_FIELDS = (
    "timestamp",
    "source_class",
    "source_token",
    "fabric_context",
    "auth_mode",
    "command_kind",
    "resolved_target",
    "pre_state",
    "post_state",
    "result",
    "delta_t",
)

SOURCE_CLASSES = ("CASE", "LOCAL", "GROUP")
COMMAND_KINDS = ("ON", "OFF", "TOGGLE")
