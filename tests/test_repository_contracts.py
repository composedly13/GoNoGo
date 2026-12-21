from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from gate.decisions import Decision, HoldAction  # noqa: E402
from trace.schema import COMMAND_KINDS, REQUIRED_FIELDS, SOURCE_CLASSES  # noqa: E402


class DecisionContractTests(unittest.TestCase):
    def test_decision_labels_are_stable(self) -> None:
        self.assertEqual([item.value for item in Decision], ["Go", "No-Go", "Hold"])

    def test_hold_action_vocabulary_is_bounded(self) -> None:
        self.assertEqual(
            {item.value for item in HoldAction},
            {"ignore", "wait", "pause", "notify"},
        )


class TraceContractTests(unittest.TestCase):
    def test_json_schema_matches_python_contract(self) -> None:
        schema_path = ROOT / "configs" / "interaction_trace.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        self.assertEqual(tuple(schema["required"]), REQUIRED_FIELDS)
        self.assertEqual(tuple(schema["properties"]["source_class"]["enum"]), SOURCE_CLASSES)
        self.assertEqual(tuple(schema["properties"]["command_kind"]["enum"]), COMMAND_KINDS)


class SafetyPolicyTests(unittest.TestCase):
    def test_current_command_is_never_blocked(self) -> None:
        policy_path = ROOT / "configs" / "safety_policy.example.json"
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        automatic_pause = policy["automatic_pause"]
        self.assertIs(automatic_pause["current_matter_command_is_always_processed"], True)
        self.assertEqual(
            automatic_pause["pause_scope"],
            "linked_automation_next_command_generation",
        )

    def test_high_risk_devices_are_not_pause_eligible(self) -> None:
        policy_path = ROOT / "configs" / "safety_policy.example.json"
        policy = json.loads(policy_path.read_text(encoding="utf-8"))
        automatic_pause = policy["automatic_pause"]
        eligible = set(automatic_pause["eligible_device_classes"])
        prohibited = set(automatic_pause["prohibited_device_classes"])
        self.assertFalse(eligible & prohibited)
        self.assertIn("door_lock", prohibited)
        self.assertIn("gas_valve", prohibited)


if __name__ == "__main__":
    unittest.main()
