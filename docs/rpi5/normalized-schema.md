# Data flow across the three parts and the normalised schema v0.1

The executable definition is [`configs/rpi5/internal-schema-v0.1.sql`](../../configs/rpi5/internal-schema-v0.1.sql), used by
the Pi recorder. The first design had 12 tables; `feature_vectors`, which stores the online features, brings it to
**13**. Records of real traces and decisions are in [experiments/registry.csv](../../experiments/registry.csv). The
diagram and the "not implemented" notes below are the design of 10 October and do not describe the final state.

Contract terms of the ESP32 and Nordic sides (Matter Interaction Trace, CASE, Fabric, peer node ID, LOCAL, GROUP,
`device_id`, `boot_id`, `seq`, `mono_ms`, `p_repeat`, `confidence`, `infer_us`) and the decision names Go/No-Go/Hold are
used as they are. `snake_case` names are the real table names, kept for comparison with the code.

## 1. Responsibilities of the three parts

| Part | Boundary | What it sends or receives | Where it is stored |
|---|---|---|---|
| **ESP32-S3** | carries out the current Matter command; observes CASE/LOCAL/GROUP sources, state and time | Matter Interaction Traces and transfer quality identifiers; sources must come from the real authentication path and the device never labels A or B | sent by the ESP32 → raw data and check results kept on the Pi |
| **Raspberry Pi 5** | separate controllers A/B, automations, reception and records, source registrations, Go/No-Go/Hold, safety checks, the Hold-only small LLM, pausing A's next command generation | validates ESP32 traces and decides; sends feature vectors to the Nordic board and receives numbers | **all tables below are on the Pi**; raw data, decisions and outcomes kept apart |
| **nRF54LM20B** | Tiny AI inference only; no policy, no Matter commands | Pi feature vector in → `p_repeat`, `confidence`, `infer_us`, engine and model identification out | results kept in the Pi's `inference_results`; no Pi decision tables on the Nordic board |

## 2. Requirements split into records

| Requirement of the proposal and demo | Boundary between parts | Why it is kept apart |
|---|---|---|
| Source + Command + State + Timing seen by the Matter device; zero records missing | ESP32 Matter Interaction Trace → Pi raw reception, interactions and check results | MQTT resending, the USB comparison and bad content never overwrite one record |
| Fabric + authenticated CASE peer node ID; LOCAL and GROUP separate | ESP32 source observation → Pi source registrations | well-formed values are not confused with real authenticated source evidence; controller ≠ internal routine |
| Tiny AI repeat risk and `confidence` | Pi feature vector → Nordic `p_repeat`, `confidence` → Pi decision | inference numbers kept apart from the Go/No-Go/Hold policy; without inference no result is made up |
| A restricted small LLM only for Hold | the Pi creates the allowed choices, deadline and evidence and checks the answer again | the allowed list at request time is kept apart from later answers and timeouts |
| No-Go never blocks the current Matter command and pauses only A's next command generation | Pi decision → Pi automation A | decision, pause request, actual application and manual release are separate records |
| Scene changes A/B/C and raw data preserved | Pi scenes and operator actions | demo scenes A/B/C are not controllers A/B, and a scene marker never deletes raw data |

## 3. Normalised result — tables by part

The tables are grouped by the **part that creates or relates to them**; all of them live on the Pi. Key names such as
`receipt_id` match the code contracts. **The SQL file defines the exact column names, order and types**, and
`tests/test_internal_schema.py` checks the names and order of every column of the 12 original tables. Before team review it
was not a final operating database specification.

