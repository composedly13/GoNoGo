# Hub module interfaces

Inputs, outputs and failure behaviour of the functions between the hub's modules, and the format of hub events, in one place.

- **How it is fixed:** `tests/test_interfaces.py` pins the parameter names and return types of the functions below and the
  event fields. Changing a boundary breaks the test; then this document, the callers and the readers change together.
- **Contracts with other parts:** the ESP32 trace, the nRF frames and the export format follow the [handoff](../handoff/)
  contracts. This document covers only boundaries inside the Pi.

## 1. Decision path (one trace)

| Step | Function | Input | Output | On failure |
|---|---|---|---|---|
| 1 | `TraceIngress.accept` | received bytes, transport (mqtt/usb/mock) | `receipt_id` | a storage failure propagates as an exception; nothing is acknowledged before storage |
| 2 | `parse_esp_trace` | trace JSON bytes | validated trace | `TraceValidationError` → not judged, `trace_not_judged` |
| 3 | `review_source` | reception check, registry version, A/B candidate binding | source quality and candidate | no exception; a candidate is not proof of authentication |
| 4 | `InteractionWindow.append` | `InteractionRecord` | history of the same device, boot and target (oldest first) | out of order → `ValueError` → `trace_not_judged` (`out_of_order`) |
| 5 | `evaluate_rule` | history, `RulePolicy` | Go/No-Go/Hold, reason, gap | empty history or mixed scopes → `ValueError` (programming error) |
| 6 | `check_pause` | `SafetyContext`, `SafetyPolicy` | pause target (A only), blocking reasons, Hold choices | no exception; if any condition is missing there is no pause |
| 7 | `Routine.pause` | current time, pause length, decision ID | `PauseRecord` | `PauseNotAllowed` for B; an existing pause is only extended |
| 8 | `build_features_v1`, `lookback_start` | history | 68 bytes (spec 1), the oldest record that influenced them | the hub catches failures as "no features" and the decision goes on |
| 9 | `NrfInferenceClient.infer` | 68 bytes | `InferenceResult` (`ai_source` = nrf/fallback/unavailable) | I/O errors, more than 150 ms or bad frames → unavailable/fallback; unexpected exceptions become unavailable in the hub |
| 10 | `Hub.on_trace` | bytes, transport | none (output as events) | the pause of A is applied first, features, inference and records follow |

**Exceptions during evaluation (not storage errors):** only that reception is deferred in this run and the next trace is
evaluated as usual. The raw record stays and is evaluated again at restart. The number deferred appears on the page as the
device state `trace_deferred`. A storage error (`sqlite3.Error`) is not deferred; it propagates and is retried on the next call.

`resolve_direction` is **the only definition** of the resulting direction of ON/OFF/TOGGLE (F4). The rule, the features,
the Hold prompt and the training labels all use it.

## 2. Hold path (LLM)

| Function | Input | Output | On failure |
|---|---|---|---|
| `HoldService.submit` | `HoldRequest` (evidence, safety-gate choices, 2.5 s deadline) | `HoldRecord` (`called` = whether the model was actually called) | LLM off, stopped or busy: not called, straight to `wait` |
| `HoldService.poll` | request ID, current episode, whether the rule says No-Go | `HoldResolution` | pending while waiting; deadline or error → `wait` |
| `resolve_hold` | request, answer, current episode, time, No-Go | applied / timed out / not allowed / discarded / replaced by No-Go | pure function; performs no action |
| `build_messages` | `HoldRequest` | system + user messages (about 170 tokens) | sensor values and controller names are left out |
| `LlamaServerBackend.prepare` | time limit | whether the fixed prompt state was saved | no save path or template cannot be split → False (normal path); called by the supervisor at warm-up |
| `LlamaServerBackend.complete` | request, time left | `RawAnswer` | restores the saved state and processes only the facts line; if restoring fails, the normal path in the same call; connection failure, timeout or odd answers → `BackendError` |
| `parse_answer` | model answer string | (action, fixed sentence per pattern) or None | only the `{"pattern","action"}` format is accepted; sentences written by the model are never shown |
| `LlmSupervisor.allow_call` / `LlmSupervisor.check_once` / `LlmSupervisor.record` | none / health check / whether a call succeeded | whether calling is allowed and why / state / none | 3 failures in a row → blocked for 30 s, then one trial call; a successful warm-up after restart resets the count |

## 3. Operation and adapters

