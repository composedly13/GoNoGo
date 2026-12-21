"""Hold-only contract tests; no LLM, model, hardware, or network calls."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent import (  # noqa: E402
    HoldRequest,
    HoldResolutionStatus,
    HoldResponse,
    InteractionEvidence,
    resolve_hold,
)
from gate.decisions import HoldAction  # noqa: E402

REQUEST = UUID("00000000-0000-4000-8000-000000000011")
EPISODE = UUID("00000000-0000-4000-8000-000000000012")
DECISION = UUID("00000000-0000-4000-8000-000000000013")
OTHER = UUID("00000000-0000-4000-8000-000000000014")
RECEIPT = UUID("00000000-0000-4000-8000-000000000015")


def request(*, allowed=None, demo=True):
    fact = InteractionEvidence(
        RECEIPT, "CASE", "case:3A9F0C21B7D45E10:000000000000A001", "OFF", True, False, 38.5
    )
    return HoldRequest(
        REQUEST,
        EPISODE,
        DECISION,
        (fact,),
        frozenset(allowed or {HoldAction.WAIT, HoldAction.NOTIFY, HoldAction.IGNORE}),
        100.0,
        102.5,
        demo_scope=demo,
    )


def answer(action: str, *, episode=EPISODE, received=101.0, reason="잠시 지켜봅니다"):
    return HoldResponse(REQUEST, episode, action, reason, received)


def resolve(req, response=None, *, now=101.0, episode=EPISODE, no_go=False):
    return resolve_hold(
        req,
        response,
        current_episode_id=episode,
        now_mono_s=now,
        rule_no_go=no_go,
    )


class HoldContractTests(unittest.TestCase):
    def test_demo_choices_are_limited_and_filtered(self) -> None:
        with self.assertRaises(ValueError):
            request(allowed={HoldAction.WAIT, HoldAction.PAUSE})
        with self.assertRaises(ValueError):
            request(allowed={HoldAction.NOTIFY})
        selected = request(allowed={HoldAction.WAIT, HoldAction.NOTIFY})
        self.assertEqual(resolve(selected, answer("notify")).action, HoldAction.NOTIFY)
        invalid = resolve(selected, answer("ignore"))
        self.assertEqual((invalid.status, invalid.action), (HoldResolutionStatus.INVALID, HoldAction.WAIT))

    def test_three_scenario_answers_do_not_prevent_later_rule_no_go(self) -> None:
        req = request()
        for choice in ("wait", "notify", "ignore"):
            with self.subTest(choice=choice):
                accepted = resolve(req, answer(choice))
                self.assertEqual(accepted.status, HoldResolutionStatus.ACCEPTED)
                self.assertEqual(accepted.action, choice)
                overridden = resolve(req, answer(choice), now=101.1, no_go=True)
                self.assertEqual(overridden.status, HoldResolutionStatus.SUPERSEDED_BY_NO_GO)
                self.assertIsNone(overridden.action)

    def test_pending_timeout_late_and_stale_responses(self) -> None:
        req = request()
        self.assertEqual(resolve(req).status, HoldResolutionStatus.PENDING)
        expired = resolve(req, now=102.5)
        self.assertEqual((expired.status, expired.action), (HoldResolutionStatus.TIMEOUT, HoldAction.WAIT))
        self.assertEqual(resolve(req, answer("wait", received=103.0), now=103.0).status, HoldResolutionStatus.TIMEOUT)
        self.assertEqual(resolve(req, answer("wait"), episode=OTHER).status, HoldResolutionStatus.STALE)
        self.assertEqual(resolve(req, answer("wait", episode=OTHER)).status, HoldResolutionStatus.STALE)

    def test_bad_response_falls_back_to_wait_without_action_execution(self) -> None:
        req = request()
        for response in (
            answer("pause"),
            answer("notify", reason=""),
            answer("wait", reason="a\nb"),
            answer("wait", received="bad"),
        ):
            with self.subTest(response=response):
                result = resolve(req, response)
                self.assertEqual((result.status, result.action), (HoldResolutionStatus.INVALID, HoldAction.WAIT))

    def test_evidence_is_endpoint_only_and_requires_structured_fields(self) -> None:
        with self.assertRaises(ValueError):
            InteractionEvidence(RECEIPT, "CASE", "case:x", "ON", False, True, -1)
        with self.assertRaises(ValueError):
            HoldRequest(REQUEST, EPISODE, DECISION, (), frozenset({HoldAction.WAIT}), 100, 102.5)


if __name__ == "__main__":
    unittest.main()
