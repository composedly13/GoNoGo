# Contract: Raspberry Pi 5 ↔ nRF54LM20B

- Version: **v1.0 + supplement (content agreed between the hub and Nordic sides; formal approval of the Nordic side pending in a follow-up PR)** · written 2026-10-08 / supplemented 2026-10-09
  - Chapter 2, transport: changed to USB virtual serial following [ADR 0002](../decisions/0002-pi5-nrf54-link.md)
  - Chapters 3 (frames), 5 (features) and 6 (outputs): settled with the Nordic side's review (F1–F9, confidence)
  - Previous version: v0.1 (proposal) · 2026-10-06, commit `aeda53a`
  - [PR #10](https://github.com/jinsan02/gonogo-aihome/pull/10) was merged and the Nordic side [agreed to the supplement in a comment](https://github.com/jinsan02/gonogo-aihome/pull/10#issuecomment-6073941694). With that comment **the interface content is recorded as agreed between the two sides**. The formal review status was `CHANGES_REQUESTED`; the supplement goes into a follow-up PR (`docs/nrf54-contract-v1.1`). This is not a record of completed hardware tests.
- Boundary: Pi 5 hub ↔ nRF54LM20B (Tiny AI)
- Tags: `[baseline]` already fixed · `[agreed]` agreed in v1.0 by both sides (final with the Nordic side's approval) · `[proposal]` needs agreement · `[check]` needs hardware or SDK verification

```text
Pi 5 (hub)                                                      nRF54LM20B (Tiny AI)
 Recorder ─▶ Feature Builder ── ③ INFER_REQ (USB virtual serial) ─▶ frame_codec ─▶ Neuton (CPU)
                 │                                                            └▶ LiteRT (Axon NPU)
 Gate ◀──────────┴──────────── ③ INFER_RESP ◀──────────────────── p_repeat · confidence · infer_us
  └ no answer within 150 ms → Pi fallback model (same feature vector)
 dataset export (outside Git) ───── training ─────▶ model.h / Neuton model ─▶ firmware
```

---

## 1. Roles

| # | Item | Content | Tag |
|---|---|---|---|
| 1.1 | Tiny AI output | `p_repeat` (repeat risk) and `confidence` | [baseline] |
| 1.2 | Where decisions are made | Go, No-Go and Hold and their thresholds live on the **Pi (`src/gate`)**; the nRF54 only returns numbers | [baseline] separate decision · [agreed] location |
| 1.3 | Where features are computed | **The Pi computes them**; the nRF54 only runs inference on the vector it receives. The CPU model, the NPU model and the Pi fallback must get the same input for a fair comparison | [agreed] |
| 1.4 | Matter | The nRF54 is not a Matter device; the Thread path is out of scope | [baseline] separate demo allowed · [proposal] scope |
| 1.5 | Before the AI | AI work does not come first until the source kill test has passed; until then only the protocol and mocks are prepared | [baseline] |

## 2. ③ Transport: USB virtual serial

Reasons and alternatives are in [ADR 0002](../decisions/0002-pi5-nrf54-link.md). BLE NUS (v0.1) moved to the extensions.

| # | Item | Content | Tag |
|---|---|---|---|
| 2.1 | Cable | the DK's **debugger (J-Link) USB port ↔ a Pi 5 USB port**, no hub in between; the same cable powers the DK | [proposal] ADR 0002 |
| 2.2 | Device name | a udev rule maps the DK serial number to `/dev/gonogo-nrf` | [proposal] |
| 2.3 | Port | of the virtual serial ports the DK exposes, **the one wired to the application UART** | [check] Nordic side |
| 2.4 | Reset on open | whether opening the port resets the DK | [check] Nordic side |
| 2.5 | Serial settings | 115200 bps, 8N1, no flow control (1 Mbps considered once stable) | [proposal] |
| 2.6 | Logs | **no logs on the protocol port**; debug logs go to RTT or another port | [proposal] |
| 2.7 | Start-up | ① open the port, `GET_INFO` → check `INFO` ② `PING` → if `feature_spec` in `STATUS` differs from the Pi's, switch the AI path off and use the fallback ③ then 4.6 | [proposal] |
| 2.8 | LEDs | DK LED1 = waiting for requests, LED2 = blinks during inference | [proposal] |

### 2.9 Shared diagnosis and remaining checks

According to the Nordic side's [PR review](https://github.com/jinsan02/gonogo-aihome/pull/10), with `gonogo-nordic-base 0.1.0` on Windows and nRF54LM20B/PCA10184, the application UART was **COM3 / VCOM 1**. At 115200 bps, 8N1, no flow control, DTR=true/RTS=false, uptime and the button count were kept over 5 port reopens, and 10/10 diagnostic PINGs passed. This is a team member's report and was not retested while writing this document.

- That firmware used an **ASCII diagnostic protocol without AI**. The result is not evidence that the `0xA5` binary frames of chapter 3 or model inference work.
- Windows COM3 is not hard-coded as the Pi device name. The Pi's application UART mapping, reset on port open and the binary PING/INFO/INFER answers were not verified at the time.
- The real J-Link serial is kept in that review and in local device settings, not copied into deployment examples.

## 3. Frame format `[agreed]`

### 3.1 Common structure

```text
+------+-----+------+--------+--------+-----------+--------+
| 0xA5 | ver | type | req_id |  len   |  payload  | crc16  |
|  1B  | 1B  |  1B  | u16 LE | u16 LE |  len B    | u16 LE |
+------+-----+------+--------+--------+-----------+--------+
 off 0   1     2      3..4     5..6     7..6+len    7+len..8+len
```

| Item | Definition |
|---|---|
| Byte order | every integer of 2 bytes or more is **little-endian** |
| `ver` | `0x01` |
| `req_id` | the Pi counts up from 0 and wraps from 65535 to 0; an answer repeats the request's `req_id` |
| `len` | payload length in bytes, without the 7-byte header and the 2-byte CRC |
| CRC | CRC-16/CCITT-FALSE: polynomial `0x1021`, initial `0xFFFF`, no reflection, final XOR `0x0000`; check value `"123456789"` → `0x29B1` |
| CRC range | **from `ver` (offset 1) to the end of the payload**; `0xA5` is not included |
| CRC position | the **last 2 bytes** of the frame, little-endian |
| Maximum length | at most 244 bytes per frame (`len ≤ 235`); USB has no such limit, but it matches the BLE extension |
| Resynchronisation | the receiver looks for `0xA5`, reads the header and `len` bytes and checks the CRC; on a CRC error it searches again from the byte after that `0xA5` |

### 3.2 Messages

| type | Name | Direction | Payload (in order) | Size |
|---|---|---|---|---|
| `0x01` | INFER_REQ | Pi → nRF | `feature_spec u8` (=1) · `model_select u8` (0 default, 1 Neuton, 2 Axon, 3 both) · `n u8` (=68) · `features int8[n]` (chapter 5) | 71 B |
| `0x81` | INFER_RESP | nRF → Pi | `status u8` (**always 0 on success**) · `count u8` · `count` records [`engine u8` · `p_repeat u8` · `confidence u8` · `reserved u8` (=0) · `infer_us u32`] | 2 + 8×count |
| `0x02` | PING | Pi → nRF | none | 0 B |
| `0x82` | STATUS | nRF → Pi | `proto u8` · `feature_spec u8` · `n_features u8` · `models u8` (bit0 Neuton, bit1 Axon) · `uptime_s u32` · `infer_count u32` · `error_count u16` | 14 B |
| `0x03` | GET_INFO | Pi → nRF | none | 0 B |
| `0x83` | INFO | nRF → Pi | `fw_build u32` · `neuton_model_id u32` · `axon_model_id u32` (first 4 bytes of the hash of the training output) | 12 B |
| `0xEE` | ERROR | nRF → Pi | `code u8` · `detail u8` (type of the failed request, 0 if unknown) | 2 B |

- **`engine`** is the engine that ran the inference: `1` Neuton (CPU), `2` LiteRT (Axon NPU). Which trained model it was is told only by the model ID in INFO (the v0.1 response field `model_id` renamed, same byte layout).
- **When `count = 2`** (both engines answered), the Pi shows and uses the record of the configured default engine and stores the other only for comparison (N10, V9). The default is Axon, or Neuton when no Axon model is present. `[proposal]` 2026-10-09
- The representation of the output values is in chapter 6.

### 3.3 Errors

| Case | nRF | Pi |
|---|---|---|
| a request **with a valid CRC** cannot be handled | ERROR frame (`req_id` of the request) | decide that request with the fallback |
| **CRC error** (exception of F8) | **drop without answering**, resynchronise | 150 ms timeout → fallback |
| handled | INFER_RESP, `status = 0` | use the nRF result |

**ERROR codes:** `2` unsupported `ver` · `3` length error · `4` unknown type · `5` `feature_spec` mismatch · `6` requested model not present · `7` busy (concurrent request). Code `1` (CRC error) is never sent under the rule above; the number is only reserved.

### 3.4 Examples (CRC checked by `tests/test_handoff_examples.py`)

| Content | Bytes |
|---|---|
| PING, req_id 1 | `A5 01 02 01 00 00 00 87 79` |
| STATUS (spec 1, 68 features, both models, up 3600 s, 1200 inferences, 0 errors) | `A5 01 82 01 00 0E 00 01 01 44 03 10 0E 00 00 B0 04 00 00 00 00 F5 DF` |
| INFER_REQ for tests (spec `0xFE`, Neuton, 4 features `127 0 64 100`), req_id 42 | `A5 01 01 2A 00 07 00 FE 01 04 7F 00 40 64 35 11` |
| INFER_RESP (Neuton, `p_repeat` 217 ≈ 0.851, `confidence` 179 ≈ 0.702, 412 µs) | `A5 01 81 2A 00 0A 00 00 01 01 D9 B3 00 9C 01 00 00 67 E8` |
| ERROR (unsupported `ver`, type 0x01) | `A5 01 EE 2A 00 02 00 02 01 A7 74` |

The INFER_RESP example of v0.1 (`confidence` 166, CRC `E2 B1`) did not match the formula in 6.3 and was corrected to the values above. `feature_spec = 0xFE` is for protocol tests only; the nRF54 may answer it with a fixed response.

## 4. Timing and retries

| # | Item | Content | Tag |
|---|---|---|---|
| 4.1 | Concurrency | one request at a time; the next one is sent after the answer or a timeout | [agreed] |
| 4.2 | Pi timeout | **150 ms**; after that no retry, the Pi fallback decides and `ai_source = "fallback"` is recorded | [agreed] |
| 4.2a | Without a fallback | `ai_source = "fallback"` and a value are used **only when a verified Pi fallback model is configured**; otherwise `ai_source = "unavailable"` is recorded and `p_repeat` and `confidence` stay empty (no value is made up). The Pi rule keeps deciding | [proposal] 2026-10-09 |
| 4.3 | Late answers | dropped when `req_id` does not match or the answer arrives after the timeout | [agreed] |
| 4.4 | nRF processing time | target at most 20 ms per inference (adjusted after measurement) | [proposal] [check] |
| 4.5 | Measurement | the nRF records `infer_us` (input preparation to output, without transfer), the Pi the round trip `rtt_ms`; kept apart to see the NPU gain and the transfer delay separately | [agreed] |
| 4.6 | Health check | the Pi sends PING every 5 s; after 3 missed answers it reopens the port and uses the fallback meanwhile | [proposal] |
| 4.7 | AI switch | switching the AI path off in `hub.toml` leaves the rule alone; the switch is the answer to a problem during the demo | [proposal] |

## 5. Feature vector `feature_spec = 1` `[agreed]`

Both sides use **the same definition**. The Pi's Feature Builder is the reference, and training data are made with it too. Changing the definition increments `feature_spec`.

### 5.1 Scope and reference
| Item | Definition |
|---|---|
| Records | only interactions of **the same device (`device_id`), boot (`boot_id`) and target (`resolved_target`)**; a new boot starts a new record |
| Window | the last **K = 8** interactions, **oldest first** in slots 0–7; **slot 7 is the current interaction** (the one that triggered the request) |
| Time | every time is computed on the device's monotonic clock `mono_ms`; the reference is **the `mono_ms` of the current interaction** |
| Fewer records (F2) | with fewer than 8 real records, **all leading slots are 0**. A real record has **exactly one of** `is_local`, `is_case`, `is_group` equal to 1 (sent as 127), so it differs from padding |

### 5.2 Eight values per interaction (slot i = 0..7, index `8i + j`)
| j | Name | Value (0–1) |
|---|---|---|
| 0 | `is_local` | 1 if `source_class = LOCAL` |
| 1 | `is_case` | 1 if `source_class = CASE` |
| 2 | `is_group` | 1 if `source_class = GROUP` |
| 3 | `same_source_as_prev` | 1 if equal to the `source_token` of the slot before; **0 for the first real record in the window** (F3) |
| 4 | `dir_on` | 1 if the resulting direction is ON: ON for `command_kind` ON, OFF for OFF, **from `post_state` for TOGGLE** (F4) |
| 5 | `dir_off` | 1 if the resulting direction is OFF |
| 6 | `state_changed` | 1 if `pre_state ≠ post_state` |
| 7 | `log_dt` | `min(1, log2(1 + delta_t) / 6)`, with `delta_t` in seconds from the trace |

### 5.3 Four window summaries
| Index | Name | Value (0–1) |
|---|---|---|
| 64 | `alternations` | number of neighbours with different `source_token` **among the CASE records only, in order**, ÷ 7 (F5). **A count of source changes, not proof of an ON/OFF repeat** |
| 65 | `distinct_case_sources` | number of distinct CASE `source_token` in the window ÷ 4, at most 1 |
| 66 | `since_last_local` | seconds `s` from the last LOCAL in the window (last 8) to now, as `min(1, log2(1 + s) / 8)`; **1 if the window has no LOCAL** (F6) |
| 67 | `rate_30s` | interactions in the last 30 s including the current one (**all of the same device, boot and target, not limited to 8**) ÷ 16, at most 1 (F6) |

### 5.3a Golden input

[`examples/nrf54-features-scene-b.json`](examples/nrf54-features-scene-b.json): scene B (LOCAL OFF → A ON +1.5 s → B OFF +3.0 s), its 68-byte feature vector and the INFER_REQ frame to send (req_id 7). It is the Pi Feature Builder's output, used to test input handling and frame reception in the nRF firmware. It is a contract example, not measured data. `[proposal]`

### 5.4 Quantisation (F1)
- Each value `x ∈ [0, 1]` goes into int8 as `q = min(127, floor(x × 127 + 0.5))`; only 0–127 is sent.
- **N = 68** bytes in total, in index order 0–67.
- Model input quantisation: scale `1/127`, zero point `0`.
- Use exactly this formula, not Python's `round()` (round half to even) or C's `roundf`.

### 5.5 Not included
A/B labels, controllers' internal routines and hidden automation information such as occupancy, darkness, sleep, lux and pressure. Sources appear only as "same as before?" and "how many?", so the model cannot memorise controller names. `[baseline]` hidden information kept out

## 6. Output meaning `[agreed]`

| # | Item | Content |
|---|---|---|
| 6.1 | `p_repeat` | estimated probability that repeating continues after the current interaction; sent as `p_q = min(255, floor(p × 255 + 0.5))`, value `p_q / 255` |
| 6.2 | Training label | `repeat = 1` if, **within 15 s** after the current interaction, **two or more** CASE commands on the same device, boot and target change the state with **a source different from and a direction opposite to (ON↔OFF) the previous CASE command**. 0, null and the comparison boundaries follow the supplement below and are open to the Nordic side's review. Computed in `src/train` from the recorder |
| 6.3 | `confidence` | v1 definition: **`c_q = abs(2 * p_q - 255)`**. With `p_hat = p_q / 255` and `c_hat = c_q / 255`, **`c_hat = abs(2 * p_hat - 1)`** holds exactly. The sent `c_q` is an odd number from 1 to 255, never 0 |
| 6.4 | Meaning of `confidence` | **how far the score leans to one side**, not "the probability that the decision is right". In continuous terms it is 0 at p = 0.5, but on the wire p = 0.5 → p_q = 128 → c_q = 1 → c_hat = 1/255. It is computed from `p_repeat` and adds no independent information; calibration is a separate check |
| 6.5 | Gate thresholds | in the Pi's settings; the nRF54 does not know them |

- The 15 s in 6.2 is a training setting and does not affect the frames. For the demo automations (1.5 s apart) and scenario C (about 40 s apart) 6 s and 15 s give the same labels. `[agreed]`
- Only the **conversion for the same `p_q`** gives identical integers on the Pi fallback and the nRF. Different models with different `p_q` give different confidences, for example p_q = 217 → c_q = 179, p_q = 153 → c_q = 51.

### 6.2a 1 / 0 / null — supplement after review

A **supplement** that takes the [Nordic side's label review](https://github.com/jinsan02/gonogo-aihome/pull/10#discussion_r4220622018) into account. The 15 s window and the two source/direction reversals stay; repeats that disappeared because observation stopped or someone intervened are no longer learned as a normal 0. The LOCAL/GROUP and unchanged-state comparison rules below are final after the Nordic side confirms them. At the time of writing the labeller was not implemented and no data were generated.

| Label | Condition | Training and evaluation |
|---|---|---|
| `1` | in valid records of the same device, boot and target, the repeat condition within the next 15 s is already met **before** observation stops or someone intervenes | kept; a confirmed 1 stays even if an intervention or the end follows |
| `0` | the **whole** next 15 s was observed without intervention or gaps and the repeat condition was not met | used; the mere absence of records never gives 0 |
| `null` | the future cannot be checked before a repeat is confirmed: end of recording, reboot, gap, stopped observation, A pause and so on | left out of training and label-based evaluation; reasons and counts reported separately |

- The future window is **(t, t+15 s]** on the device's monotonic clock `t`. Raw seq/mono_ms and the order of operator markers are kept together. When it is unclear whether the condition or the intervention came first, the sample is conservatively null.
- An A pause is kept as an **intervention marker** separate from the raw traces. Commands that did not come because of the pause are not turned into a low-risk label. A No-Go decision itself is not a label either.
- Observations during or after an intervention are not used as new normal cases automatically. To use them, the pause must be released, A and B back to normal, a new observation session or episode started, and the history used for the features free of interventions; otherwise null. This history rule was not yet agreed by both sides.
- Labels with a GROUP command as the reference point are left out as null in this supplement. A current LOCAL can start a new observation, which then needs enough CASE observations.

### 6.2b CASE comparison boundaries — question to the Nordic side

- If the current interaction is CASE, it is the initial "previous CASE". If it is LOCAL, the comparator starts empty instead of borrowing a CASE from the previous episode.
- If LOCAL or GROUP appears **inside the future window**, the CASE comparison restarts and the outcome is treated as intervened from that point. Only an already confirmed repeat 1 is kept; otherwise the sample is null. That command is not deleted from the raw data or the features.
- A CASE command that does not change the state still updates the "previous CASE" but does not add to the count; a CASE in the same direction also updates the comparator without adding to the count.
- A CASE that adds to the count must be a valid, successful state change with a source different from and an ON/OFF direction opposite to the previous CASE. TOGGLE takes its direction from post_state. Invalid records count as an observation quality failure.
- F5 `alternations` is a **source-alternation feature** over CASE records only; its conditions differ from the intervention, direction and state rules of this label, so the feature value is never reused as the label.

Expected examples of the supplement (all contract examples, not measurements or a dataset). X and Y are source names for testing the CASE comparison rule and do not change the demo roles of automation A (ON) and B (OFF).

| Reference point and future | Expected label | Why |
|---|---|---|
| current CASE A ON → B OFF (+1.5 s) → A ON (+3 s), all state changes, before any intervention | `1` | two reversals confirmed |
| as above, then A pause or end of recording at +4 s | `1` | the confirmed 1 is kept |
| current CASE A ON, the whole next 15 s only A ON or no further command, no intervention, normal observation | `0` | fully observed, no repeat |
| current CASE A ON → one B OFF, end of recording, gap or reboot at +3 s | `null` | the future was not fully observed |
| current CASE A ON → one B OFF, A pause at +3 s | `null` | the intervention removed the next reversal |
| current CASE A ON → LOCAL OFF or GROUP before a repeat is confirmed | `null` | comparison reset, intervened window |
| current CASE X ON → Y ON (unchanged) → Y OFF (change) → X ON (change), 15 s fully observed | `0` | Y ON updates the comparator: Y OFF has the same source, count 0; only the later X ON counts, once |
| current LOCAL OFF → A ON → B OFF → A ON, all within 15 s, no intervention | `1` | the first A sets the comparator, then two reversals |
| sample with a GROUP reference point, or during a pause | `null` | not enough controller-aware, intervention-free conditions |

### 6.3a Integer confidence at the edges

| Input | p_q | c_q | Received c_hat |
|---|---|---|---|
| p = 0 | 0 | 255 | 1 |
| sent p_q = 127 | 127 | 1 | 1/255 |
| p = 0.5 | 128 | 1 | 1/255 |
| p = 1 | 255 | 255 | 1 |

`tests/test_handoff_examples.py` checks these edges and the conversion restricted to the same p_q. This is a check of the contract's arithmetic and examples, not of model calibration or performance.

## 7. Models and data

| # | Item | Content | Tag |
|---|---|---|---|
| 7.1 | Dataset export | Pi recorder → `features_v1.csv` with columns `device_id, boot_id, seq, timestamp, session_id, f00..f67, label`. The supplement leaves null out of the training and label-based evaluation export and keeps exclusion reasons, observation ends and intervention markers as a separate audit record. **Not committed to Git**; shared through the team drive | [baseline] no commit · [proposal] format and exclusion record |
| 7.2 | Split | by **session**, not by row; the same repeating stretch in training and evaluation would inflate the results | [proposal] |
| 7.3 | Neuton | training in Edge AI Lab means uploading the data to the web; **a team decision is needed**. Without it Neuton is dropped and only LiteRT is used | [proposal] decision needed |
| 7.4 | LiteRT (Axon) | train with TensorFlow on a PC → int8 quantisation → Axon compiler → `model.h` and `model_test_vectors.h` | [proposal] |
| 7.5 | Axon limits | every layer 8-bit quantised, at most 2 inputs per node, only ReLU-type activations on the NPU (sigmoid, tanh and softmax on the CPU) | Nordic documentation |
| 7.6 | Consistency check | for the same input, the PC TFLite and nRF54 `p_q` must differ by **at most ±2**; the hub side puts golden vectors in `examples/` | [proposal] |
| 7.7 | Model identity | the hash of the training output goes into the firmware as the model ID in INFO; the recorder stores `engine` and the model ID with every decision | [agreed] |
| 7.8 | Weights | model files are not committed; whether to commit the `model.h` built into the firmware is decided by size and license | [baseline] no weight commits · [proposal] decision needed |
| 7.9 | Pi fallback | a logistic model on the same feature vector, also used as a baseline | [proposal] |
| 7.10 | Existing model | the Nordic side's model at the time (18 inputs, 6 s label) is **retrained** for the v1 contract (68 inputs, 15 s); the 18-input definition is a candidate for `feature_spec = 2` | [agreed] |

In this repository the deployed model, its weights and the generated header are committed with the code, under the
repository's license; see [model/](../../model/README.md) and [firmware/nrf54lm20_dk/](../../firmware/nrf54lm20_dk/README.md).

## 8. Extensions

| # | Extension | Content | When |
|---|---|---|---|
| 8.1 | ESP#1 ↔ nRF direct UART | **the same frames** as chapter 3. The nRF54LM20B GPIO range is 1.7–3.6 V, so it must be checked whether the DK I/O can run at 3.3 V; ESP#1 would have to compute the features | after M4 (10/12) if time allows |
| 8.2 | BLE NUS (v0.1 plan) | service `6E400001-B5A3-F393-E0A9-E50E24DCCA9E`, based on `peripheral_uart`; the 244-byte limit keeps one frame in one notification | after the demo |

## 9. Information for the dashboard

So that the demo monitoring page can show each part's state, the Pi collects these values from the nRF54 and passes them on. `[proposal]`

- port state, time of the last PING answer
- per request `engine`, `p_repeat`, `confidence`, `infer_us`, `rtt_ms`, `ai_source` (nrf/fallback); **fallback values are never shown as nRF results**
- `infer_count`, `error_count` from STATUS

## 10. Mocks on each side

| Side | Mock | Content |
|---|---|---|
| Hub | `mock_nrf54` | fake responder exchanging the same frames over a virtual serial pair (socat or similar), with fixed values or a simple rule |
| Nordic | frame tester | a script that sends the example bytes of 3.4 over a virtual serial port from a PC, without the Pi, and checks the answers |

---

## Decisions

| ID | Decision | v1.0 | Decided by | State |
|---|---|---|---|---|
| N1 | ③ transport | USB virtual serial (ADR 0002) | hub and Nordic sides | content agreed · GitHub update and hardware check separate |
| N2 | frame format and types | chapter 3 (with F7, F8, F9) | hub and Nordic sides | content agreed · GitHub update and hardware check separate |
| N3 | timeout and fallback | 150 ms, no retry | hub and Nordic sides | content agreed · GitHub update and hardware check separate |
| N4 | `feature_spec = 1` | chapter 5 (with F1–F6, K=8, N=68) | hub and Nordic sides | content agreed · GitHub update and hardware check separate |
| N5 | training label | 6.2, 6.2a/b (15 s, 1/0/null, intervention and CASE comparison boundaries) | hub and Nordic sides | content agreed · GitHub update and hardware check separate |
| N6 | `confidence` | 6.3, 6.4, 6.3a (integer minimum, recovered value, same-p_q condition) | hub and Nordic sides | content agreed · GitHub update and hardware check separate |
| N7 | Edge AI Lab | team decision (data uploaded outside) | team | decision needed |
| N8 | commit `model.h` | after checking size and license | Nordic side | decision needed |
| N9 | dataset export format and delivery | CSV, shared drive | hub and Nordic sides | proposal |
| N10 | consistency tolerance | `p_q` ±2 | Nordic side | proposal |
| N11 | ~~BLE connection parameters and MTU~~ | removed with the move to USB | — | removed |
| N12 | try the ESP#1 direct UART | optional after M4 | team | proposal |
| N13 | existing 18-input model | retrained for v1 (68), 18 inputs as a `feature_spec = 2` candidate | Nordic side | content agreed · GitHub update and hardware check separate |

**What the Nordic side checks first:** 2.3 (application UART port), 2.4 (reset on port open) and the answers to the example frames of 3.4.
