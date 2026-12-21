# Project glossary

| Term | Fixed meaning |
|---|---|
| Matter Interaction | Control interaction combining Command, state, Source, and timing; not a synonym for the formal Matter Event type. |
| Controller A | Occupancy automation, ON direction, linked and pausable. |
| Controller B | Sleep automation, OFF direction, external or unlinked. |
| LOCAL | Physical direct interaction; the clearest short-term priority signal, not proof of true user intent. |
| Go | Low repeat risk; continue with no LLM call. |
| No-Go | High repeat risk with high confidence and satisfied safety conditions; never rejection of the current Matter Command. |
| Hold | Ambiguous at device level; eligible for constrained Small LLM policy choice. |
| Tiny AI | Repeat-risk and confidence estimator. |
| Small LLM | Hold-only chooser among allowed actions. |
| Multi-Admin | Independent Fabrics sharing a Matter device; the MVP topology. |
| Joint Fabric | Shared-Fabric administration direction in Matter 1.6; not the MVP target. |
| Source Attribution | Authenticated Matter actor attribution at Fabric context + CASE Peer Node ID level. |
| Coordinator | Home-side component that pauses linked automations or notifies; not a Matter Command blocker. |
