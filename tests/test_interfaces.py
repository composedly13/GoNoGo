"""I/O contracts between modules: boundary signatures and the hub event catalog.

``docs/rpi5/interfaces.md`` explains each entry. A failing test here means a
boundary changed: update the catalog and the document together with every
caller, consumer, and the other parts' contracts where relevant.
"""

from __future__ import annotations

import importlib
import inspect
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from rpi5.app import simulate  # noqa: E402
from rpi5.app.events import EVENT_FIELDS, event_problems  # noqa: E402

# module:qualname -> (parameter names, return annotation)
BOUNDARIES = {
    "trace.ingest:parse_esp_trace": (("payload",), "ValidatedEspTrace"),
    "rpi5.app.trace_ingress:TraceIngress.accept": (("self", "payload", "transport"), "UUID"),
    "trace.source_review:review_source": (("observation", "registry_version", "bindings"),
                                          "SourceReview"),
    "trace.interaction:InteractionWindow.append": (("self", "record"),
                                                   "tuple[InteractionRecord, ...]"),
    "trace.interaction:resolve_direction": (("command_kind", "post_state"), "str"),
    "gate.rules:evaluate_rule": (("history", "policy"), "RuleEvaluation"),
    "gate.safety:check_pause": (("ctx", "policy"), "SafetyVerdict"),
    "model.features:build_features_v1": (("history",), "bytes"),
    "model.features:lookback_start": (("history",), "InteractionRecord"),
    "model.clients:NrfInferenceClient.infer": (("self", "features"), "InferenceResult"),
    "matter.automations.routine:Routine.step": (("self", "now_s", "condition"),
                                                "CommandIntent | None"),
    "matter.automations.routine:Routine.pause": (("self", "now_s", "duration_s", "decision_id"),
                                                 "PauseRecord"),
    "agent.hold_service:HoldService.submit": (("self", "request"), "HoldRecord"),
    "agent.hold_service:HoldService.poll": (("self", "request_id", "current_episode_id",
                                             "rule_no_go"), "HoldResolution"),
    "agent.contracts:resolve_hold": (("request", "response", "current_episode_id", "now_mono_s",
                                      "rule_no_go"), "HoldResolution"),
    "agent.backend:LlamaServerBackend.complete": (("self", "request", "timeout_s"), "RawAnswer"),
    "agent.backend:LlamaServerBackend.prepare": (("self", "timeout_s"), "bool"),
    "agent.prompt:build_messages": (("request",), "list[dict[str, str]]"),
    "agent.prompt:parse_answer": (("text",), "tuple[str, str] | None"),
    "agent.supervisor:LlmSupervisor.allow_call": (("self",), "tuple[bool, str | None]"),
    "agent.supervisor:LlmSupervisor.check_once": (("self",), "LlmState"),
    "agent.supervisor:LlmSupervisor.record": (("self", "ok", "error"), "None"),
    "rpi5.app.hub:Hub.on_trace": (("self", "payload", "transport"), "None"),
    "rpi5.app.hub:Hub.snapshot": (("self",), "dict[str, Any]"),
    "rpi5.app.hub:Hub.scene_reset": (("self", "scene"), "None"),
    "rpi5.app.hub:Hub.release_a": (("self", "note"), "bool"),
    "rpi5.app.hub:Hub.set_ai_enabled": (("self", "enabled"), "bool"),
    "rpi5.app.hub:Hub.note": (("self", "kind", "data"), "HubEvent"),
    "rpi5.app.runtime:HubLoop.submit": (("self", "command", "timeout_s"), "dict[str, Any]"),
    "rpi5.app.config:load_settings": (("path",), "HubSettings"),
    "matter.controllers.chip_tool_interactive:ChipToolSession.send": (("self", "intent", "now_s"),
                                                                      "CommandOutcome"),
    "rpi5.app.mqtt_input:MqttRouter.route": (("self", "message"), "str"),
    "rpi5.app.esp_status:EspStatusBoard.update": (("self", "device", "status", "now"),
                                                 "list[tuple[str, str]]"),
    "train.labels:label_sample": (("sample", "device_records", "breaks", "lookback_start_s",
                                   "observed_until_s", "horizon_ms"), "Label"),
    "train.export:collect": (("db_path", "journal_events", "pause_s", "horizon_ms"),
                             "ExportResult"),
}


def resolve(target: str):
    module, qualname = target.split(":")
    obj = importlib.import_module(module)
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj


def check_events(case: unittest.TestCase, events) -> None:
    problems = [p for e in events for p in event_problems(e.kind, e.data)]
    case.assertEqual(problems, [])


class BoundarySignatureTests(unittest.TestCase):
    def test_boundary_signatures_match_the_catalog(self) -> None:
        for target, (params, returns) in BOUNDARIES.items():
            with self.subTest(target=target):
                signature = inspect.signature(resolve(target))
                self.assertEqual(tuple(signature.parameters), params)
                self.assertEqual(signature.return_annotation, returns)

    def test_interface_document_lists_every_boundary(self) -> None:
        doc = (ROOT / "docs" / "rpi5" / "interfaces.md").read_text(encoding="utf-8")
        for target in BOUNDARIES:
            self.assertIn(target.split(":")[1], doc, target)
        for kind in EVENT_FIELDS:
            self.assertIn(f"`{kind}`", doc, kind)


class EventCatalogTests(unittest.TestCase):
    def run_scenario(self, **kwargs):
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=scratch)
        self.addCleanup(tmp.cleanup)
        clock, recorder, hub, room = simulate.build(str(Path(tmp.name) / "e.sqlite3"), **kwargs)
        self.addCleanup(recorder.close)
        return hub, room

    def test_every_event_the_hub_emits_matches_the_catalog(self) -> None:
        seen = set()
        for kwargs in ({"ai": True, "llm": True}, {"ai": False, "llm": False},
                       {"ai": True, "llm": True,
                        "llm_answer": '{"pattern": "back_and_forth", "action": "notify"}'}):
            hub, room = self.run_scenario(**kwargs)
            simulate.run_demo(room)
            room.run_for(61.0)  # pause expiry
            hub.release_a()
            hub.set_ai_enabled(False)
            hub.close()
            check_events(self, hub.events)
            seen |= {e.kind for e in hub.events}
        hub_kinds = {"trace", "decision", "a_paused", "a_pause_expired", "notify",
                     "hold_requested", "hold_resolved", "scene_reset", "a_released",
                     "ai_toggled", "shutdown"}
        self.assertLessEqual(hub_kinds, seen)

    def test_adapters_cannot_emit_hub_kinds_or_unknown_kinds(self) -> None:
        hub, _room = self.run_scenario(ai=False, llm=False)
        for kind in ("decision", "a_paused", "made_up"):
            with self.assertRaises(ValueError):
                hub.note(kind)

    def test_consumers_only_read_catalog_kinds(self) -> None:
        page = (ROOT / "rpi5" / "dashboard" / "static" / "index.html").read_text(encoding="utf-8")
        report = (ROOT / "scripts" / "rpi5" / "report.py").read_text(encoding="utf-8")
        export = (ROOT / "src" / "train" / "export.py").read_text(encoding="utf-8")
        used = set(re.findall(r'case "([a-z_]+)"', page))
        used |= set(re.findall(r'kind == "([a-z_]+)"', report))
        used |= set(re.findall(r'"kind"\) != "([a-z_]+)"', export))
        self.assertTrue(used)
        self.assertLessEqual(used, set(EVENT_FIELDS))


if __name__ == "__main__":
    unittest.main()
