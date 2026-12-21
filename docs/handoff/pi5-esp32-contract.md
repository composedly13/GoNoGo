# Contract: Raspberry Pi 5 ↔ ESP32-S3

- Version: **v1.0 — as applied at the finals** · 2026-10-16
- Boundary: Pi 5 hub ↔ ESP32-S3 light, pressure and lux nodes
- Basis: reply of the ESP32 side in PR #11, firmware PR #14, hardware and venue results in #15, the experiment registry
- Decision record: [ADR 0003](../decisions/0003-esp32-pi5-transport.md)

## 1. Links and network

| Path | Applied |
|---|---|
| Pi controllers A/B → light | Matter CASE unicast, separate Fabrics A and B |
| Light → Pi | MQTT QoS 1 Interaction Trace and status |
| Pressure, lux → Pi | MQTT sensor values, used only as automation conditions |
| Pi → nRF54 | USB serial, 68 features of the recent interactions |
| Pi policy | rule gate → safety gate → pause of the next command generation of the linked automation A |

The ESP32 carries out the current Matter command as the standard defines. A is the occupancy ON automation, linked and
pausable; B is the sleep OFF automation, not linked; the physical button OFF is LOCAL. The Pi makes the final Go,
No-Go or Hold decision and applies the safety policy.

- The ESP32 nodes use 2.4 GHz Wi-Fi. The LAN shared with the Pi allows IPv6, mDNS and device-to-device traffic.
- The practice network used the Pi's Wi-Fi; on 15 October the three ESP32 nodes moved to the meeting-room network and
  the Pi received them (#15). A fixed wired link, a dedicated router or a Pi access point is not required.
- The Pi address is managed per installation by DHCP reservation or local settings. Earlier IP addresses and SSIDs are
  not defaults.
- The only MQTT destination is the Pi, port 1883: anonymous access refused, one account and topic ACL per device, user
  name = `device_id`.
- Wi-Fi and MQTT secrets are injected by local build settings outside Git. When the broker address changed, the nodes
  were rebuilt and flashed. Entering a password through the console was not implemented.
- At the venue SNTP used internet NTP. Without UTC sync `time_synced=false`; order and gaps on the device come from
  `boot_id/seq/mono_ms`, and the Pi records its receive time separately.

## 2. Matter, source and wiring

| Item | As recorded at the finals |
|---|---|
| ESP32 SDK | esp-matter release/v1.5 `aeefd294b55a`, connectedhomeip `9c2a63634e88` |
| Pi chip-tool | connectedhomeip `9c2a636` line |
| Firmware | `0.2.1` (PR #14); the venue build changed only the address |
| Light | EP1 On/Off Light, off at boot |
| Controllers | alpha/A `0xA001`, beta/B `0xB001`, separate storage |
| Light node ID | Fabric A `0x1001`, B `0x2001` |
| Source hook | authenticated CASE peer and compressed Fabric ID from the `PreCommandReceived` SubjectDescriptor and the FabricTable |
| Sources | CASE / LOCAL / GROUP kept apart; PASE is not traced, only counted for diagnosis |
| Light output / button | GPIO4 → MOSFET / GPIO5, pull-up, 50 ms debounce |
| Pressure / lux | FSR406 on GPIO1 ADC with 10 kΩ / BH1750 on GPIO8/9 I²C |

The source registry uses the controller settings in the Pi's local `hub.toml` and the registrations in the database.
The key is **Fabric context + authenticated CASE peer node ID**; A or B is never derived from the Fabric index or the
MQTT account alone. Individual automation routines behind one controller node cannot be told apart.

Commands that do not change the state are recorded too. A LOCAL button toggle is recorded with its resulting direction
ON/OFF and `local_input=button_press`. A groupcast is not attributed to an individual controller. The existing Fabrics
stayed valid after the move to the venue Wi-Fi.

## 3. MQTT topics and messages

| Use | Topic | Rate and delivery |
|---|---|---|
| Trace | `gonogo/v1/<device_id>/trace` | one per interaction, QoS 1, no retain |
| Status | `gonogo/v1/<device_id>/status` | 10 s, retain, last will (`online=false`) |
| Pressure | `gonogo/v1/<device_id>/pressure` | 200 ms, QoS 0, no retain |
| Lux | `gonogo/v1/<device_id>/lux` | 200 ms, QoS 0, no retain |

Client ID `gonogo-<device_id>`; device ID `esp32s3-<last 6 hex digits of the MAC, lower case>`. Each account publishes
only to its own topics. The sensors also send status such as `device_id`, `boot_id`, RSSI and `fw_version`.

### Trace fields

One UTF-8 JSON object per message, `schema_version=trace/1`. The required fields of the existing
[schema](../../configs/interaction_trace.schema.json) are kept.

| Field | Meaning |
|---|---|
| `timestamp`, `time_synced` | RFC 3339 UTC and whether it is synchronised |
| `device_id`, `boot_id`, `seq`, `mono_ms` | device, boot, order and monotonic time; `seq` starts at 1 on every boot |
| `source_class`, `source_token`, `auth_mode` | CASE/LOCAL/GROUP; `case:<cfid>:<peer>`, `local:button0`, `group:<cfid>:<group>` |
| `fabric_context`, `fabric_index` | compressed Fabric ID (16 hex) and the index for debugging; null for LOCAL |
| `case_peer_node_id`, `group_id` | 16-hex peer or 4-hex group of that source, otherwise null |
| `command_kind`, `matter_command`, `resolved_target` | ON/OFF/TOGGLE, the original command name, `ep1/OnOff` |
| `pre_state`, `post_state`, `result` | boolean state before and after, SUCCESS or failure |
| `delta_t` | seconds since the previous interaction on the same target, any source; 0 for the first |
| `local_input` | `button_press` for LOCAL, otherwise null |

An ESP32 trace never contains A/B, `p_repeat`, `confidence` or `decision`. Examples: [CASE](examples/trace-case.json),
[LOCAL](examples/trace-local.json), [GROUP](examples/trace-group.json), [status](examples/esp32-status.json).

Sensor messages carry `value`, `seq`, `mono_ms` and more. Pressure is the raw ADC value 0–4095; lux is in lux, or null
on an error. Calibrated thresholds: dark 270 / bright 520 lux, pressure lying 590 / released 300, set from the
[measurements in the demo box on 10 October](../rpi5/sensor-calibration.md); measure again if the mounting changes.
If a sensor value is missing for 10 s or more, the automation condition becomes unknown.

The light's `button_presses`, `output_on`, `last_seq` and `trace_dropped` in status are compared with the received
traces and GPIO results. Being online alone does not mean fresh sensor data or a valid source.

## 4. Delivery guarantees and failures

- QoS 1 duplicates are handled by `(device_id, boot_id, seq)`. PUBACK confirms reception by the broker, not a commit to
  the Pi database.
- The light keeps the last 256 traces until PUBACK. Power loss, reboot and overflow have no complete delivery
  guarantee; gaps and `trace_dropped` are recorded.
- The USB `TRACE {json}` mirror is implemented, but the formal P0 used the counter alternative below.
- A late trace is stored raw and then set aside as history; old records never start a live Hold, LLM call or pause.
- The hub does not use a persistent MQTT session. A trace missed while the hub was stopped is recorded in
  `pi-scene-c-03` of the registry.
- On the final demo path the light state came from traces. Per-controller OnOff subscriptions and the Matter lux
  subscription are left for later hardware verification.

## 5. Kill test results and agreed changes

| Test | Evidence and result |
|---|---|
| A→B→A × 30 | `EXP-2026-10-10-pi-p0-01`: CASE 90/90, 0 misattributed, 0 missing |
| LOCAL | same entry, 10/10 |
| Sender-side check | by prior agreement in #15, `last_seq +100`, `button_presses +10`, `trace_dropped +0` compared with what the Pi received, instead of USB |
| GROUP | `pi-group-01`: 5/5, classified apart from CASE |
| Resending and delay isolation | `pi-reconnect-02`: 2/2, 0 live LLM calls and pauses |
| Venue network | #15, Pi reply on 15 October: seq 1–11 of a new boot in order, A/B CASE, LOCAL and the three decisions seen |

The transport, source, LOCAL and buffer principles E1–E6, E8 and E10–E13 follow the reply of the ESP32 side and the
hardware results. The SDK pin E7 is as in PR #14. The extension fields E14 are implemented in the parser and examples
without changing the required schema. E15, status and source freshness, is split into diagnosis and the Pi's quality
judgement.

S1–S4, S9–S11 and S14 were settled as MQTT sensors at 5 Hz, status and measured thresholds. S5 (subscription) is left
for later verification, S6 (node IDs) and S7 (accounts) are applied, S8 (network) is the venue record, S12 (two
Fabrics) is confirmed, S13 (USB) is replaced by the counters. The early E9 spare board and reset procedure are checked
again at a future re-commissioning.

Basis: [PR #11](https://github.com/jinsan02/gonogo-aihome/pull/11), [firmware #14](https://github.com/jinsan02/gonogo-aihome/pull/14),
[integration #15](https://github.com/jinsan02/gonogo-aihome/issues/15), [registry](../../experiments/registry.csv).
The end of the finals does not mean that every early proposal and later check is complete.
