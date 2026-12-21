"""Hub pipeline: one received Trace -> record -> review -> judge -> act.

Order per Trace: raw commit (R1/R2) -> format/sequence assessment -> Source
claim review (R3) -> scene window -> Rule Gate (R6) -> Tiny AI reference
(R5) -> Safety Gate -> A pause or Hold request (R7). The current Matter
Command has already been executed by the device; nothing here blocks it.

Every step is logged as a ``HubEvent`` for the dashboard and the journal.
Mock runs say ``mock`` in every event; mock Source is never shown as
authenticated Source.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from agent import HoldRequest, HoldResolutionStatus, HoldService, InteractionEvidence
from gate import (
    Decision,
    HoldAction,
    RulePolicy,
    RunMode,
    SafetyContext,
    SafetyPolicy,
    SourceAttribution,
    check_pause,
    evaluate_rule,
)
from matter.automations import OccupancyLightAutomation
from model.clients import AiSource, InferenceResult, NrfInferenceClient
from model.features import FEATURE_SPEC, build_features_v1, lookback_start
from trace.ingest import parse_esp_trace
from trace.interaction import InteractionRecord, InteractionWindow, Scope
from trace.recorder import SQLiteTraceRecorder, TraceTransport
from trace.source_review import CandidateBinding, review_source

from .events import EVENT_FIELDS, HUB_ONLY_KINDS
from .trace_ingress import TraceIngress

MAX_LIVE_TRACE_AGE_S = 5.0  # delayed QoS 1 delivery is history, not a live policy trigger
REPLAY_SETTLE_S = 2.0       # let a burst of buffered Traces finish before using its final state


@dataclass(frozen=True)
class HubConfig:
    run_mode: RunMode = RunMode.MOCK
    source_attribution: SourceAttribution = SourceAttribution.MOCK
    device_class: str = "light"
    registry_version: str = "demo-v1"
    rule: RulePolicy = field(default_factory=RulePolicy)
    safety: SafetyPolicy = field(default_factory=lambda: SafetyPolicy(user_allows_auto_pause=True))
    hold_timeout_s: float = 2.5
    hold_evidence_records: int = 4

    def __post_init__(self) -> None:
        if self.run_mode is RunMode.LIVE and self.source_attribution is SourceAttribution.MOCK:
            raise ValueError("live mode cannot use mock Source attribution")


@dataclass(frozen=True)
class HubEvent:
    seq: int
    at_mono_s: float
    kind: str
    scene: str | None
    mode: str
    data: dict[str, Any]


@dataclass
class _PendingHold:
    request: HoldRequest
    decision_id: UUID


class Hub:
    def __init__(
        self,
        config: HubConfig,
        recorder: SQLiteTraceRecorder,
        *,
        clock: Callable[[], float],
        automation_a: OccupancyLightAutomation | None = None,
        nrf: NrfInferenceClient | None = None,
        hold: HoldService | None = None,
        ingress: TraceIngress | None = None,
        utc_clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.config = config
        self._recorder = recorder
        self._clock = clock
        self._utc = utc_clock or (lambda: datetime.now(timezone.utc))
        # Receipts, decisions, and markers share one Pi clock, so export can order them.
        self._ingress = ingress or TraceIngress(recorder, clock=self._utc)
        self._automation_a = automation_a
        self._nrf = nrf
        self._hold = hold or HoldService(None, clock=clock)
        self._window = InteractionWindow()
        self._last_local_ms: dict[Scope, int] = {}
        self._pending: list[_PendingHold] = []
        self._listeners: list[Callable[[HubEvent], None]] = []
        # Bounded: the journal and SQLite keep the full record.
        self.events: deque[HubEvent] = deque(maxlen=5000)
        self._event_seq = 0
        self.listener_errors = 0
        self.status_providers: list[Callable[[], dict[str, Any]]] = []
        self.scene_started_at_s: float | None = None
        self.episode_id = uuid4()
        self.scene: str | None = None
        self.decision_counts = {d.value: 0 for d in Decision}
        self.scene_decision_counts = {d.value: 0 for d in Decision}
        self.sequence_counts: dict[str, int] = {}  # per-Trace seq status (gap = lost Trace)
        self.ai_enabled = nrf is not None
        self._ai_operator_off = False
        self.light_on: bool | None = None
        self._replay_state: bool | None = None
        self._replay_until_s: float | None = None
        self.last_local_at_s: float | None = None
        self.scene_local_off_at_s: float | None = None
        self._store = recorder.decision_store()
        self._store.start_episode(self.episode_id, None, self._utc())

    # -- events -----------------------------------------------------------
    def subscribe(self, listener: Callable[[HubEvent], None]) -> None:
        self._listeners.append(listener)

    def _emit(self, kind: str, **data: Any) -> HubEvent:
        self._event_seq += 1
        event = HubEvent(self._event_seq, self._clock(), kind, self.scene,
                         self.config.run_mode.value, data)
        self.events.append(event)
        for listener in self._listeners:
            try:
                listener(event)
            except Exception:  # noqa: BLE001 - a display/journal fault must not stop judging
                self.listener_errors += 1
        return event

    # -- bindings -------------------------------------------------------
    def bindings(self) -> tuple[CandidateBinding, ...]:
        return self._recorder.list_bindings(self.config.registry_version)

    def _alias(self, record: InteractionRecord, bindings: tuple[CandidateBinding, ...]) -> str | None:
        if record.source_class != "CASE":
            return None
        matches = [
            b.controller_alias for b in bindings
            if b.fabric_context == record.fabric_context
            and b.case_peer_node_id == record.case_peer_node_id
        ]
        return matches[0] if len(matches) == 1 else None

    # -- main path ------------------------------------------------------
    def on_trace(self, payload: bytes, transport: TraceTransport = TraceTransport.MOCK) -> None:
        received_s = self._clock()
        receipt_id = self._ingress.accept(payload, transport)
        self._recorder.process_pending()
        stored = self._recorder.get_assessment(receipt_id)
        if stored is not None and stored.sequence_status:
            key = stored.sequence_status
            self.sequence_counts[key] = self.sequence_counts.get(key, 0) + 1
        if stored is None or not stored.is_new_interaction:
            self._emit(
                "trace_not_judged", receipt_id=str(receipt_id),
                validity=stored.validity.value if stored else None,
                sequence_status=stored.sequence_status if stored else None,
                rejection=stored.rejection_code if stored else "unassessed",
            )
            return

        bindings = self.bindings()
        observation = self._recorder.get_source_observation(receipt_id)
        review = review_source(observation, self.config.registry_version, bindings)
        trace = parse_esp_trace(payload)
        record = InteractionRecord.from_trace(
            trace, interaction_id=stored.interaction_id, receipt_id=receipt_id
        )
        replay = False
        if (self.config.run_mode is RunMode.LIVE and transport is TraceTransport.MQTT
                and trace.fields["time_synced"]):
            device_at = datetime.strptime(trace.fields["timestamp"],
                                          "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
            replay = (self._utc() - device_at).total_seconds() > MAX_LIVE_TRACE_AGE_S
        alias = self._alias(record, bindings)
        self._emit(
            "trace", receipt_id=str(receipt_id), seq=record.seq,
            source_class=record.source_class, source=record.source_token,
            candidate=alias, source_evidence=self._source_label(),
            quality=review.quality.value, command=record.command_kind,
            pre=record.pre_state, post=record.post_state, delta_t_s=record.delta_t_s,
            sequence_status=stored.sequence_status, replay=replay,
        )
        if replay:
            # Preserve the raw/assessed Interaction, but do not let a command from an
            # MQTT outage start a current Hold, pause A, or fake a live light/lux check.
            self._window.reset()
            self._replay_state = record.post_state
            self._replay_until_s = received_s + REPLAY_SETTLE_S
            self.light_on = None
            self._emit("trace_not_judged", receipt_id=str(receipt_id),
                       rejection="delayed_delivery", sequence_status=stored.sequence_status)
            return
        try:
            history = self._window.append(record)
        except ValueError:
            self._emit("trace_not_judged", receipt_id=str(receipt_id), rejection="out_of_order")
            return
        self._replay_state, self._replay_until_s = None, None
        self.light_on = record.post_state
        if record.source_class == "LOCAL":
            self._last_local_ms[record.scope] = record.mono_ms
            self.last_local_at_s = self._clock()
            if record.command_kind == "OFF":
                self.scene_local_off_at_s = self.last_local_at_s

        rule = evaluate_rule(history, self.config.rule)
        decision_id = uuid4()
        involved = {a for a in (alias, self._alias(rule.previous_case, bindings)
                                if rule.previous_case else None) if a}
        last_local = self._last_local_ms.get(record.scope)
        paused = frozenset({"A"}) if self._automation_a and self._automation_a.routine.paused else frozenset()
        verdict = check_pause(
            SafetyContext(
                decision=rule.decision,
                device_class=self.config.device_class,
                run_mode=self.config.run_mode,
                source_attribution=self.config.source_attribution,
                involved_aliases=frozenset(involved),
                pausable_aliases=frozenset({"A"}) if self._automation_a else frozenset(),
                seconds_since_local=None if last_local is None else (record.mono_ms - last_local) / 1000,
                already_paused=paused,
            ),
            self.config.safety,
        )
        # The Rule decides, so the A pause is applied before the Tiny AI
        # reference call; nRF latency never eats into the V6 budget.
        pause = None
        if rule.decision is Decision.NO_GO:
            self._supersede_pending(rule_no_go=True)
            if verdict.pause_allowed and self._automation_a is not None:
                pause_requested_at = self._utc()
                pause = self._automation_a.pause(self._clock(), verdict.pause_s, decision_id)
                pause_latency_s = self._clock() - received_s
                pause_applied_at = self._utc()
        features = self._record_features(record, history)
        inference = self._infer(features)
        inference_id = None
        if inference is not None and inference.p_q is not None and inference.engine:
            inference_id = self._store.record_inference(
                record.interaction_id, engine=inference.engine, model_id=inference.model_id,
                p_q=inference.p_q, c_q=inference.c_q, infer_us=inference.infer_us,
                rtt_ms=inference.rtt_ms, at=self._utc(),
            )
        self._store.record_decision(
            decision_id, receipt_id=receipt_id, interaction_id=record.interaction_id,
            episode_id=self.episode_id, inference_id=inference_id,
            binding_id=review.candidate_binding_id, label=rule.decision.value,
            reason=rule.reason.value, policy_version=rule.policy_version, at=self._utc(),
        )
        if pause is not None:
            self._store.record_automation_action(
                decision_id=decision_id, kind="pause_next_generation",
                requested_at=pause_requested_at, applied_at=pause_applied_at, status="applied",
            )
        self.decision_counts[rule.decision.value] += 1
        self.scene_decision_counts[rule.decision.value] += 1
        self._emit(
            "decision", decision_id=str(decision_id), receipt_id=str(receipt_id),
            decision=rule.decision.value, reason=rule.reason.value,
            gap_s=rule.gap_s, reversal_chain=rule.reversal_chain,
            policy=rule.policy_version, involved=sorted(involved),
            ai=self._ai_view(inference), llm_called=False,
            safety_blocked=list(verdict.blocked_by), safety_policy=verdict.policy_version,
        )

        if rule.decision is Decision.NO_GO:
            if pause is not None:
                self._emit(
                    "a_paused", decision_id=str(decision_id),
                    until_mono_s=pause.until_mono_s,
                    latency_s=round(pause_latency_s, 6),
                )
            self._emit("notify", decision_id=str(decision_id), origin="no_go",
                       message="자동화 A·B가 같은 조명을 번갈아 바꾸고 있습니다.")
        elif rule.decision is Decision.HOLD:
            self._open_hold(decision_id, history, verdict.hold_actions)

    def _source_label(self) -> str:
        if self.config.source_attribution is SourceAttribution.P0_VERIFIED:
            return "p0_verified"
        if self.config.source_attribution is SourceAttribution.MOCK:
            return "mock"
        return "device_claim_only"

    def _record_features(self, record: InteractionRecord,
                         history: tuple[InteractionRecord, ...]) -> bytes | None:
        """Build the online vector once; keep it for training export (AI on or off)."""

        try:
            features = build_features_v1(history)
            first = lookback_start(history)
        except Exception:  # noqa: BLE001 - features are reference/training only
            return None
        self._store.record_features(
            record.interaction_id, feature_spec=FEATURE_SPEC, features=features,
            history_len=len(history), lookback_first_interaction_id=first.interaction_id,
            at=self._utc(),
        )
        return features

    def _infer(self, features: bytes | None) -> InferenceResult | None:
        if self._nrf is None or not self.ai_enabled:
            return None
        if features is None:
            return InferenceResult(AiSource.UNAVAILABLE, None, None, None, None, None, None, None,
                                   "features_unavailable")
        try:
            return self._nrf.infer(features)
        except Exception as exc:  # noqa: BLE001 - reference only: a fault must not stop judging
            return InferenceResult(AiSource.UNAVAILABLE, None, None, None, None, None, None, None,
                                   f"internal:{exc.__class__.__name__}")

    @staticmethod
    def _ai_view(result: InferenceResult | None) -> dict[str, Any]:
        if result is None:
            return {"ai_source": "off"}
        return {
            "ai_source": result.ai_source.value,
            "engine": result.engine,
            "model_id": result.model_id,
            "p_repeat": None if result.p_q is None else round(result.p_q / 255, 3),
            "confidence": None if result.c_q is None else round(result.c_q / 255, 3),
            "infer_us": result.infer_us,
            "rtt_ms": None if result.rtt_ms is None else round(result.rtt_ms, 2),
            "failure": result.failure,
            "shown_as_nrf": result.ai_source is AiSource.NRF,
        }

    # -- Hold -----------------------------------------------------------
    def _open_hold(self, decision_id: UUID, history, actions) -> None:
        recent = history[-self.config.hold_evidence_records:]
        evidence = tuple(
            InteractionEvidence(r.receipt_id, r.source_class, r.source_token, r.command_kind,
                                r.pre_state, r.post_state, r.delta_t_s)
            for r in recent
        )
        now = self._clock()
        request = HoldRequest(
            request_id=uuid4(), episode_id=self.episode_id, decision_id=decision_id,
            evidence=evidence, allowed_actions=actions, created_mono_s=now,
            deadline_mono_s=now + self.config.hold_timeout_s,
            demo_scope=self.config.safety.demo_hold_scope,
        )
        self._store.record_hold_request(
            request.request_id, decision_id, request.created_mono_s, request.deadline_mono_s,
            frozenset(a.value for a in actions),
        )
        record = self._hold.submit(request)
        self._pending.append(_PendingHold(request, decision_id))
        self._emit(
            "hold_requested", decision_id=str(decision_id), request_id=str(request.request_id),
            allowed=sorted(a.value for a in actions), llm_enabled=self._hold.enabled,
            llm_called=record.called, error=record.error,
            calls_scene=self._hold.calls_scene, calls_total=self._hold.calls_total,
        )
        self.poll_holds()

    def _supersede_pending(self, *, rule_no_go: bool) -> None:
        for pending in list(self._pending):
            self._resolve(pending, rule_no_go=rule_no_go)

    def poll_holds(self) -> None:
        for pending in list(self._pending):
            self._resolve(pending, rule_no_go=False)

    def _resolve(self, pending: _PendingHold, *, rule_no_go: bool) -> None:
        resolution = self._hold.poll(
            pending.request.request_id, current_episode_id=self.episode_id, rule_no_go=rule_no_go
        )
        if resolution.status is HoldResolutionStatus.PENDING:
            return
        self._pending.remove(pending)
        hold_record = self._hold.record(pending.request.request_id)
        response = hold_record.response
        self._store.record_hold_resolution(
            pending.request.request_id, status=resolution.status.value,
            received_mono_s=response.received_mono_s if response else self._clock(),
            action_text=response.action if response else None,
            reason_text=response.reason if response else None,
            model_id=hold_record.model_id,
            applied=resolution.status is HoldResolutionStatus.ACCEPTED,
            runtime_version=hold_record.error,
        )
        self._emit(
            "hold_resolved", decision_id=str(pending.decision_id),
            request_id=str(pending.request.request_id), status=resolution.status.value,
            action=resolution.action.value if resolution.action else None,
            applied=resolution.status is HoldResolutionStatus.ACCEPTED,
            reason=response.reason if response else None,
            model_id=hold_record.model_id, error=hold_record.error,
            llm_called=hold_record.called,
            elapsed_s=None if response is None else round(
                response.received_mono_s - pending.request.created_mono_s, 3),
        )
        if resolution.status is HoldResolutionStatus.ACCEPTED and resolution.action is HoldAction.NOTIFY:
            # notify = a local screen notice only (host-runtime.md), never a network message.
            self._emit("notify", decision_id=str(pending.decision_id), origin="hold",
                       message="두 자동화가 같은 조명을 반대로 바꿨을 수 있습니다. 확인해 주세요.")

    # -- operator actions --------------------------------------------------
    def tick(self) -> None:
        if self._replay_until_s is not None and self._clock() >= self._replay_until_s:
            self.light_on = self._replay_state
            self._replay_state, self._replay_until_s = None, None
        self.poll_holds()
        if self._automation_a is not None:
            # Drain every tick: the Routine's audit list stays bounded, and a pause that
            # ran out reaches the screen and the journal (pause/release are emitted already).
            for event in self._automation_a.routine.drain_events():
                if event.kind == "pause_expired":
                    self._emit("a_pause_expired", expired_at_mono_s=event.at_mono_s)

    def scene_reset(self, scene: str) -> None:
        """Clear the judging window and episode only (D4). A pause is kept."""

        if scene not in ("A", "B", "C"):
            raise ValueError("scene must be A, B, or C")
        self.poll_holds()
        self._window.reset()
        self._last_local_ms.clear()
        now_utc = self._utc()
        self._store.end_episode(self.episode_id, now_utc)
        self.episode_id = uuid4()
        self._store.start_episode(self.episode_id, scene, now_utc)
        self._store.record_marker(self.episode_id, "scene_reset", now_utc, "장면 구분(시연 조작)")
        self._hold.new_scene()
        self.scene = scene
        self.scene_started_at_s = self._clock()
        self.scene_decision_counts = {d.value: 0 for d in Decision}
        self.scene_local_off_at_s = None
        for pending in list(self._pending):
            self._resolve(pending, rule_no_go=False)  # now stale
        self._emit("scene_reset", episode_id=str(self.episode_id), note="장면 구분(시연 조작)",
                   a_paused=bool(self._automation_a and self._automation_a.routine.paused))

    def release_a(self, note: str = "A 정지 해제(시연 조작)") -> bool:
        """Manual release is an intervention: comparisons restart after it.

        Without this, the A ON that follows a release is compared with the
        B OFF from before the pause and becomes a spurious Hold (and an LLM
        call) during the B -> C transition. The episode, LLM counts, and raw
        records are kept; only the judging window restarts.
        """

        if self._automation_a is None:
            return False
        released = self._automation_a.release(self._clock(), note)
        now_utc = self._utc()
        self._store.record_automation_action(
            decision_id=None, kind="release_pause", requested_at=now_utc,
            applied_at=now_utc if released else None,
            status="applied" if released else "not_paused",
        )
        self._store.record_marker(self.episode_id, "manual_a_release", now_utc, note)
        if released:
            self.poll_holds()
            self._window.reset()
            self._last_local_ms.clear()
        self._emit("a_released", released=released, note=note, window_restarted=released)
        return released

    def close(self) -> None:
        """Clean shutdown: the episode end tells export how far observation reached."""

        self._store.end_episode(self.episode_id, self._utc())
        self._emit("shutdown", episode_id=str(self.episode_id))

    def attach_nrf(self, client: NrfInferenceClient) -> None:
        """Late nRF attach (device plugged in after start). Respects the operator switch."""

        self._nrf = client
        if not self._ai_operator_off:
            self.ai_enabled = True

    def note(self, kind: str, **data: Any) -> HubEvent:
        """Adapter status (MQTT, chip-tool, nRF) for the screen and journal."""

        if kind in HUB_ONLY_KINDS or kind not in EVENT_FIELDS:
            raise ValueError(f"adapter cannot emit event kind {kind!r}")
        return self._emit(kind, **data)

    def set_ai_enabled(self, enabled: bool) -> bool:
        """Contract 4.7 switch: turn the Tiny AI reference path off (Rule only)."""

        self.ai_enabled = bool(enabled) and self._nrf is not None
        self._ai_operator_off = not enabled
        self._emit("ai_toggled", enabled=self.ai_enabled)
        return self.ai_enabled

    def snapshot(self) -> dict[str, Any]:
        a = self._automation_a.status() if self._automation_a else None
        return {
            "mode": self.config.run_mode.value,
            "scene": self.scene,
            "episode_id": str(self.episode_id),
            "decisions": dict(self.decision_counts),
            "scene_decisions": dict(self.scene_decision_counts),
            "sequence": dict(self.sequence_counts),
            "llm_calls_scene": self._hold.calls_scene,
            "llm_calls_total": self._hold.calls_total,
            "a_paused_until": a.paused_until_mono_s if a else None,
            "pending_holds": len(self._pending),
            "nrf_ready": bool(self._nrf and self._nrf.ready),
            "ai_enabled": self.ai_enabled,
            "llm_enabled": self._hold.enabled,
            "light_on": self.light_on,
            "last_local_at_s": self.last_local_at_s,
            "scene_local_off_at_s": self.scene_local_off_at_s,
            "now_mono_s": self._clock(),
            "source_evidence": self._source_label(),
            "scene_started_at_s": self.scene_started_at_s,
            "listener_errors": self.listener_errors,
            "devices": self._device_status(),
        }

    def _device_status(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for provider in self.status_providers:
            try:
                merged.update(provider())
            except Exception:  # noqa: BLE001 - status is best effort
                merged["status_error"] = True
        return merged
