"""R7 offline tests: Hold-only LLM path with scripted mock backends."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from agent import (  # noqa: E402
    HoldRequest,
    HoldResolutionStatus,
    HoldService,
    InteractionEvidence,
    LlamaServerBackend,
    build_messages,
    parse_answer,
)
from agent.prompt import reference_answer  # noqa: E402
from gate import DEMO_HOLD_ACTIONS, HoldAction  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.llm import DeferredSpawn, ScriptedLlmBackend, run_now  # noqa: E402


def make_request(clock: VirtualClock, episode=None) -> HoldRequest:
    evidence = (
        InteractionEvidence(uuid4(), "CASE", "case:3A9F0C21B7D45E10:000000000000A001", "ON", False, True, 1.5),
        InteractionEvidence(uuid4(), "CASE", "case:7C11D0E4A2B39F05:000000000000B001", "OFF", True, False, 38.5),
    )
    now = clock()
    return HoldRequest(
        request_id=uuid4(), episode_id=episode or uuid4(), decision_id=uuid4(),
        evidence=evidence, allowed_actions=DEMO_HOLD_ACTIONS,
        created_mono_s=now, deadline_mono_s=now + 2.5, demo_scope=True,
    )


class PromptTests(unittest.TestCase):
    def test_prompt_carries_only_device_facts(self) -> None:
        clock = VirtualClock()
        messages = build_messages(make_request(clock))
        text = messages[1]["content"]
        self.assertEqual(text, "Facts: reversals_between_S1_S2=1, gap_s=38.5, "
                               "person_input_before=no.")
        for hidden in ("lux", "pressure", "occupancy", "sleep", "Routine", "case:", "A001",
                       "repeat_risk"):
            self.assertNotIn(hidden, text)  # no sensor state, Controller identity, or Tiny AI
        self.assertIn("Examples:", messages[0]["content"])  # the 2 examples carry the accuracy
        self.assertLess(len(messages[0]["content"]) + len(text), 700)  # ~175 tokens

    def test_reference_answer_is_hold_spec_v2(self) -> None:
        clock = VirtualClock()
        self.assertEqual(reference_answer(make_request(clock)), ("one_change", "wait"))
        a, b = "case:A", "case:B"
        evidence = (InteractionEvidence(uuid4(), "LOCAL", "local:button0", "OFF", True, False, 0.0),
                    InteractionEvidence(uuid4(), "CASE", a, "ON", False, True, 1.5),
                    InteractionEvidence(uuid4(), "CASE", b, "OFF", True, False, 40.0),
                    InteractionEvidence(uuid4(), "CASE", a, "ON", False, True, 30.0))
        request = HoldRequest(uuid4(), uuid4(), uuid4(), evidence, DEMO_HOLD_ACTIONS, 1.0, 3.5,
                              demo_scope=True)
        self.assertEqual(reference_answer(request), ("back_and_forth", "notify"))

    def test_parse_answer_tolerates_wrapping_but_not_garbage(self) -> None:
        self.assertEqual(parse_answer('```json\n{"pattern":"one_change","action":"Wait"}\n```')[0], "wait")
        # The old {"action", "reason"} form would put model free text on screen: rejected.
        self.assertIsNone(parse_answer('{"action": "wait", "reason": "model free text"}'))
        action, reason = parse_answer('{"pattern": "one_change", "action": "wait"}')
        self.assertEqual(action, "wait")
        self.assertIn("긴 간격", reason)  # fixed Korean text, never model free text
        self.assertIsNone(parse_answer('{"pattern": "made_up", "action": "wait"}'))
        self.assertIsNone(parse_answer("pause the light"))
        self.assertIsNone(parse_answer('{"action": 3, "reason": "x"}'))

    def test_llama_backend_is_loopback_only_and_schema_constrained(self) -> None:
        with self.assertRaises(ValueError):
            LlamaServerBackend("http://192.168.0.10:8080")
        body = LlamaServerBackend().build_body(make_request(VirtualClock()))
        schema = body["response_format"]["schema"]
        self.assertEqual(schema["properties"]["action"]["enum"], ["wait", "notify", "ignore"])
        self.assertEqual(schema["required"], ["pattern", "action"])
        self.assertEqual(body["temperature"], 0)
        self.assertLessEqual(body["max_tokens"], 32)


class HoldServiceTests(unittest.TestCase):
    def test_answer_within_deadline_is_accepted(self) -> None:
        clock = VirtualClock(40.0)
        service = HoldService(ScriptedLlmBackend(clock, delay_s=0.9), clock=clock, spawn=run_now)
        request = make_request(clock)
        service.submit(request)
        result = service.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
        self.assertEqual((result.status, result.action), (HoldResolutionStatus.ACCEPTED, HoldAction.WAIT))
        self.assertEqual((service.calls_total, service.calls_scene), (1, 1))

    def test_pending_does_not_block_and_timeout_defaults_to_wait(self) -> None:
        clock = VirtualClock(40.0)
        spawn = DeferredSpawn()
        service = HoldService(ScriptedLlmBackend(clock, delay_s=3.0), clock=clock, spawn=spawn)
        request = make_request(clock)
        service.submit(request)
        pending = service.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
        self.assertEqual(pending.status, HoldResolutionStatus.PENDING)
        clock.advance(2.6)
        timeout = service.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
        self.assertEqual((timeout.status, timeout.action), (HoldResolutionStatus.TIMEOUT, HoldAction.WAIT))
        spawn.run_all()  # the answer arrives after the deadline
        again = service.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
        self.assertEqual(again.status, HoldResolutionStatus.TIMEOUT)
        self.assertIsNotNone(service.record(request.request_id).late_response)

    def test_rule_no_go_supersedes_a_pending_hold(self) -> None:
        clock = VirtualClock(40.0)
        spawn = DeferredSpawn()
        service = HoldService(ScriptedLlmBackend(clock), clock=clock, spawn=spawn)
        request = make_request(clock)
        service.submit(request)
        clock.advance(1.5)
        result = service.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=True)
        self.assertEqual(result.status, HoldResolutionStatus.SUPERSEDED_BY_NO_GO)
        self.assertIsNone(result.action)

    def test_scene_reset_makes_the_answer_stale(self) -> None:
        clock = VirtualClock(40.0)
        service = HoldService(ScriptedLlmBackend(clock), clock=clock, spawn=run_now)
        request = make_request(clock)
        service.submit(request)
        service.new_scene()
        result = service.poll(request.request_id, current_episode_id=uuid4(), rule_no_go=False)
        self.assertEqual(result.status, HoldResolutionStatus.STALE)
        self.assertEqual((service.calls_total, service.calls_scene), (1, 0))

    def test_disallowed_or_malformed_answers_become_wait(self) -> None:
        for answer in ('{"pattern": "one_change", "action": "pause"}', "I think wait", '{"pattern": "", "action": "wait"}'):
            with self.subTest(answer=answer):
                clock = VirtualClock(40.0)
                service = HoldService(ScriptedLlmBackend(clock, answer), clock=clock, spawn=run_now)
                request = make_request(clock)
                service.submit(request)
                result = service.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
                self.assertEqual((result.status, result.action), (HoldResolutionStatus.INVALID, HoldAction.WAIT))

    def test_backend_failure_and_disabled_llm_fall_back_to_wait(self) -> None:
        clock = VirtualClock(40.0)
        failing = HoldService(ScriptedLlmBackend(clock, fail=True), clock=clock, spawn=run_now)
        request = make_request(clock)
        failing.submit(request)
        result = failing.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
        self.assertEqual(result.action, HoldAction.WAIT)
        disabled = HoldService(None, clock=clock)
        request = make_request(clock)
        record = disabled.submit(request)
        self.assertEqual(record.error, "llm_disabled")
        self.assertEqual(disabled.calls_total, 0)
        result = disabled.poll(request.request_id, current_episode_id=request.episode_id, rule_no_go=False)
        self.assertEqual(result.action, HoldAction.WAIT)


if __name__ == "__main__":
    unittest.main()
