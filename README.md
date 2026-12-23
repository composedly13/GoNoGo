# <img src="docs/images/logo.png" width="60" align="absmiddle" alt="Go/No-Go logo"> Go/No-Go <img src="docs/images/year-2026.png" width="127" height="60" align="right" alt="2026" title="2026"> <img src="docs/images/badge-excellence.png" width="60" height="60" align="right" alt="Excellence Award" title="Excellence Award">

[![tests](https://github.com/composedly13/GoNoGo/actions/workflows/tests.yml/badge.svg)](https://github.com/composedly13/GoNoGo/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-3776AB)
![Matter](https://img.shields.io/badge/Matter-ESP32--S3%20%7C%20nRF54LM20B-34465A)
[![License](https://img.shields.io/badge/license-permission%20required-lightgrey)](LICENSE)

When two home automations share one light and do not know about each other, they can switch it back and forth.
Go/No-Go records **who sent each Matter command to the light** (the controller's Fabric and authenticated node, or
the wall switch) and pauses **only the next command of the automation that may be paused**, never the command
that already arrived. This repository holds the light and sensor firmware (ESP32-S3), the Raspberry Pi 5 hub,
the repeat-risk model that runs on an nRF54LM20B board, the local language model service for unclear cases, and
the records of every test on the hardware, built at:

> AI@Home Matter AX Sprint 2026 (Korea AI Smart Home Industry Association), finals on 15 October 2026,
> **Excellence Award (우수상, 한국AI스마트홈산업협회장상)**, team 딸깍: Taeyoun Kim, Jinsan Roh and Daegyeong Lee
> ([event page](https://www.kashi.or.kr/events/notice.html?admin_mode=read&no=8121)).

Data: the model is trained on synthetic interaction histories that [model/](model/README.md) regenerates byte for byte;
the hardware tests are listed in [experiments/registry.csv](experiments/registry.csv).

> **License:** not open source. Use requires permission of the rights holders — see [LICENSE](LICENSE).

## Method in one paragraph

The light (ESP32-S3, Matter On/Off light) carries out every command and writes an Interaction Trace for it: the
source (compressed Fabric ID and authenticated CASE peer node ID, the wall switch as LOCAL, or a group), the command,
the state before and after, the device clock and a sequence number. The trace goes over MQTT to the hub, which stores
the raw message in SQLite before anything else. A rule gate compares each successful state change with the previous
CASE command on the same light: if both the source and the direction are opposite, a gap of up to 5 s is **No-Go**,
5 to 120 s is **Hold**, anything else is **Go**. A safety gate turns No-Go into a 60 s pause of automation A's next
command only if the user allowed it, the device is low-risk, the user touched the switch within 120 s, the source was verified on the
hardware and A is the automation that may be paused. In parallel the hub sends 68 features of the last 8 interactions
over USB to the nRF54LM20B, whose Axon NPU returns a repeat risk that is logged next to the decision; Hold, and only
Hold, asks a local LFM2.5-1.2B model to choose wait, notify or ignore within 2.5 s.

![Go/No-Go system](docs/images/system-architecture.png)

![Repeat-risk model](docs/images/model-architecture.png)

## What the data look like

A trace from the light for a command of controller A (contract example,
[docs/handoff/examples/trace-case.json](docs/handoff/examples/trace-case.json)):

```json
{"schema_version": "trace/1", "device_id": "esp32s3-a1b2c3", "boot_id": "5e1f0a3c", "seq": 42,
 "mono_ms": 183220, "source_class": "CASE", "fabric_context": "3A9F0C21B7D45E10",
 "case_peer_node_id": "000000000000A001", "command_kind": "ON", "resolved_target": "ep1/OnOff",
 "pre_state": false, "post_state": true, "result": "SUCCESS", "delta_t": 1.502, ...}
```

Scene B of the demo, as the hub sees it: the user switches the light off, automation A switches it on 1.5 s later,
automation B switches it off 1.5 s after that. B's command is carried out; the rule gate returns No-Go
(`short_reversal`) and the safety gate stops A from sending its next command. These are the 68 bytes the hub sends to
the board at that moment ([example file](docs/handoff/examples/nrf54-features-scene-b.json)):

![68 features of scene B](docs/images/features-scene-b.png)

One run of scene C on the hardware, from the Pi's journal: a long gap gives Hold and one LLM call, the quick reversals
that follow give No-Go and the pause of A, and the light ends off.

![Scene C on the hardware](docs/images/scene-c-timeline.png)

## Results on the hardware

Every row is one entry of [experiments/registry.csv](experiments/registry.csv), with its conditions and failures.

| Test | Result |
|---|---|
| Source attribution, A ON → B OFF → A ON × 30 over two Fabrics (`pi-p0-01`) | 90/90 CASE commands attributed, 0 wrong, 0 missing; 10/10 wall-switch presses as LOCAL |
| Group commands (`pi-group-01`) | 5/5 recorded as GROUP, none taken for A or B |
| MQTT broker down for 90 s (`pi-reconnect-02`) | both commands delivered in order after recovery, kept as history, no decision or pause from them |
| Scene B, one run (`pi-scene-b-01`) | No-Go on B after 3.6 s; A's next command paused 10 ms later; light stayed off |
| Scenes combined, one run (`pi-unified-01`) | Hold at a 39.1 s gap, LLM answered wait in 1.284 s; then No-Go and A paused in 7 ms; light ended off |
| nRF54LM20B from the Pi (`pi-nrf-01`) | 20/20 requests, 118 µs per inference, round trip 10.5 ms median, 12 ms max |
| Local LLM on the Pi 5 (`pi-llm-01`) | 1.23 s median per Hold with a saved prompt prefix (2.92 s without), 32/33 test cases correct |

Every Hold answer and every automatic pause recorded with the real light and sensors:

![Hold and pause latencies](docs/images/live-latencies.png)

These are single runs: three rehearsals in a row and the full two-minute stage timing were not measured. The automatic
pause was decided by the rule and safety gates; the model score was recorded but did not decide it.

Repeat-risk model on the synthetic held-out split (762 samples with a known label; 185 with an unknown future left out):

| Predictor | Accuracy | Repeats found | False alarms |
|---|---|---|---|
| Causal rule | 76.4% | 73.0% | 21.9% |
| MLP 68 → 8 → 1, float | 86.6% | 84.6% | 12.3% |
| **Same MLP, int8 TFLite (deployed)** | **84.6%** | **88.0%** | **17.1%** |

The board gives the same score as TFLite on a PC for 947 of 947 held-out inputs (106–124 µs each). These numbers
describe synthetic histories, not a real home; see the [model card](docs/experiments/nrf54-handoff68-n5-draft-v2-model-card.md).

![Scores from the board](docs/images/board-scores.png)

![Errors by situation](docs/images/errors-by-situation.png)

## Repository

```
firmware/
  esp32_s3/               bulb (Matter On/Off light, source hook, traces), pressure_node, lux_node, gpio_smoke
  nrf54lm20_dk/           Zephyr app: USB frames, CRC, Axon NPU inference; axon_n5/ deployed model and board results
model/                    synthetic histories (traceprep), 68 features and labels (handoff68), NumPy training,
                          trained weights (artifacts/), examples/score_vector.py
rpi5/                     hub assembly: live and mock runs, dashboard, test doubles
src/                      hub domain code: trace, matter, gate, model client, agent (Hold LLM), train (export)
configs/                  trace schema, safety policy, hub TOML example, SQLite schema
deploy/                   systemd units, Mosquitto with per-device ACL, udev rule, read-only judge page
scripts/rpi5/             install, preflight, source attribution test (kill_test.py), calibration, LLM bench, relay
tests/                    322 hub tests with the standard library only (mock devices, temporary databases)
experiments/registry.csv  every hardware test with its conditions, result and limits
docs/                     contracts, decisions, model card, design notes; figures/ (scripts) and images/
.github/workflows/        tests.yml: hub, model and Nordic host tests on every push
```

## Reproduce

```bash
python -m unittest discover -s tests                        # hub: 322 tests, standard library only
python -m rpi5.app.simulate                                 # scenes A, B, C with mock devices and a virtual clock

cd model && pip install -r requirements.txt ai-edge-litert
python -m unittest discover -s tests                        # generator, labels, features, training: 86 tests
python scripts/check_reproduction.py                        # regenerate data, retrain, compare: about 30 s
python -m traceprep generate --out data/synthetic_v1 --seed 20261008 --per-family 100
python -m handoff68 prepare --source data/synthetic_v1 --out data/handoff68_n5_draft_v2
python scripts/evaluate_tflite.py --data data/handoff68_n5_draft_v2   # deployed int8 model, held-out split
cd .. && python docs/figures/data_figures.py --data model/data/handoff68_n5_draft_v2   # the data figures
```

The generator and the feature step reproduce the archived training data byte for byte (11 files, SHA-256 checked by
`check_reproduction.py`). Retraining gives the same 8-unit MLP with weights equal to the shipped ones within 1e-15
(8, 16 and 64 units tie on validation, so on some CPUs the selection step names a larger one; the check accepts
that when its lead is at most one validation sample),
and the int8 conversion (`firmware/nrf54lm20_dk/tools/axon_model_export.py`, needs TensorFlow) gives the same score as
the deployed file for all 947 held-out inputs. Firmware builds need ESP-IDF 5.5.5 with esp-matter (ESP32-S3) and
nRF Connect SDK 3.4.0 with the Edge AI add-on 2.3.0 (nRF54LM20B); see [firmware/esp32_s3/](firmware/esp32_s3/README.md)
and [firmware/nrf54lm20_dk/](firmware/nrf54lm20_dk/README.md).

## Use the trained model

[`firmware/nrf54lm20_dk/axon_n5/n5_handoff68_int8.tflite`](firmware/nrf54lm20_dk/axon_n5/n5_handoff68_int8.tflite)
is the model on the board; [`model/artifacts/pc_handoff68_n5_draft_v2/mlp8.json`](model/artifacts/pc_handoff68_n5_draft_v2/mlp8.json)
holds its float weights and normalisation.

```bash
pip install ai-edge-litert
python model/examples/score_vector.py                 # scene B input
#   p_repeat 0.6160   p_q 157   c_q 59   above validation threshold: True
```

`p_q` and `c_q` are the bytes the board returns; the board reported 157 and 59 for the same input (`pi-nrf-01`).
The validation threshold (0.2256) belongs to the model experiment, not to the hub's decision.

## Hardware

- ESP32-S3-DevKitC-1 (N16R8) × 3: Matter On/Off light with a wall switch (GPIO4 output, GPIO5 button), FSR406 pressure
  sensor, BH1750 light sensor. [firmware/esp32_s3/](firmware/esp32_s3/README.md)
- Raspberry Pi 5 (8 GB, Debian 13): Mosquitto, two chip-tool controllers on separate Fabrics, the hub, llama-server.
  [deploy/](deploy/README.md), [scripts/](scripts/README.md)
- nRF54LM20B DK on the Pi's USB: Axon NPU, firmware build `0x402`, model ID `0x61F42F04`.
  [firmware/nrf54lm20_dk/](firmware/nrf54lm20_dk/README.md)

## Citation

See [CITATION.cff](CITATION.cff).

## License and contact

Copyright (c) 2026 Taeyoun Kim, Jinsan Roh and Daegyeong Lee. All rights reserved.
Permission requests: Taeyoun Kim (representative of the rights holders), composedly13@hs.ac.kr. See [LICENSE](LICENSE).

## 한국어 요약

같은 조명을 서로 모르는 두 자동화가 번갈아 켜고 끄는 문제를, 조명이 받은 Matter 명령의 출처(제어기의 패브릭과 인증된 노드, 벽 스위치)를 기록해 가려내고, 이미 들어온 명령은 그대로 둔 채 멈춰도 되는 자동화의 다음 명령만 잠시 멈추는 시스템의 코드입니다.
조명과 센서 펌웨어(ESP32-S3), 라즈베리파이 5 허브, nRF54LM20B 보드에서 도는 반복 위험 모델, 애매한 경우에만 쓰는 로컬 언어 모델, 실물 시험 기록이 들어 있으며, 'AI@Home Matter AX Sprint 2026'에서 팀 딸깍(김태연, 노진산, 이대경)이 만들어 우수상(한국AI스마트홈산업협회장상)을 받았습니다.
실물 시험에서 두 제어기의 명령 90건을 모두 바르게 구분했고(벽 스위치 10/10, 그룹 명령 5/5), 통합 시연 1회에서 Hold 판단은 1.284초, 자동화 A 정지는 7 ms 안에 이루어졌으며, 반복 위험 모델은 합성 시험 자료에서 정확도 84.6%였습니다.
`python -m unittest discover -s tests`로 허브 시험 322개를, `python -m rpi5.app.simulate`로 장비 없는 장면 재현을, `model/`의 명령으로 학습 자료 생성부터 재학습까지 다시 할 수 있습니다.
공개 라이선스가 아니며, 사용하려면 권리자의 허가가 필요합니다(대표 김태연, composedly13@hs.ac.kr).
