# R3 source and record quality boundary v0.1

Basis of the Pi's internal classification code on 2026-10-09. It neither lowers the source attribution goal of the
baseline nor replaces the P0 test on the hardware. On top of the R1/R2 storage boundary it only separates **what is a
recorded fact and what is still the device's claim**.

## Inputs and responsibilities

- `raw_receipts` is the raw reception, `receipt_assessments` the format and sequence quality, `interaction_traces` the
  normalised fields of the first valid reception.
- `source_bindings` holds **CASE Fabric context + peer node ID ↔ controller A/B candidates registered directly by the
  operator**. The R3 API allows only `pending` registrations. A stays the occupancy ON automation, linked; B the sleep OFF
  automation, external or unlinked. The registry does not prove the individual routine behind a controller.
- At this stage `source_evidence=device_claim_only`. A well-formed `CASE` JSON matching the registry, or a database value
  `evidence_status=p0_verified`, does not by itself confirm a real authenticated CASE source, and the code never promotes
  that value automatically.
- R3 never merges `LOCAL`, `GROUP` and `CASE`. At this stage `LOCAL` too is a physical input claimed by the device. A
  groupcast is never attached to an individual controller A/B candidate.

## Quality and source table

| Reception | Quality | Source candidate shown | Basis for an automatic pause of A |
|---|---|---|---|
| raw stored, not yet checked | `pending` | none | no |
| format error | `invalid` | none | no |
| same seq, same content received again | `duplicate` | none; the first interaction is kept separately | no |
| same seq, different content | `conflict` | none; the source of the existing interaction is not copied to this reception | no |
| first reception, reboot candidate, gap, late fill, reversed order, clock not synchronised | `history_only` | only the registered candidate for an exact CASE Fabric + peer | no |
| `in_order`, no open gap, clock synchronised | `contiguous_claim` | only the registered candidate for an exact CASE Fabric + peer | **not yet**; quality is not proof of authentication |

`candidate_alias=A/B` is a candidate for explanation, not a confirmed source label. Quality and authentication are
independent axes. In R3 `automatic_pause_eligible` is always `false`, and uncertain receptions are never given an arbitrary
Go/No-Go/Hold. The later gate must require the real source hook, P0 evidence and the safety conditions. The current Matter
command is never blocked.

## Code boundaries and later checks

`src/trace/source_review.py` holds the pure classification functions; `src/trace/recorder/sqlite_store.py` is the storage
adapter that reads assessments and the candidate registry from the database and records `pending` candidates. Reception and
storage (R1/R2), source quality (R3) and policy (R6) are kept apart. Mock examples and a temporary SQLite database test
CASE/LOCAL/GROUP, exact Fabric + peer matches, duplicates, conflicts, gaps, unsynchronised clocks and restarts. At the time
of writing the real ESP32/Pi link, the authenticated CASE hook and the P0 test **A→B→A × 30, 0 misattributed, 0 missing**
had not been run (they passed on 10 October: `EXP-2026-10-10-pi-p0-01`). Feedback on PR #11/#12 updates the wire and
database mapping.
