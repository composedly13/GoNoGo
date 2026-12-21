"""Prompt and answer parsing for the Hold-only Small LLM.

Hold spec v2 (2026-10-09, docs/rpi5/sllm-selection.md). The expected answer
depends on one hub-computed fact:

    reversals_between_S1_S2 >= 2  -> back_and_forth -> notify
    otherwise                     -> one_change     -> wait

v1 also had ``undoes_person -> notify``. The Rule Gate only opens a Hold
after two CASE commands following any LOCAL input, so the earlier automation
had always undone the person. That pattern was then true for every
Hold with a LOCAL input and contradicted scene C (expected ``wait``).

Laptop measurements with LFM2.5-1.2B-Instruct Q4_K_M, 33 balanced synthetic
cases:

* Without examples the model answered ``wait`` every time (accuracy 0.55-0.58
  at 117-183 tokens).
* Two short examples gave 1.00 at about 175 tokens.
* Prompt length raises latency (the hybrid model re-reads the whole prompt
  on every call), not accuracy, so the prompt stays at facts plus two examples.
* Tiny AI numbers in the prompt changed no answer, so they are not sent.

The model never writes free text: the screen shows a fixed Korean sentence
for the pattern. Anything else is rejected by ``resolve_hold`` -> ``wait``.
"""

from __future__ import annotations

import hashlib
import json

from trace.interaction import resolve_direction

from .contracts import HoldRequest, InteractionEvidence

HOLD_SPEC_VERSION = "hold-spec-v2"
PROMPT_VERSION = "hold-prompt-v2"

SYSTEM_PROMPT = (
    "Smart-home hub helper. S1 and S2 are two independent automations on one light; "
    "LOCAL is a person. Classify the pattern, then choose the action it implies: "
    "one_change (only one reversal between S1 and S2) -> wait; "
    "back_and_forth (two or more reversals) -> notify. Reply JSON only."
    "\nExamples:"
    '\nFacts: reversals_between_S1_S2=1 -> {"pattern":"one_change","action":"wait"}'
    '\nFacts: reversals_between_S1_S2=2 -> {"pattern":"back_and_forth","action":"notify"}'
)

PATTERNS = ("one_change", "back_and_forth")
PATTERN_ACTION = {"one_change": "wait", "back_and_forth": "notify"}
# Describes the observed pattern only, never the action, so the sentence stays
# true whichever allowed action the model picks (wait / notify / ignore).
PATTERN_REASON_KO = {
    "one_change": "긴 간격 뒤 한 번 반대로 바뀌었습니다.",
    "back_and_forth": "두 자동화가 서로 되돌리는 반복으로 보입니다.",
}
ACTION_ORDER = ("wait", "notify", "ignore", "pause")


def answer_schema(request: HoldRequest) -> dict:
    allowed = [a for a in ACTION_ORDER if a in {x.value for x in request.allowed_actions}]
    return {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "enum": list(PATTERNS)},
            "action": {"type": "string", "enum": allowed},
        },
        "required": ["pattern", "action"],
        "additionalProperties": False,
    }


def prompt_fingerprint() -> str:
    """Short hash of the prompt text and pattern set, stored with bench results."""

    text = json.dumps([PROMPT_VERSION, SYSTEM_PROMPT, PATTERNS], ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def _direction(item: InteractionEvidence) -> str:
    return resolve_direction(item.command_kind, item.post_state)


def evidence_facts(request: HoldRequest) -> dict[str, object]:
    """Device-level facts the hub computes so a small model need not count."""

    reversals = 0
    previous = None
    for item in request.evidence:
        if item.source_class == "LOCAL":
            previous = None  # a person's input starts a new comparison
            continue
        if item.source_class != "CASE" or item.pre_state == item.post_state:
            continue
        if previous is not None and previous.source_token != item.source_token \
                and _direction(previous) != _direction(item):
            reversals += 1
        previous = item
    return {
        "reversals_between_S1_S2": reversals,
        "gap_s": round(request.evidence[-1].delta_t_s, 1),
        "person_input_before": "yes" if any(e.source_class == "LOCAL" for e in request.evidence) else "no",
    }


def reference_answer(request: HoldRequest) -> tuple[str, str]:
    """Spec v2 expected (pattern, action): the bench's answer key and the Rule-only baseline."""

    pattern = "back_and_forth" if evidence_facts(request)["reversals_between_S1_S2"] >= 2 \
        else "one_change"
    return pattern, PATTERN_ACTION[pattern]


def build_messages(request: HoldRequest) -> list[dict[str, str]]:
    facts = ", ".join(f"{k}={v}" for k, v in evidence_facts(request).items())
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"Facts: {facts}."},
    ]


def parse_answer(text: str) -> tuple[str, str] | None:
    """Return (action, reason) from a ``{"pattern", "action"}`` answer, or None.

    The reason is always the fixed Korean sentence for the pattern; model
    free text is never shown, so an answer without a known pattern is malformed.
    """

    if not isinstance(text, str) or len(text) > 2000:
        return None
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        document = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(document, dict):
        return None
    action = document.get("action")
    if not isinstance(action, str):
        return None
    pattern = document.get("pattern")
    reason = PATTERN_REASON_KO.get(pattern) if isinstance(pattern, str) else None
    if reason is None:
        return None
    return action.strip().lower(), reason
