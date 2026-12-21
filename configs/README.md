# Configuration and schemas

Only schemas and examples without secrets are tracked; `configs/local/` is ignored.

| File | Content |
|---|---|
| `interaction_trace.schema.json` | JSON Schema of the common trace fields |
| `safety_policy.example.json` | decision labels, Hold choices and the limits of automatic pauses (low-risk devices only; the current command is always carried out) |
| `rpi5/hub.example.toml` | hub settings, read by `rpi5/app/config.py` |
| `rpi5/runtime.env.example` | environment variables such as the operator token |
| `rpi5/internal-schema-v0.1.sql` | SQLite schema: 13 tables for raw receipts, interactions, sources, episodes, features, inferences, decisions, Hold requests, actions and markers |

The example starts with unverified sources and the model and LLM switched off. The demo ran with one chip-tool
process per command, the light state taken from traces and lux over MQTT, while the example uses an interactive
chip-tool session, a Matter subscription and lux over Matter; set these explicitly to repeat the demo. Thresholds of the
demo box: lux 270/520, pressure 590/300, settle 0.5 s, stale after 10 s ([docs/rpi5/sensor-calibration.md](../docs/rpi5/sensor-calibration.md)).
The rule windows (5 s, 120 s), recent LOCAL (120 s), pause of A (60 s), Nordic deadline (150 ms) and Hold deadline
(2.5 s) are separate settings. The LLM file name and SHA-256 are pinned; the file itself is downloaded separately.
