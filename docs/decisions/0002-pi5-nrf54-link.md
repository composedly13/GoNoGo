# ADR 0002: Link between the Raspberry Pi 5 and the nRF54LM20 DK

- Status: **content agreed between the hub and Nordic sides** (reference reply of the ESP32 side and follow-up PR pending; not verified on the hardware at the time)
- Written: 2026-10-08 · team review
- Category: B (added for the finals experiment)
- Related: [`docs/handoff/pi5-nrf54-contract.md`](../handoff/pi5-nrf54-contract.md) v0.1
- Replies requested by **2026-10-09** (form in section 7)
- Outcome: this proposal became chapter 2 of [`pi5-nrf54-contract.md`](../handoff/pi5-nrf54-contract.md) v1.0, and the Nordic side agreed in a comment. The ESP32 side's reference reply and the follow-up PR with the supplement remained open.

> USB virtual serial, with feature computation and decisions on the Pi and inference on the nRF, is **content agreed between the hub and Nordic sides**. The open hardware items below do not mean that the agreement was verified.

Review and comments checked on 2026-10-09: in [PR #10](https://github.com/jinsan02/gonogo-aihome/pull/10) the Nordic side agreed to the USB link and to computing features and decisions on the Pi with inference on the nRF, and in a [later comment](https://github.com/jinsan02/gonogo-aihome/pull/10#issuecomment-6073941694) to N5, N6 and the whole supplement. The content is therefore marked as agreed. The formal review was **CHANGES_REQUESTED**, and the supplement goes into a follow-up PR (`docs/nrf54-contract-v1.1`). The Windows ASCII diagnostic UART report is summarised in section 2.9 of the contract; the Pi, the binary frames and running the AI were not verified then.

---

## 1. What to decide

1. Whether the Pi 5 and the nRF54 are connected **by wire** or **wirelessly**
2. **How** they exchange data (port, speed, frames)
3. **Where** inference and decisions run

Fixed by the baseline: the nRF54 is the Tiny AI (repeat risk and confidence). If Thread integration is late, the ESP32 is the Matter device and the nRF54 the Tiny AI, shown separately. The link itself was not fixed.

## 2. Proposal

| Item | Proposal |
|---|---|
| Wired or wireless | **wired** |
| Method | **the DK's debugger (J-Link) USB port straight into a Pi USB port**, UART over the USB virtual serial port (VCOM) |
| Frames | chapter 3 of the handoff contract as is (0xA5 header, CRC-16/CCITT-FALSE) |
| Inference | **on the nRF54** (Neuton on the CPU / LiteRT on the Axon NPU) |
| Features | **on the Pi** (`feature_spec = 1`, K=8, N=68) |
| Decisions | **on the Pi** (by rule; the nRF risk is reference, display and comparison) |
| On failure | without an answer within 150 ms the Pi decides with its fallback and the page shows "fallback" |

## 3. Options

| Criterion | **① USB virtual serial (proposed)** | ② BLE NUS (contract v0.1) | ③ nRF54's own USB (CDC) | ④ ESP#1 ↔ nRF direct UART |
|---|---|---|---|---|
| Demo reliability (10 in a row) | ✅ high | ⚠️ affected by a crowded 2.4 GHz venue | ✅ high | ✅ high |
| Latency | a few ms, steady `[to measure]` | tens of ms, variable | a few ms | a few ms |
| Wiring | one cable (also power) | none (separate power) | one cable | three jumper wires + voltage check |
| Conflict with the Pi's BLE | none | shared with Matter commissioning | none | none |
| Nordic firmware | UART send and receive only | BLE service, MTU, reconnection | adds a USB stack | UART send and receive |
| Effect on other parts | none | none | none | **the ESP32 side has to compute features** |
| Closeness to the baseline picture (AI next to the device) | at the hub | at the hub | at the hub | **closest** |
| Appeal in the presentation | average | "wireless AI chip" | average | "AI next to the device" |
| Verdict | **proposed** | extension | no advantage | extension (if time allows) |

**Why ①**
- It helps most with the demo criterion (M5: 10 successful runs in a row per scenario).
- A No-Go must finish before automation A's next ON (1.5 s later); a steady latency makes that easy to keep.
- In the v1.0 setup the DK is already powered over USB; only the other end of the cable moves to the Pi.
- Connecting through the debugger port avoids the nRF54 BLE case (DevZone) where the board "works only with a debugger attached".

## 4. Contract outline (option ①)

### 4.1 Physical link
| Item | Value | State |
|---|---|---|
| Cable | DK debugger USB port ↔ Pi 5 USB port (**no hub in between**) | proposal |
| Power | from the same USB | proposal |
| Device name | udev rule from the DK serial number → `/dev/gonogo-nrf` | proposal |
| Virtual port | of the DK's virtual serial ports, **the one wired to the application UART** | `[to check: Nordic side]` |
| Reset on open | whether opening the port resets the DK | `[to check: Nordic side]` |

### 4.2 Serial settings
| Item | Value | State |
|---|---|---|
| Speed | 115200 bps (1 Mbps considered once stable) | proposal |
| Format | 8N1, no flow control | proposal |
| Logs | **no logs on the protocol port**; debug logs to RTT or another port | proposal |

### 4.3 Frames and messages
Chapter 3 of the handoff contract is used **unchanged**. Example bytes and CRC checks are in `docs/handoff/examples/nrf54-frames.json` and `tests/test_handoff_examples.py`.

| type | Name | Direction | Use |
|---|---|---|---|
| `0x01` / `0x81` | INFER_REQ / INFER_RESP | Pi → nRF / nRF → Pi | 68 features → `p_repeat`, `confidence`, `infer_us`, `model_id` |
| `0x02` / `0x82` | PING / STATUS | both | liveness, inference count, error count |
| `0x03` / `0x83` | GET_INFO / INFO | both | firmware and model IDs |
| `0xEE` | ERROR | nRF → Pi | CRC, version, length, missing model and so on |

**Synchronisation:** the receiver finds `0xA5`, reads the length, and on a CRC error moves on one byte and searches again. `[proposal]`

### 4.4 Start-up (proposal)
1. The Pi opens the port and sends `GET_INFO` → checks the firmware and model IDs in `INFO`
2. `PING` → checks that `feature_spec` in `STATUS` matches the Pi; if not, the AI path is switched off and the fallback decides
3. Then `PING` every 5 s; after 3 missed answers the port is reopened, with the fallback meanwhile

### 4.5 Timing
| Item | Value | State |
|---|---|---|
| Concurrent requests | 1 (the next after an answer or timeout) | contract v0.1 |
| Pi timeout | 150 ms, no retry → fallback | contract v0.1 |
| Late answers | dropped if `req_id` differs or they arrive after the timeout | contract v0.1 |
| Measurement | nRF `infer_us` (inference only), Pi round trip `rtt_ms` | contract v0.1 |
| One nRF inference | target at most 20 ms | `[to measure]` |

### 4.6 Roles
| Task | Runs on |
|---|---|
| Trace reception, features (`feature_spec = 1`) | Pi |
| Repeat risk and confidence | **nRF54** |
| Go / No-Go / Hold, safety gate, pause of automation A | Pi |
| Hold LLM | Pi |
| Fallback (no nRF answer) | Pi (same feature vector) |

### 4.7 Display and records
- The AI line on the page shows `ai_source`: **nRF result** or **fallback**. A fallback value is never shown as an nRF result.
- The recorder stores `model_id`, `ai_source`, `infer_us` and `rtt_ms` with every decision.

### 4.8 Tests (after agreement)
| Test | Pass criterion |
|---|---|
| Example frames | the expected answers to the PING and test INFER_REQ in `nrf54-frames.json` |
| Round trip | maximum `rtt_ms` below 150 ms over 100 requests `[to measure]` |
| Cable pulled | fallback after 150 ms, "fallback" shown on the page |
| Cable back in | the nRF path returns by itself |
| Consistency | PC TFLite and nRF `p_repeat` within ±2/255 |

## 5. Changes to the contract (once agreed)

| `pi5-nrf54-contract.md` | Change |
|---|---|
| Chapter 2, transport (BLE NUS) | **replaced by the USB virtual serial of 4.1–4.2**; BLE moves to the extensions |
| Decision N1 | BLE NUS → USB virtual serial |
| Decision N11 (BLE connection parameters, MTU) | removed |
| Chapters 3 (frames), 4 (timing), 5 (features), 6 (outputs) | unchanged |
| Chapter 8 ④ direct UART | kept as an extension |
| Start-up (4.4) | added |

## 6. Criteria for an alternative

If another method is better, compare it on these points.

1. Does it help with 10 successful runs in a row per scenario?
2. Can a No-Go finish within 1.5 s (latency and its variation)?
3. Can it be built and verified by 10/12 (work on the Nordic side)?
4. Does it affect the schedule of other parts?
5. Can the demo go on with the fallback if it fails?
6. Does it fit the baseline (Tiny AI role, decisions and safety gate kept apart)?

## 7. Reply form

Reply in this PR or in issue #5 in this form.

```markdown
### ADR 0002 reply — side N
- Decision 1 (wired or wireless): agree / change / hold — reason:
- Decision 2 (method ①): agree / change / hold — reason:
- Decision 3 (inference on the nRF, decisions on the Pi): agree / change / hold — reason:
- Checks:
  - application UART virtual port:
  - reset on port open:
  - works with the debugger USB alone:
- Alternative (if any, by the criteria of section 6):
```

## 8. Sign-off

| Side | Decision | Date |
|---|---|---|
| Hub · Pi | agreed | 2026-10-09 |
| Nordic · nRF54 | [agreed in a comment](https://github.com/jinsan02/gonogo-aihome/pull/10#issuecomment-6073941694) | 2026-10-09 |
| ESP32 (for reference) | reference reply pending | — |

The agreement between the hub and Nordic sides is separate from the project-wide `accepted` status and from hardware verification. After the ESP32 side's reference comment and the supplement are on GitHub, the `accepted` status is updated. The agreed transport is already written in handoff contract v1.0.
