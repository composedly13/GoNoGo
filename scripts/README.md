# Pi tools

All in `rpi5/`. None of them runs in the repository checks except through mock tests.

| Tool | What it does |
|---|---|
| `install.sh`, `install_home.sh` | install units and settings (`/opt` layout or `~/gonogo` layout); dry run unless `--apply` |
| `sync_to_pi.sh` | copy the code to the Pi |
| `preflight.py` | check settings, Python, tools, permissions, USB, LLM health, token and ports before a run |
| `build_chip_tool.sh` | build chip-tool at the pinned connectedhomeip commit |
| `provision_esp_mqtt.py` | add a device account and reload the broker; refuses to overwrite existing accounts |
| `check_mqtt_credentials.py` | check accounts without printing passwords |
| `calibrate_sensors.py` | record lux and pressure per phase and propose thresholds (writes a report, not the settings) |
| `kill_test.py` | **sends real Matter commands**: A ON, B OFF, A ON × cycles, optional wall-switch phase, compares what the light reported with what was sent, and counters on the device |
| `llm_bench.py` | call the local LLM on the Hold test cases (with and without the saved prefix) |
| `export_features.py` | recorder database and journal → `features_v1.csv`, `excluded.csv`, `manifest.json`; needs `--p0-evidence` for live data |
| `report.py` | count decisions and real LLM calls in a journal |
| `judge_relay.py` | hub event stream → reduced state → the judges' page |

Source attribution test as run on the demo Pi (`pi-p0-01` in [experiments/registry.csv](../experiments/registry.csv)):

```bash
python3 scripts/rpi5/kill_test.py --config ~/gonogo/config/hub.toml --cycles 30 --gap 2.0 --device-counters --local-count 10
```

Relay from the operator's laptop, with the token in `GONOGO_JUDGE_INGEST_TOKEN`:

```bash
python scripts/rpi5/judge_relay.py --source http://127.0.0.1:18081 --target https://<judge page>/api/publish
```
