# ADR 0001: Preserve system boundaries in the repository

- Status: accepted for skeleton phase
- Date: 2026-09-29
- Category: A, submitted-proposal refinement

## Decision

Keep Matter transport, Interaction Trace, safety Gate, Tiny AI inference, training, Hold agent, and evaluation in separate top-level `src` packages.

## Rationale

The project must prove Source Attribution before adding AI. Separate boundaries make it difficult to hide a missing Source signal behind model or policy logic and make Rule/Markov/Logistic/Tiny-AI comparisons reproducible.

## Consequences

- Matter adapters do not make policy decisions.
- Trace capture does not train models.
- Tiny AI inference does not call the Small LLM.
- The agent accepts Hold cases only.
- The Safety Gate remains testable without hardware or model dependencies.