| Function | Input | Output | On failure |
|---|---|---|---|
| `Hub.scene_reset` | scene A/B/C | none | other values → `ValueError`; empties only the decision window, the pause of A stays |
| `Hub.release_a` | note | whether a pause was released | False if A was not paused |
| `Hub.set_ai_enabled` | bool | the value actually applied | False without an nRF board |
| `Hub.note` | adapter event kind, fields | `HubEvent` | hub-only or unlisted kinds → `ValueError` |
| `Hub.snapshot` | none | page state dict | device state errors shown as `status_error` |
| `HubLoop.submit` | `OperatorCommand` | `{"ok": ...}` | cancelled before start; if already running, waits for the end and never reports an applied command as "not applied" |
| `Routine.step` | current time, conditions | command to send or None | None while paused |
| `ChipToolSession.send` | `CommandIntent`, time | `CommandOutcome` (accepted, latency) | timeouts and exits return a failed outcome |
| `MqttRouter.route` | MQTT message | kind handled | an error in one message is logged as `input_error` and the next message is handled |
| `EspStatusBoard.update` | `device_id`, status message (contract 5.4), time | list of (state, detail) for the journal | malformed fields dropped; a last will (only `online`) keeps the last values; a new `boot_id` restarts the counters; `online` means reachable, not a new CASE source observation |
| `EspStatusBoard.observe` / `on_trace` / `poll` / `view` | `device_id`, topic kind, time, sensor value or `problem` (`parse_sensor_reading`: bad_format/sensor_null/out_of_range), `seq` / source and `post` of a judged trace / time / time | fault start and end notes / none / (device, state, detail) / rows per role | out-of-range, null and malformed values never reach the automations. Tracks missing sensor `seq`, pressure stuck at 4095 for 30 s, reboots, a lux change within 2 s after a light change (light ↔ lux cross-check), and the last confirmed action of switch, pressure and light → lux (`evidence`). With an empty `[esp]` section the roles come from the topics; at most 16 devices are tracked |
| `load_settings` | `hub.toml` path | `HubSettings` | unknown keys or bad values → `ConfigError` |

## 4. Offline (training data)

| Function | Input | Output | On failure |
|---|---|---|---|
| `label_sample` | sample, records of the same device and boot, intervention and outage intervals, feature start time, end of observation | 1/0/None + reason | pure function; None when the order is unclear |
| `collect` | database path (read-only), journal events, pause length | training rows, excluded rows, sessions | `ExportRefused` for schema v1 |

## 5. Hub events (`rpi5/app/events.py`)

Every event has the form `seq, at_mono_s, kind, scene, mode, data`. The page (SSE), the journal (JSONL), report and export
read the same events. The table lists the `data` fields per `kind`.

| kind | data fields | Read by |
|---|---|---|
| `trace` | receipt_id, seq, source_class, source, candidate, source_evidence, quality, command, pre, post, delta_t_s, sequence_status | page timeline, report (V6) |
| `trace_not_judged` | receipt_id, rejection (+validity, sequence_status) | page |
| `decision` | decision_id, receipt_id, decision, reason, gap_s, reversal_chain, policy, involved, ai, llm_called, safety_blocked, safety_policy | page, report (V4, V7) |
| `a_paused` | decision_id, until_mono_s, latency_s | page, report (V6) |
| `a_pause_expired` | expired_at_mono_s | page |
| `notify` | decision_id, origin (no_go/hold), message | page notification bar |
| `hold_requested` | decision_id, request_id, allowed, llm_enabled, llm_called, error, calls_scene, calls_total | page, report (call counts) |
| `hold_resolved` | decision_id, request_id, status, action, applied, reason, model_id, error, llm_called, elapsed_s | page, report (V8) |
| `scene_reset` | episode_id, note, a_paused | page |
| `a_released` | released, note, window_restarted | page, report |
| `ai_toggled` | enabled | page |
| `shutdown` | episode_id | journal (end of observation) |
| `startup` | mode, bindings, ai, ai_requested, llm, light_view, matter_session, p0_evidence | journal |
| `input_status` | source (mqtt, esp:<id>, nrf, chip-tool:<name>, llm), state, detail. For `esp:<id>` the state is online/offline/trace_dropped (detail = total dropped by the device)/rebooted/sensor_fault/sensor_ok/sensor_saturated/light_check/light_check_failed/button_without_trace | journal, export (input outages read only online/offline) |
| `input_error` | topic, error, detail | journal |
| `command_intent` | routine, controller, command | report (V6) |
| `command_outcome` | controller, command, accepted, latency_s, error | report (command latency) |
| `sensor_state` | sensor (lux/pressure), automation (A/B), state (dark/bright, lying/up, stale), value, (threshold, peak) | page timeline (context row), journal (calibration, rehearsal). Only the moments an automation condition changes, not raw values; never reaches the gate |
