# Contracts between the parts

The contracts applied at the finals (15 October 2026). PR and issue numbers refer to the team's working repository
(`jinsan02/gonogo-aihome`).

| Document | Boundary | State |
|---|---|---|
| [pi5-esp32-contract.md](pi5-esp32-contract.md) | ESP32-S3 nodes ↔ Pi hub | v1.0, as applied at the finals; includes the reply in PR #11, firmware PR #14 and the hardware and venue results in #15 |
| [pi5-nrf54-contract.md](pi5-nrf54-contract.md) | Pi hub ↔ Nordic board | USB serial contract and its supplement (PR #10, #13) merged; 20/20 inferences from the Pi |
| [examples/](examples/) | traces, status, Nordic frames | contract examples, not measured data |

## Boundaries as applied

- The ESP32 light carries out the current Matter command and writes the Interaction Trace; the sensors send their
  values over MQTT.
- The Pi builds the 68 features, makes the rule decision, applies the safety gate, lets the Hold LLM choose among the
  allowed actions and adjusts the linked automation A.
- The Nordic board returns the repeat risk and confidence over USB serial. Light control and the final policy stay on
  the Pi.
- A source is the Fabric context plus the authenticated CASE peer. The ESP32 never labels a source A or B.
- Sensor values and the internal occupancy and sleep rules are automation conditions; they do not enter the model
  features or the Hold LLM input.
- The source test (P0) left evidence of CASE 90/90, LOCAL 10/10, GROUP 5/5 and resending 2/2. Instead of the USB
  mirror, device counters agreed by the team were compared.

## Later changes

The code is in the [ESP32 firmware](../../firmware/esp32_s3/README.md), the [Pi assembly](../../rpi5/README.md) and
the [features and Nordic client](../../src/README.md). Contract and format tests are separate from tests on the
hardware, and updating a document does not change a wire field or a database column.

Neuton, a direct UART link and external training tools were not part of the path used at the finals; adopting them
later needs a new agreement.

A contract change updates the review of the parts involved, the examples and the tests together. Adding a compatible
field is a minor version, a breaking change a major one; agreement and hardware verification are recorded separately.
