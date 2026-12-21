# Evaluation plan skeleton

No experiment, dataset generation, model training, or inference is performed in the repository-bootstrap phase.

Future conditions must use the same scenario, Command sequence, timing distribution, Small LLM, Raspberry Pi, repetition count, and metrics.

| Condition | Pipeline |
|---|---|
| A | Raw Interaction -> Small LLM -> action |
| B | text summary -> Small LLM -> action |
| C | Rule only -> action |
| D | Rule/Tiny AI filter -> structured Hold -> same Small LLM |
| E | Tiny AI only -> decision |

Planned metrics include decision correctness, repeat-episode recall, false pause rate, LOCAL-conflicting actions, nonexistent actions, Hold choice agreement, early-warning lead time, LLM calls, input tokens, latency, compute, power, and network volume.

Hard negatives must include one reversal followed by stability, different Sources with the same target, same-Source toggles, long intervals, one post-LOCAL reversal followed by stability, non-repeating A/B/C Sources, and mid-episode context stabilization.
