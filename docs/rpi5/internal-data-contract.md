# Pi internal data contract v0.1 — the minimum structure for the demo

Design of 2026-10-09. It defines **how records inside the Pi are kept apart**; it does not approve the ESP32 ↔ Pi
transport, the storage engine or a model. The "not implemented" notes describe that day; decisions, Safety Gate records,
Hold handling and operator markers were implemented afterwards (see [src/](../../src/README.md) and
[normalized-schema.md](normalized-schema.md)).

## Why start from the input schema

The same Matter interaction can arrive several times through MQTT QoS 1 resending and the USB comparison.
`device_id + boot_id + seq` is the **key of an interaction candidate**; the `receipt_id` of every reception is the **key of
the raw reception record**. Merging the two would lose the evidence for duplicates, conflicts and gaps. A well-formed CASE
field in the device JSON does not mean that the authenticated source hook actually succeeded.

| Stage | Keys and fields | Implementation then | Interpretation to avoid |
|---|---|---|---|
| Raw reception `RawTraceReceipt` | `receipt_id` (UUID), `received_at_utc` (with time zone), `transport` (`mqtt`/`usb`/`mock`), raw `payload` bytes | memory types and SQLite storage first in `src/trace/recorder/sqlite_store.py` | received = valid trace |
| Format and sequence result `TraceAssessment` | refers to `receipt_id`; `validity`, `rejection_code`, `device_id/boot_id/seq`, `sequence_status`, number of open gaps | pure functions and a separate check record in SQLite; no real reception adapter yet | `valid` = CASE authenticated; seq before the first observation = missing |
| Interaction Trace | 11 common required fields + the proposed ESP32 `trace/1` extension | `src/trace/ingest/esp_trace.py` checks the format only | device-supplied `source_token` = identity of automation routine A/B |
| Decision and safety record | refers to `receipt_id` and episode; source of rule/AI inputs, risk/confidence, Go/No-Go/Hold, reason, A pause requested and applied | not yet | a decision overwriting the raw payload; blocking the current Matter command |
| Hold request and answer | refers to request/episode/decision; structured trace evidence, allowed choices, monotonic deadline, **applicability** of an answer, a timeout or a late answer | pure types and checks in `src/agent/contracts.py`; calling the model and applying actions not yet | free commands from the LLM; applying a late answer after a No-Go |
| Operator markers | scene separation, manual release of the A pause and so on, kept separately | not yet | deleting raw data, or a scene reset releasing the pause automatically |

`TraceAssessment.source_evidence` is always `device_claim_only` at this stage. The Pi can check that token, Fabric and
peer node ID in the received JSON agree with each other, but that they come from the authenticated CASE peer of the
ESP-Matter callback must be shown by the ESP32's source hook and the P0 comparison **A→B→A × 30, 0 misattributed, 0
records missing**. Groupcast and LOCAL are not merged into CASE unicast. Even if the source registry later shows names A
and B, no general identity of a controller node with an internal routine is claimed.

## Order and time

- The UTC `timestamp` is the time sent by the device, `received_at_utc` the Pi's receive time, `mono_ms` the device's
  monotonic time since boot. The three are never merged into one field.
- The same payload for `(device_id, boot_id, seq)` is a `duplicate`, different content a `conflict`. Raw receipts from
  different transports are each kept.
- Numbers before the first seen seq were not observed and are not called missing. Later gaps may shrink by late fill.
  A new boot ID is a reboot **candidate**, not proof of a physical reboot.
- The memory tracker stays for pure tests. The SQLite recorder stores the raw data first and recovers unevaluated
  receptions at restart. Disconnection, buffer overflow, a separate quarantine and retention are later items, as are the
  location, permissions and disk policy of the operating database.

## Principles for decisions and Hold

- Inputs of the gate and the Tiny AI are the `Source + Command + State + Timing` of real interactions and their quality
  flags. The automations' hidden lux, pressure and occupancy conditions and future labels are left out. `risk/confidence`
  stay `null` until real inference exists, and a rule-only result is never shown as a Tiny AI result.
- Go and No-Go make no LLM call. No-Go lets the current Matter command be carried out as the standard defines and then,
  when the safety gate approves, pauses **only the next command generation of the linked A**. B is never stopped.
- The **recommendation D3/D6 of demo v1.1 (team confirmation box left empty)** allows only `wait`, `notify` and `ignore`
  in Hold requests. The baseline's largest vocabulary also has `pause`, which the demo subset leaves out. A 2.5 s timeout
  is `wait`; an answer arriving after a No-Go or a scene reset is recorded and not applied. `ignore` does not disable the
  rule's later repeat detection either. The pure code only decides whether an answer is applicable and executes nothing.
- A scene reset empties only the decision window and the running episode. Raw receipts, the total of LLM calls, the A
  pause and B stay. The change from B to C is: pressure released → A pause released by hand → A ON confirmed → scene marker.

## Open at the time

The ESP32 `trace/1` extension and MQTT/USB were the v0.2 proposal of [PR #11](https://github.com/jinsan02/gonogo-aihome/pull/11).
Without waiting for review, R1 SQLite records, R2 mock storage boundaries and [R3 source and quality candidates](source-quality-boundary.md)
were built locally, with team feedback to follow. The conflict between the scenario and the earlier contract over where
decisions are made was not fixed before team agreement. The next internal code was R4, the separate A/B automation
skeleton; the real MQTT/USB adapters and the links to source evidence, episodes, decisions and the safety gate were still
open. No Pi storage, Matter, LLM or model had been run.
