# Hub domain code

Policy and record-keeping of the hub, separate from transport and processes (those are assembled in
[rpi5/](../rpi5/README.md)). Standard library only; tests are in [tests/](../tests/README.md).

| Package | Content | Main tests |
|---|---|---|
| `trace/` | trace schema, validation and sequence tracking (`ingest/`), SQLite recorder for raw receipts, decisions and operator actions (`recorder/`), source review against the registry | `test_trace_ingest`, `test_trace_receipts`, `test_sqlite_trace_recorder`, `test_source_review` |
| `matter/` | chip-tool controllers A and B on separate Fabrics (`controllers/`), automations A and B (`automations/`), sensor conditions (`sensors/`) | `test_chip_tool_session`, `test_automations` |
| `gate/` | rule gate (Go, No-Go, Hold) and safety gate | `test_gate_rules`, `test_hold_contracts` |
| `model/` | the 68-feature builder (`features/spec_v1.py`) and the Nordic USB client (`clients/`) | `test_interfaces`, `test_nrf_client`, `test_nrf_link` |
| `agent/` | Hold-only LLM service: prompt, bounded answers, deadline, llama-server client, health supervisor | `test_hold_service`, `test_llm_prefix_cache`, `test_llm_supervisor` |
| `train/` | labels and feature export from the recorder for training on recorded data | `test_train_labels`, `test_feature_export` |
| `eval/`, `utils/` | placeholders; the comparison plan is in `docs/experiments/evaluation-plan.md` | – |

## Traces and sources

A trace is the light's own record of one command or switch press: source, command, state before and after, device
clock and sequence number. `device_id + boot_id + seq` identifies an interaction; every received copy keeps its own
receipt ID, so duplicates and conflicts stay visible instead of being merged. A sequence gap, a late number or a new
boot is recorded as such. A CASE source in the JSON is still the device's claim: the hub only trusts sources for a
pause after the source attribution test on the hardware passed (`p0_verified` in the configuration).

## Rule gate

A successful state change by a CASE command is compared with the previous valid CASE command on the same device, boot
and target. If both the source and the direction are opposite, a gap of at most 5 s is **No-Go**, more than 5 s up to
120 s is **Hold**, longer is **Go**. LOCAL and GROUP inputs, failed commands, commands that did not change the state and
commands from the same source or in the same direction are Go with a reason.

## Safety gate

A No-Go pauses the next command of automation A for 60 s only if the user allowed automatic pauses, the device class
is low-risk (a light, not a door lock or gas valve), the wall switch was used within 120 s, the source is verified and
A is linked and pausable. The current Matter command and automation B are never blocked. The model's `p_repeat` and
`confidence` are recorded but do not decide the pause.

## Automations

| Automation | Condition and action | Can be paused |
|---|---|---|
| A | occupied (fixed true in the demo) + dark + light off → check again after 1.5 s → ON | yes, next command only |
| B | lying (pressure) + light on → check again after 1.5 s → OFF | no |

Thresholds measured in the demo box: dark below 270 lux, bright above 520 lux; lying above 590, released below 300
(ADC); settle 0.5 s; a reading older than 10 s makes the condition unknown. Neither automation reads the other.
Sensor values never enter the 68 features or the LLM prompt.

## Hold and the local LLM

Only a Hold calls the model (LFM2.5-1.2B-Instruct Q4_K_M on llama-server, loopback only). The prompt states the observed
interactions and the choices the safety gate allows (wait, notify, ignore in the demo); the answer must be one of them,
within 2.5 s, otherwise the hub waits. A late answer cannot override a newer No-Go or a new scene. A fixed prompt prefix
is saved and restored, which brings the median answer on the Pi 5 from 2.92 s to 1.23 s
([docs/rpi5/sllm-selection.md](../docs/rpi5/sllm-selection.md), Korean).

## Features for the board

`features/spec_v1.py` turns the last 8 interactions of the same device, boot and target into 68 values in 0..127:
per interaction LOCAL, CASE, GROUP, same source as before, ON, OFF, state changed and the log time gap; plus source
alternations, distinct CASE sources, time since the last LOCAL and interactions in the last 30 s. Controller names and
sensor values are not part of it. The client sends one request at a time with a 150 ms deadline and no retry; a late or
mismatched answer is not used.
