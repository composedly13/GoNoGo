"""Typed loader for ``hub.toml`` (stdlib ``tomllib``).

Strict on purpose: unknown sections or keys, inline secrets, mock Source in
live mode, and ``p0_verified`` without an evidence reference are rejected
before anything starts.
"""

from __future__ import annotations

import math
import re
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

from gate import RulePolicy, RunMode, SafetyPolicy, SourceAttribution


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class RuntimeSettings:
    mode: str = "mock"
    state_dir: str = "/var/lib/gonogo"
    source_attribution: str = "unverified"
    p0_evidence: str = ""
    registry_version: str = "demo-v1"
    ai_enabled: bool = False
    llm_enabled: bool = False


@dataclass(frozen=True)
class RuleSettings:
    short_reversal_s: float = 5.0
    hold_reversal_s: float = 120.0


@dataclass(frozen=True)
class SafetySettings:
    user_allows_auto_pause: bool = False
    device_class: str = "light"
    recent_local_s: float = 120.0
    pause_s: float = 60.0


@dataclass(frozen=True)
class AutomationSettings:
    delay_s: float = 1.5
    occupancy_fixed: bool = True
    dark_at_or_below_lux: float = 30.0
    bright_at_or_above_lux: float = 60.0
    lying_at_or_above: float = 0.6
    up_at_or_below: float = 0.3
    settle_s: float = 0.5
    sensor_stale_after_s: float = 10.0


@dataclass(frozen=True)
class ControllerSettings:
    name: str
    alias: str
    controller_node_id: int
    light_node_id: int
    endpoint: int = 1
    storage_dir: str = ""
    fabric_context: str = ""

    @property
    def peer_node_hex(self) -> str:
        return f"{self.controller_node_id:016X}"


@dataclass(frozen=True)
class MatterSettings:
    chip_tool: str = "chip-tool"
    command_timeout_s: float = 5.0
    session: str = "interactive"
    light_view: str = "subscription"
    subscribe_max_interval_s: int = 10


@dataclass(frozen=True)
class MqttSettings:
    host: str = "127.0.0.1"
    port: int = 1883
    mosquitto_sub: str = "mosquitto_sub"
    trace_topic: str = "gonogo/v1/+/trace"
    pressure_topic: str = "gonogo/v1/+/pressure"
    lux_topic: str = "gonogo/v1/+/lux"
    status_topic: str = "gonogo/v1/+/status"
    username: str = ""
    password_file: str = ""


@dataclass(frozen=True)
class NrfSettings:
    device: str = "/dev/gonogo-nrf"
    baud: int = 115200
    timeout_ms: int = 150


@dataclass(frozen=True)
class LlmSettings:
    endpoint: str = "http://127.0.0.1:8080"
    model_id: str = "unconfigured"
    timeout_ms: int = 2500
    model_file: str = ""
    model_sha256: str = ""
    health_interval_s: float = 5.0
    failure_threshold: int = 3
    cooldown_s: float = 30.0


@dataclass(frozen=True)
class DashboardSettings:
    bind: str = "127.0.0.1"
    port: int = 8081


@dataclass(frozen=True)
class EspSettings:
    """Which ESP32-S3 plays which demo role (``device_id``, contract 5.1.3).

    Display only: the screen keeps a row per role even before the device is
    heard. Empty = not known yet; the role is then taken from the topic the
    device publishes on (trace / pressure / lux).
    """

    light: str = ""      # ESP #1: Matter light, Trace + LOCAL
    pressure: str = ""   # ESP #2: FSR406 under the pillow -> automation B
    lux: str = ""        # ESP #3: BH1750 -> automation A
    # PR #11 S1: ESP #3 is a Matter Light Sensor (no MQTT). "matter" keeps its row from
    # reading as a silent board; the Matter subscription itself is not wired yet.
    lux_via: str = "mqtt"


@dataclass(frozen=True)
class HubSettings:
    runtime: RuntimeSettings
    rule: RuleSettings
    safety: SafetySettings
    automation: AutomationSettings
    controllers: tuple[ControllerSettings, ...]
    matter: MatterSettings
    mqtt: MqttSettings
    nrf: NrfSettings
    llm: LlmSettings
    dashboard: DashboardSettings
    esp: EspSettings = EspSettings()

    @property
    def run_mode(self) -> RunMode:
        return RunMode(self.runtime.mode)

    @property
    def source_attribution(self) -> SourceAttribution:
        return SourceAttribution(self.runtime.source_attribution)

    def rule_policy(self) -> RulePolicy:
        return RulePolicy(self.rule.short_reversal_s, self.rule.hold_reversal_s)

    def safety_policy(self) -> SafetyPolicy:
        return SafetyPolicy(
            user_allows_auto_pause=self.safety.user_allows_auto_pause,
            recent_local_s=self.safety.recent_local_s,
            pause_s=self.safety.pause_s,
        )

    def controller(self, alias: str) -> ControllerSettings:
        for controller in self.controllers:
            if controller.alias == alias:
                return controller
        raise KeyError(alias)


_SECRET_KEYS = re.compile(r"(password|secret|token|api_key)$")
_HEX16 = re.compile(r"[0-9A-Fa-f]{16}\Z")
_DEVICE_ID = re.compile(r"esp32s3-[0-9a-f]{6}\Z")


