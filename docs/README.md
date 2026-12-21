# Documents

Design records written during the hackathon, mostly in Korean. PR and issue numbers in them refer to the team's
working repository, `jinsan02/gonogo-aihome`. The results on the hardware are in
[experiments/registry.csv](../experiments/registry.csv).

| Document | Content |
|---|---|
| [architecture/overview.md](architecture/overview.md) | boundaries of the system (English) |
| [architecture/source-attribution.md](architecture/source-attribution.md) | what "source" means and its limits (English) |
| [data/interaction-trace.md](data/interaction-trace.md) | trace fields (English) |
| [safety/gate-policy.md](safety/gate-policy.md) | Go, No-Go, Hold and the safety gate (English) |
| [glossary.md](glossary.md) | terms (English) |
| [handoff/pi5-esp32-contract.md](handoff/pi5-esp32-contract.md) | light and sensors ↔ hub: topics, fields, buffering, source test |
| [handoff/pi5-nrf54-contract.md](handoff/pi5-nrf54-contract.md) | hub ↔ Nordic: USB frames, the 68 features, outputs, labels |
| [handoff/examples/](handoff/examples/) | example traces, status and frames used by the tests |
| [decisions/](decisions/) | ADR 0001 code boundaries (English), 0002 hub ↔ Nordic link, 0003 ESP32 ↔ hub transport |
| [experiments/nrf54-handoff68-n5-draft-v2-model-card.md](experiments/nrf54-handoff68-n5-draft-v2-model-card.md) | model card of the deployed model |
| [experiments/evaluation-plan.md](experiments/evaluation-plan.md) | planned comparison of pipelines (not run) (English) |
| [rpi5/interfaces.md](rpi5/interfaces.md) | function boundaries inside the hub, fixed by `tests/test_interfaces.py` |
| [rpi5/internal-data-contract.md](rpi5/internal-data-contract.md), [rpi5/normalized-schema.md](rpi5/normalized-schema.md) | recorder tables and why raw receipts and interactions are kept apart |
| [rpi5/source-quality-boundary.md](rpi5/source-quality-boundary.md) | what the hub can and cannot conclude about a source |
| [rpi5/sensor-calibration.md](rpi5/sensor-calibration.md) | lux and pressure thresholds measured in the demo box |
| [rpi5/sllm-selection.md](rpi5/sllm-selection.md) | choice of the local LLM and its timing on the Pi 5 |
| [rpi5/third-party-notices.md](rpi5/third-party-notices.md) | licenses of components that are not included |
| [figures/](figures/) | scripts of the architecture figures in [images/](images/) |
