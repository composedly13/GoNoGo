# ADR 0003: Link between the ESP32-S3 nodes and the Raspberry Pi 5

- Status: **final, as applied at the finals** · summarised 2026-10-16
- First proposed: 2026-10-09, PR #11 (team working repository)
- Category: B — interface refinement for the finals experiment
- Details: [Pi ↔ ESP32 contract](../handoff/pi5-esp32-contract.md)

## Decision as applied

| Boundary | At the finals |
|---|---|
| Light control | separate controllers A and B on the Pi → Matter CASE unicast → ESP32-S3 light |
| Interaction Trace | ESP32 → one Mosquitto broker on the Pi, MQTT QoS 1, no retain |
| Sensors | pressure and lux both over MQTT every 200 ms (5 Hz), QoS 0, no retain |
| Device status | separate status topic, retained, with a last will, every 10 s |
| Policy | the Pi's rule gate and safety gate decide; the ESP32 carries out the current command and writes the trace |
| Source | Fabric context + authenticated CASE peer node ID; LOCAL and GROUP kept apart |
| Wiring | light GPIO4 → MOSFET, LOCAL button GPIO5 |
| Pi ↔ Nordic | USB serial; a direct ESP32 ↔ Nordic link was not part of the finals path |
| Network | IPv6, mDNS and device-to-device traffic on the same LAN; moved to the 2.4 GHz Wi-Fi of the venue's meeting room (#15) |
| Addresses and secrets | local settings and DHCP reservation per installation; passwords and Fabric storage outside Git |

A dedicated router, a wired Pi or a Pi access point were installation options early on. On 15 October the three ESP32
nodes moved to the meeting-room network, and Pi reception, CASE A/B, LOCAL and Go/Hold/No-Go were checked. IP addresses
and SSIDs of a place are not defaults to reuse. Time came from internet NTP at the venue.

## Delivery and evidence on the hardware

- QoS 1 allows duplicates; `(device_id, boot_id, seq)` handles duplicates and gaps. PUBACK is not a confirmation of
  storage in the Pi database.
- The firmware has a USB `TRACE` mirror, but the formal P0 did not use it. As agreed in #15, the device counters
  `last_seq`, `button_presses` and `trace_dropped` before and after were compared with what the Pi received.
- `EXP-2026-10-10-pi-p0-01`: CASE 90/90, no source misattributed or missing, LOCAL 10/10.
- `pi-group-01`: GROUP 5/5, classified separately. `pi-reconnect-02`: buffered resending 2/2, delayed traces kept out of
  live decisions.
- MQTT authentication, IP or MAC never stand in for the CASE source, and an authenticated node is not read as an
  internal routine.
- No-Go never blocks the current Matter command; it only pauses the next command generation of the linked automation A.

## Options not taken and limits

The UDP operation records of another project served as a reference for loss, duplicates and freshness. Its packets,
addresses, Redis, Docker setup and models were not reused, and UDP is not a main path for Go/No-Go traces.

Reception is not fully guaranteed across power loss, buffer overflow or a stopped hub. The hub's MQTT subscription is
not a persistent session, and the registry records a trace lost while the hub was stopped. Per-controller OnOff
subscriptions and the Matter lux subscription are checked later, apart from the path used at the venue.

## Basis

- [PR #11: agreement and calibrated values](https://github.com/jinsan02/gonogo-aihome/pull/11)
- [Issue #15: hardware and venue network records](https://github.com/jinsan02/gonogo-aihome/issues/15)
- [Experiment registry](../../experiments/registry.csv)
