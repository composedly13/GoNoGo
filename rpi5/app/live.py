"""Live hub assembly from ``hub.toml``: MQTT in, chip-tool out, optional nRF/LLM.

Not yet run on the Pi. Every external process or device is created through
an injectable factory so the whole assembly is testable on a laptop.

Light view: with ``matter.light_view = "subscription"`` each automation sees
the light only through its own Controller's OnOff subscription (one
``chip-tool interactive`` session per Controller). ``"trace"`` is the interim
fallback (latest Trace ``post_state``) and is disclosed in the event log.
"""

from __future__ import annotations

import json
import queue
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agent import HoldService, LlamaServerBackend, LlmSupervisor, http_health_probe
from matter.automations import CommandIntent, OccupancyLightAutomation, SleepOffAutomation
from matter.controllers import (
    ChipToolCommandSink,
    ChipToolSession,
    CommandOutcome,
    ControllerIdentity,
)
from matter.sensors import DarknessDetector, FixedOccupancy, SleepDetector
from model.clients import NrfInferenceClient
from trace.recorder import SQLiteTraceRecorder, TraceTransport

from .config import HubSettings
from .esp_status import EspStatusBoard
from .hub import Hub, HubConfig
from .journal import EventJournal
from .mqtt_input import MosquittoSubscriber, MqttRouter, parse_sensor_reading, topic_matches
from .nrf_link import link_view, maintain_link
from .sensor_timeline import SensorTimeline

SCHEMA = Path(__file__).resolve().parents[2] / "configs" / "rpi5" / "internal-schema-v0.1.sql"


class AsyncCommandSender:
    """One worker thread per Controller; the hub loop never waits on chip-tool.

    A Command that waited in the queue longer than ``max_age_s`` (the previous
    one hung until its timeout) is not sent: a late light change would no
    longer be the reaction the automation meant, and would look like a new one.
    """

    def __init__(self, sink: ChipToolCommandSink | ChipToolSession, clock: Callable[[], float],
                 *, max_age_s: float = 3.0) -> None:
        self._sink = sink
        self._clock = clock
        self._max_age_s = max_age_s
        self._jobs: queue.Queue[CommandIntent | None] = queue.Queue()
        self.outcomes: queue.Queue[CommandOutcome] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name=f"cmd-{sink.identity.alias}", daemon=True)
        self._thread.start()

    def submit(self, intent: CommandIntent) -> None:
        self._jobs.put(intent)

    def stop(self) -> None:
        self._jobs.put(None)
        self._thread.join(timeout=3)

    def _run(self) -> None:
        while True:
            intent = self._jobs.get()
            if intent is None:
                return
            now = self._clock()
            if now - intent.created_mono_s > self._max_age_s:
                self.outcomes.put(CommandOutcome(intent.intent_id, intent.controller_alias,
                                                 intent.command, False, now, now, "stale_not_sent"))
                continue
            try:
                outcome = self._sink.send(intent, now)
            except Exception as exc:  # noqa: BLE001 - keep this Controller's worker alive
                outcome = CommandOutcome(intent.intent_id, intent.controller_alias, intent.command,
                                         False, now, self._clock(), f"internal:{exc.__class__.__name__}")
            self.outcomes.put(outcome)


@dataclass
class LiveFactories:
    popen: Callable[..., subprocess.Popen] = subprocess.Popen
    chip_tool_runner: Callable | None = None
    chip_popen: Callable[..., subprocess.Popen] = subprocess.Popen
    serial: Callable[[str, int], Any] | None = None
    llm_backend: Callable[[HubSettings], Any] | None = None
    llm_probe: Callable[[HubSettings], Callable[[], str]] | None = None


