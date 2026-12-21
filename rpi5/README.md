# Raspberry Pi 5 hub

Assembly of the hub: it connects the inputs (MQTT traces and sensors, chip-tool controllers, the Nordic board, the
local LLM) to the domain code in [src/](../src/README.md) and serves the operator page. Only the Python standard
library is used.

| Path | Content |
|---|---|
| `app/serve.py` | HTTP server entry, `--mock` or `--config <hub.toml>` |
| `app/simulate.py` | demo scenes A, B and C with mock devices on a virtual clock (`--journal` writes every event as JSON lines) |
| `app/config.py` | TOML loader: unknown keys, types, mock sources in live mode and unsupported source claims are refused |
| `app/live.py` | live assembly: MQTT, chip-tool, sensors, Nordic, LLM; worker threads with error isolation |
| `app/hub.py` | trace → raw record and quality → rule and safety gates → automation A → model evidence, Hold, audit |
| `app/trace_ingress.py` | stores bytes, Pi receive time and receipt ID before anything else |
| `app/mqtt_input.py` | `mosquitto_sub` process, topics, sensor payloads |
| `app/esp_status.py`, `app/sensor_timeline.py` | device and sensor state and diagnostics |
| `app/nrf_link.py` | Nordic link check and status |
| `app/runtime.py`, `app/events.py`, `app/journal.py` | hub loop, events, snapshots, JSON-lines journal |
| `dashboard/` | standard-library HTTP and server-sent events; `/` read-only, `/operator` for the operator |
| `mocks/` | test doubles: trace source, demo room, chip-tool, Nordic board, scripted LLM, virtual clock |

## How the hub treats a trace

The raw message is committed to SQLite before it is evaluated. A trace that arrives more than 5 s after it was made
(for example after a broker outage) is kept as history and does not trigger a live decision, an LLM call or a pause.
The rule and safety gates decide the pause of automation A; the Nordic score is recorded next to the decision.
A command already carried out by the light is never cancelled, and automation B is never paused.

## Run

```bash
python -m rpi5.app.simulate                     # scenes A, B, C, mock devices
python -m rpi5.app.serve --mock                 # same, with the pages; prints the address and the /operator link
python -m rpi5.app.serve --config /etc/gonogo/hub.toml   # live: needs the devices, chip-tool, Mosquitto, credentials
```

In live mode the operator page is reached through an SSH tunnel (for example local 18081 → Pi 8081, then
`http://127.0.0.1:18081/operator`); operator actions need the operator token (`GONOGO_OPERATOR_TOKEN` when the page listens beyond loopback). The operator can mark a new
scene, release the pause of A and switch the model on or off; there is no button to send a Matter command or pause B.
The read-only page for the judges is a separate deployment, see [deploy/](../deploy/README.md).