| Related part | Name (table) | Primary key | Content and role |
|---|---|---|---|
| **ESP32 → Pi** | raw reception (`raw_receipts`) | `receipt_id` | time, transport and raw bytes of one reception; duplicates and errors kept |
| **ESP32 → Pi** | interaction record (`interaction_traces`) | `interaction_id` | a valid Matter Interaction Trace; `(device_id,boot_id,seq)` is unique |
| **ESP32 → Pi** | reception check (`receipt_assessments`) | `receipt_id` | format and sequence checks computed by the Pi; source trust starts as `device_claim_only` |
| **Pi** | source registration (`source_bindings`) | `binding_id` | Fabric + CASE peer node ID ↔ registered controller A/B managed directly; needs the real P0 check |
| **Pi** | episode (`episodes`) | `episode_id` | decision episode and demo scene A/B/C; a different name space from controllers A/B |
| **Pi** | decision (`gate_decisions`) | `decision_id` | Go/No-Go/Hold, policy version, references to the interaction and inference result |
| **Pi** | Hold request (`hold_requests`) | `request_id` | creation time, deadline and decision of a Hold request |
| **Pi** | allowed Hold actions (`hold_allowed_actions`) | `(request_id,action)` | actions allowed after the safety check; no pause in the demo Hold |
| **Pi** | Hold answer (`hold_responses`) | `response_id` | small LLM answer, error, timeout, late answer and whether it was applied |
| **Pi** | automation adjustment (`automation_actions`) | `action_id` | pause of **A's next command generation only**: requested, applied, released |
| **Pi** | operator markers (`operation_markers`) | `marker_id` | scene separation, manual release of the A pause |
| **Pi** | online features (`feature_vectors`, schema v2) | `interaction_id` | the 68 bytes the hub built at decision time and the oldest record that influenced them; the training export uses them as they are (no recomputation); added automatically when an older v1 database is opened |
| **Nordic → Pi** | inference result (`inference_results`) | `inference_id` | `p_repeat`, `confidence`, `infer_us`, engine and model ID from the nRF; Pi fallback inference recorded with its own source |

Storage of `inference_results.model_id`: for the nRF engines (`nrf_neuton`, `nrf_axon`) the u32 `*_model_id` of the INFO
frame (contract 3.2) is stored as **`0x` + 8 upper-case hex digits** (for example `0x0000F00D`), enforced by a CHECK.
`pi_fallback` uses its own identifier and is exempt. `p_repeat` and `confidence` are checked to lie in 0–1 and stored as
`p_q/255` and `c_q/255`. (After the Nordic side's review in PR #12.)

Raw bytes and `source_token` are the exception kept as they are for later comparison. Otherwise no value is copied into
several rows: reception, interaction, inference, decision, Hold and operator actions are separate. Inference scores are
not written again into the decision table but linked by key. Retention and the setup on the device were to be decided
after measurements on the Pi and approval of the contracts.

## 4. Flow across the three parts

```mermaid
flowchart LR
    subgraph ESP["ESP32-S3"]
        E["Matter Interaction Trace<br/>CASE · Fabric · Peer Node ID<br/>LOCAL · GROUP · device_id · boot_id · seq"]
    end
    subgraph PI["Raspberry Pi 5 · all tables"]
        R["raw reception<br/>raw_receipts"] --> V["interactions and checks<br/>interaction_traces · receipt_assessments"]
        B["source registrations<br/>source_bindings"] --> D["Go/No-Go/Hold<br/>gate_decisions"]
        V --> F["feature vector"]
        V --> D
        I["inference results<br/>inference_results"] --> D
        D --> H["Hold request, allowed actions, answer<br/>hold_requests · hold_allowed_actions · hold_responses"]
        D --> A["pause of A's next command<br/>automation_actions"]
        O["scenes and operator actions<br/>episodes · operation_markers"] --> D
    end
    subgraph NRF["nRF54LM20B"]
        N["Tiny AI<br/>p_repeat · confidence · infer_us"]
    end
    E -->|"trace"| R
    F -->|"feature vector"| N
    N -->|"numbers"| I
```

## 5. Safety boundaries and open items (as of 10 October)

The order is `ESP32 trace received → Pi stores and checks the raw data → source evidence checked → Nordic inference if
needed → Pi decision → Hold or pause of A's next generation`. **Raw data stored first, format and sequence evaluation, the
mock reception boundary and source candidates were implemented locally**; real ESP32 reception, the Pi operating
database, the inference link and running decisions were not yet. Passing the format check is not a successful CASE
authentication. The P0 state in `source_bindings` is not proven by the table value alone; it needs the ESP32's real
authentication path and the A→B→A × 30 evidence with zero misattribution and zero loss.

The `received_mono_s` of a Hold answer must be **the Pi's time of reception**, not a time made by the small LLM.
`request_id` and `episode_id` are managed by the Pi. The model outputs only an allowed action and a short reason, shown as
text; whether it was applied is recorded after the Pi checks it. The base contract has `pause`, but the recommended demo
v1.1 Hold choices leave it out; a pause is handled only on the safety path of a rule No-Go.

Relations across tables — decision and inference about the same target, a request only for a real Hold, registered CASE
identity matching the P0 evidence, the wait choice included — are not all guaranteed by the table definitions; the Pi
decision code checks them. R3 only marks source candidates and grants no automatic pause. An unknown source or
conflicting content is never a reason for an automatic pause. Measurements, A/B sources and small LLM answers are never
made up.