@dataclass
class LiveHub:
    hub: Hub
    recorder: SQLiteTraceRecorder
    automation_a: OccupancyLightAutomation
    automation_b: SleepOffAutomation
    senders: dict[str, AsyncCommandSender]
    subscriber: MosquittoSubscriber
    router: MqttRouter
    nrf: NrfInferenceClient | None
    clock: Callable[[], float]
    _status: queue.Queue
    sessions: dict[str, ChipToolSession]
    journal: EventJournal | None = None
    light_view: str = "subscription"
    subscribe_max_s: int = 10
    open_nrf: Callable[[], Any] | None = None
    nrf_timeout_s: float = 0.150
    _next_ping: float = 0.0
    _next_session_check: float = 0.0
    mqtt_state: str = "starting"
    input_errors: int = 0
    esp: EspStatusBoard | None = None
    sensors: SensorTimeline | None = None
    llm: LlmSupervisor | None = None

    def status(self) -> dict[str, Any]:
        sessions = {name: {"alive": s.alive, "light": s.light_on,
                           "report_age_s": None if s.report is None
                           else round(self.clock() - s.report.at_s, 1)}
                    for name, s in self.sessions.items()}
        return {
            "mqtt": self.mqtt_state,
            "mqtt_dropped": self.subscriber.dropped,
            "mqtt_malformed": self.subscriber.malformed,
            "input_errors": self.input_errors,
            "trace_deferred": self.recorder.deferred,
            "chip_tool": sessions,
            "light_view": self.light_view,
            "nrf": link_view(self.nrf, kind="device", configured=self.open_nrf is not None),
            "esp": [] if self.esp is None else self.esp.view(self.clock()),
            "esp_evidence": None if self.esp is None else self.esp.evidence(self.clock()),
            "llm": None if self.llm is None else self.llm.status(),
        }

    def _maintain_nrf(self) -> None:
        if self.open_nrf is None:
            return
        # Ping when ready; otherwise reopen the port and handshake (contract 4.6).
        self.nrf = maintain_link(
            self.nrf, self.open_nrf, clock=self.clock, timeout_s=self.nrf_timeout_s,
            note=lambda **kw: self.hub.note("input_status", source="nrf", **kw),
            attach=self.hub.attach_nrf,
        )

    def _light_for(self, controller_name: str) -> bool | None:
        if self.light_view == "subscription":
            session = self.sessions.get(controller_name)
            return session.light_on if session is not None else None
        return self.hub.light_on

    def _check_sessions(self, now: float) -> None:
        if now < self._next_session_check:
            return
        self._next_session_check = now + 5.0
        for name, session in self.sessions.items():
            if not session.alive:
                self.hub.note("input_status", source=f"chip-tool:{name}", state="restarting",
                              detail="session not alive")
                try:
                    session.start()
                    session.subscribe_onoff(0, self.subscribe_max_s)
                except OSError as exc:
                    self.hub.note("input_status", source=f"chip-tool:{name}", state="failed",
                                  detail=exc.__class__.__name__)

    def step(self, _dt: float) -> None:
        now = self.clock()
        while True:
            try:
                source, state, detail = self._status.get_nowait()
            except queue.Empty:
                break
            if source == "mqtt":
                self.mqtt_state = state
            self.hub.note("input_status", source=source, state=state, detail=detail)
        for message in self.subscriber.drain():
            try:
                self.router.route(message)
                if self.esp is not None:
                    self._observe_esp(message, now)
            except Exception as exc:  # noqa: BLE001 - one bad message must not drop the batch
                self.input_errors += 1
                self.hub.note("input_error", topic=message.topic, error=exc.__class__.__name__,
                              detail=str(exc)[:160])
        if self.sensors is not None:
            self._guard("sensors", self._sensor_events, now)
        self._guard("chip-tool", self._check_sessions, now)
        for automation in (self.automation_a, self.automation_b):
            self._guard(f"routine:{automation.routine.spec.key}", self._step_automation, automation, now)
        for sender in self.senders.values():
            while True:
                try:
                    outcome = sender.outcomes.get_nowait()
                except queue.Empty:
                    break
                self.hub.note("command_outcome", controller=outcome.controller_alias,
                              command=outcome.command, accepted=outcome.accepted,
                              latency_s=round(outcome.latency_s, 3), error=outcome.error)
        if now >= self._next_ping:
            self._next_ping = now + 5.0
            self._guard("nrf", self._maintain_nrf)
        if self.esp is not None:
            self._guard("esp", self._poll_esp, now)
        self.hub.tick()  # Hold polling always runs, whatever failed above

    def _observe_esp(self, message, now: float) -> None:
        """Board-level view of every trace/pressure/lux message, usable or not."""

        mqtt = self.router.settings
        parts = message.topic.split("/")
        if len(parts) < 3:
            return
        for kind, pattern in (("trace", mqtt.trace_topic), ("pressure", mqtt.pressure_topic),
                              ("lux", mqtt.lux_topic)):
            if topic_matches(pattern, message.topic):
                break
        else:
            return
        if kind == "trace":
            notes = self.esp.observe(parts[2], kind, now)
        else:
            reading = parse_sensor_reading(message.payload, kind)
            notes = self.esp.observe(parts[2], kind, now, reading.value, seq=reading.seq,
                                     problem=reading.problem, boot_id=reading.boot_id)
            if reading.value is not None and self.sensors is not None:
                self.sensors.reading(kind, reading.value)
        for state, detail in notes:
            self.hub.note("input_status", source=f"esp:{parts[2]}", state=state, detail=detail)

    def _sensor_events(self, now: float) -> None:
        conditions = {"lux": self.automation_a.condition(now),
                      "pressure": self.automation_b.condition(now)}
        for data in self.sensors.check(conditions):
            self.hub.note("sensor_state", **data)

    def _poll_esp(self, now: float) -> None:
        for device, state, detail in self.esp.poll(now):
            self.hub.note("input_status", source=f"esp:{device}", state=state, detail=detail)

    def _step_automation(self, automation, now: float) -> None:
        automation.observe_light(self._light_for(automation.routine.controller_alias))
        intent = automation.step(now)
        if intent is not None:
            self.hub.note("command_intent", routine=intent.routine_key,
                          controller=intent.controller_alias, command=intent.command)
            self.senders[intent.controller_alias].submit(intent)

    def _guard(self, where: str, fn: Callable[..., None], *args: Any) -> None:
        """Isolate one adapter stage: report its fault, keep the rest of the tick."""

        try:
            fn(*args)
        except Exception as exc:  # noqa: BLE001 - one adapter must not stall the others
            self.input_errors += 1
            self.hub.note("input_error", topic=where, error=exc.__class__.__name__,
                          detail=str(exc)[:160])

    def close(self) -> None:
        self.subscriber.stop()
        for sender in self.senders.values():
            sender.stop()
        for session in self.sessions.values():
            session.stop()
        if self.llm is not None:
            self.llm.stop()
        try:
            self.hub.close()  # records how far observation reached (training export)
        except Exception:  # noqa: BLE001 - shutdown continues; export then uses last activity
            pass
        if self.journal is not None:
            self.journal.close()
        self.recorder.close()