def _build(cls, section: str, data: dict[str, Any], **extra):
    if not isinstance(data, dict):
        raise ConfigError(f"[{section}] must be a table")
    allowed = {f.name: f for f in fields(cls)}
    values: dict[str, Any] = dict(extra)
    for key, value in data.items():
        if _SECRET_KEYS.search(key):
            raise ConfigError(f"[{section}] {key}: secrets must not be inline; use a *_file path")
        if key not in allowed or key in extra:
            raise ConfigError(f"[{section}] unknown key: {key}")
        default = allowed[key].default
        expected = type(default) if default is not None else None
        if expected is float and type(value) is int:
            value = float(value)
        if expected is not None and type(value) is not expected:
            raise ConfigError(f"[{section}] {key} must be {expected.__name__}")
        if type(value) is float and (not math.isfinite(value) or value < 0):
            raise ConfigError(f"[{section}] {key} must be finite and nonnegative")
        values[key] = value
    try:
        return cls(**values)
    except TypeError as exc:
        raise ConfigError(f"[{section}] missing required key ({exc})") from exc


def parse_settings(document: dict[str, Any]) -> HubSettings:
    if document.get("config_version") != 1:
        raise ConfigError("config_version must be 1")
    known = {"config_version", "runtime", "rule", "safety", "automation", "controllers",
             "matter", "mqtt", "nrf", "llm", "dashboard", "esp"}
    unknown = set(document) - known
    if unknown:
        raise ConfigError(f"unknown sections: {', '.join(sorted(unknown))}")

    runtime = _build(RuntimeSettings, "runtime", document.get("runtime", {}))
    if runtime.mode not in ("mock", "live"):
        raise ConfigError("runtime.mode must be mock or live")
    if runtime.source_attribution not in ("unverified", "mock", "p0_verified"):
        raise ConfigError("runtime.source_attribution must be unverified, mock, or p0_verified")
    if runtime.mode == "live" and runtime.source_attribution == "mock":
        raise ConfigError("live mode cannot use mock Source attribution")
    if runtime.source_attribution == "p0_verified" and not runtime.p0_evidence.strip():
        raise ConfigError("p0_verified requires runtime.p0_evidence (experiment ledger entry)")

    controllers = []
    raw_controllers = document.get("controllers", {})
    if not isinstance(raw_controllers, dict):
        raise ConfigError("[controllers] must be a table of named controllers")
    for name, table in raw_controllers.items():
        if not isinstance(table, dict):
            raise ConfigError(f"[controllers.{name}] must be a table")
        missing = {"alias", "controller_node_id", "light_node_id"} - set(table)
        if missing:
            raise ConfigError(f"[controllers.{name}] missing: {', '.join(sorted(missing))}")
        allowed = {f.name for f in fields(ControllerSettings)} - {"name"}
        bad = set(table) - allowed
        if bad:
            raise ConfigError(f"[controllers.{name}] unknown key: {', '.join(sorted(bad))}")
        controller = ControllerSettings(name=name, **table)
        if controller.alias not in ("A", "B"):
            raise ConfigError(f"[controllers.{name}] alias must be A or B")
        for key in ("controller_node_id", "light_node_id", "endpoint"):
            if type(getattr(controller, key)) is not int:
                raise ConfigError(f"[controllers.{name}] {key} must be an integer")
        if controller.fabric_context and not _HEX16.fullmatch(controller.fabric_context):
            raise ConfigError(f"[controllers.{name}] fabric_context must be 16 hex digits")
        if ".." in Path(controller.storage_dir).parts or Path(controller.storage_dir).is_absolute():
            raise ConfigError(f"[controllers.{name}] storage_dir must stay inside state_dir")
        controllers.append(controller)
    if sorted(c.alias for c in controllers) not in ([], ["A", "B"]):
        raise ConfigError("define exactly one controller with alias A and one with alias B")

    settings = HubSettings(
        runtime=runtime,
        rule=_build(RuleSettings, "rule", document.get("rule", {})),
        safety=_build(SafetySettings, "safety", document.get("safety", {})),
        automation=_build(AutomationSettings, "automation", document.get("automation", {})),
        controllers=tuple(controllers),
        matter=_build(MatterSettings, "matter", document.get("matter", {})),
        mqtt=_build(MqttSettings, "mqtt", document.get("mqtt", {})),
        nrf=_build(NrfSettings, "nrf", document.get("nrf", {})),
        llm=_build(LlmSettings, "llm", document.get("llm", {})),
        dashboard=_build(DashboardSettings, "dashboard", document.get("dashboard", {})),
        esp=_build(EspSettings, "esp", document.get("esp", {})),
    )
    esp_ids = [v for v in (settings.esp.light, settings.esp.pressure, settings.esp.lux) if v]
    if any(not _DEVICE_ID.fullmatch(v) for v in esp_ids):
        raise ConfigError("[esp] device ids must look like esp32s3-<6 lowercase hex>")
    if len(set(esp_ids)) != len(esp_ids):
        raise ConfigError("[esp] one device cannot play two roles")
    if settings.esp.lux_via not in ("mqtt", "matter"):
        raise ConfigError("esp.lux_via must be mqtt or matter")
    if settings.matter.session not in ("interactive", "per_command"):
        raise ConfigError("matter.session must be interactive or per_command")
    if settings.matter.light_view not in ("subscription", "trace"):
        raise ConfigError("matter.light_view must be subscription or trace")
    if settings.llm.model_sha256 and not re.fullmatch(r"[0-9a-f]{64}", settings.llm.model_sha256):
        raise ConfigError("llm.model_sha256 must be 64 lowercase hex digits")
    if settings.matter.light_view == "subscription" and settings.matter.session != "interactive":
        raise ConfigError("light_view = subscription needs session = interactive")
    settings.rule_policy()  # validates the window ordering
    settings.safety_policy()
    return settings


def load_settings(path: str | Path) -> HubSettings:
    with open(path, "rb") as handle:
        try:
            document = tomllib.load(handle)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"invalid TOML: {exc}") from exc
    return parse_settings(document)