def _device_status(board: EspStatusBoard, put: Callable[[tuple], None], device: str,
                   status: dict, now: float) -> None:
    """Keep the contract-8 ESP view; journal online changes and new trace_dropped."""

    for state, detail in board.update(device, status, now):
        put((f"esp:{device}", state, detail))


def _register_bindings(recorder: SQLiteTraceRecorder, settings: HubSettings) -> list[str]:
    existing = {(b.fabric_context, b.case_peer_node_id)
                for b in recorder.list_bindings(settings.runtime.registry_version)}
    registered = []
    for controller in settings.controllers:
        if not controller.fabric_context:
            continue
        key = (controller.fabric_context.upper(), controller.peer_node_hex)
        if key not in existing:
            recorder.register_pending_binding(
                registry_version=settings.runtime.registry_version,
                fabric_context=key[0], case_peer_node_id=key[1],
                controller_alias=controller.alias,
            )
        registered.append(controller.alias)
    return registered


def build_live(settings: HubSettings, factories: LiveFactories | None = None,
               clock: Callable[[], float] = time.monotonic) -> LiveHub:
    f = factories or LiveFactories()
    state_dir = Path(settings.runtime.state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    recorder = SQLiteTraceRecorder(state_dir / "gonogo.sqlite3", SCHEMA)
    bound = _register_bindings(recorder, settings)

    auto = settings.automation
    a_ctl, b_ctl = settings.controller("A"), settings.controller("B")
    automation_a = OccupancyLightAutomation(
        DarknessDetector(dark_at_or_below_lux=auto.dark_at_or_below_lux,
                         bright_at_or_above_lux=auto.bright_at_or_above_lux,
                         stale_after_s=auto.sensor_stale_after_s),
        occupancy=FixedOccupancy(auto.occupancy_fixed), controller_alias=a_ctl.name,
        delay_s=auto.delay_s,
    )
    automation_b = SleepOffAutomation(
        SleepDetector(lying_at_or_above=auto.lying_at_or_above, up_at_or_below=auto.up_at_or_below,
                      settle_s=auto.settle_s, stale_after_s=auto.sensor_stale_after_s),
        controller_alias=b_ctl.name, delay_s=auto.delay_s,
    )

    senders: dict[str, AsyncCommandSender] = {}
    sessions: dict[str, ChipToolSession] = {}
    for controller in (a_ctl, b_ctl):
        identity = ControllerIdentity(
            controller.name, controller.controller_node_id, controller.light_node_id,
            controller.endpoint,
            str(state_dir / controller.storage_dir) if controller.storage_dir else None,
        )
        if settings.matter.session == "interactive":
            session = ChipToolSession(identity, binary=settings.matter.chip_tool,
                                      popen=f.chip_popen, clock=clock,
                                      command_timeout_s=settings.matter.command_timeout_s)
            try:
                session.start()
                session.subscribe_onoff(0, settings.matter.subscribe_max_interval_s)
            except OSError:
                pass  # reported and retried by LiveHub._check_sessions
            sessions[controller.name] = session
            senders[controller.name] = AsyncCommandSender(session, clock)
        else:
            kwargs = {"binary": settings.matter.chip_tool,
                      "timeout_s": settings.matter.command_timeout_s}
            if f.chip_tool_runner is not None:
                kwargs["runner"] = f.chip_tool_runner
            senders[controller.name] = AsyncCommandSender(ChipToolCommandSink(identity, **kwargs), clock)

    open_nrf = None
    if settings.runtime.ai_enabled:
        def open_nrf():
            if f.serial is not None:
                return f.serial(settings.nrf.device, settings.nrf.baud)
            from model.clients.serial_posix import PosixSerialTransport

            return PosixSerialTransport(settings.nrf.device, baud=settings.nrf.baud)
    nrf = None
    if open_nrf is not None:
        try:
            nrf = NrfInferenceClient(open_nrf(), clock=clock, timeout_s=settings.nrf.timeout_ms / 1000)
            nrf.handshake()
        except (OSError, RuntimeError):
            nrf = None  # retried every 5 s by LiveHub._maintain_nrf

    status: queue.Queue = queue.Queue()
    backend = None
    supervisor = None
    if settings.runtime.llm_enabled:
        backend = (f.llm_backend(settings) if f.llm_backend
                   else LlamaServerBackend(settings.llm.endpoint, model_id=settings.llm.model_id))
        probe = f.llm_probe(settings) if f.llm_probe else http_health_probe(settings.llm.endpoint)
        supervisor = LlmSupervisor(
            backend, probe, clock=clock, failure_threshold=settings.llm.failure_threshold,
            cooldown_s=settings.llm.cooldown_s,
            on_change=lambda state, info: status.put(("llm", state, json.dumps(info, default=str))),
        )
    hold = HoldService(backend, clock=clock, supervisor=supervisor)

    config = HubConfig(
        run_mode=settings.run_mode, source_attribution=settings.source_attribution,
        device_class=settings.safety.device_class, registry_version=settings.runtime.registry_version,
        rule=settings.rule_policy(), safety=settings.safety_policy(),
        hold_timeout_s=settings.llm.timeout_ms / 1000,
    )
    hub = Hub(config, recorder, clock=clock, automation_a=automation_a, nrf=nrf, hold=hold)
    journal = EventJournal(state_dir / "journal")
    hub.subscribe(journal.write)
    hub.note("startup", mode=settings.runtime.mode, bindings=bound,
             ai=bool(nrf and nrf.ready), ai_requested=settings.runtime.ai_enabled,
             llm=backend is not None, light_view=settings.matter.light_view,
             matter_session=settings.matter.session,
             p0_evidence=settings.runtime.p0_evidence or None)

    mqtt = settings.mqtt
    esp = EspStatusBoard(
        {"light": settings.esp.light, "pressure": settings.esp.pressure, "lux": settings.esp.lux},
        sensor_stale_s=settings.automation.sensor_stale_after_s,
        matter_roles=("lux",) if settings.esp.lux_via == "matter" else (),
        fabric_contexts=tuple(c.fabric_context for c in settings.controllers))
    status_queue_put = status.put
    subscriber = MosquittoSubscriber(
        mqtt, [mqtt.trace_topic, mqtt.pressure_topic, mqtt.lux_topic, mqtt.status_topic],
        popen=f.popen,
        on_status=lambda state, detail: status.put(("mqtt", state, detail)),
    )
    router = MqttRouter(
        mqtt,
        on_trace=lambda payload: hub.on_trace(payload, TraceTransport.MQTT),
        on_pressure=lambda value: automation_b.on_pressure(value, clock()),
        on_lux=lambda value: automation_a.on_lux(value, clock()),
        on_status=lambda device, doc: _device_status(esp, status_queue_put, device, doc, clock()),
    )
    subscriber.start()
    live = LiveHub(hub, recorder, automation_a, automation_b, senders, subscriber, router,
                   nrf, clock, status, sessions, journal, settings.matter.light_view,
                   settings.matter.subscribe_max_interval_s, open_nrf,
                   settings.nrf.timeout_ms / 1000, esp=esp, llm=supervisor,
                   sensors=SensorTimeline({"dark": auto.dark_at_or_below_lux,
                                           "bright": auto.bright_at_or_above_lux,
                                           "lying": auto.lying_at_or_above,
                                           "up": auto.up_at_or_below}))
    hub.status_providers.append(live.status)
    # Judged Traces tell the board the switch works and when the light changed (lux check).
    hub.subscribe(lambda e: esp.on_trace(e.data.get("source_class"), e.data.get("post"),
                                         clock(), replay=e.data.get("replay", False))
                  if e.kind == "trace" else None)
    if supervisor is not None:
        supervisor.start(settings.llm.health_interval_s)
    return live
