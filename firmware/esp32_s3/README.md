# ESP32-S3 firmware

Three nodes of the demo room. The light carries out every Matter command and records who sent it; the two sensors
feed the conditions of automations A and B on the hub. No node decides Go, No-Go or Hold.

| Folder | Node |
|---|---|
| `bulb/` | #1 Matter On/Off light with a wall switch. Writes an Interaction Trace for every command and press, sends it over MQTT and the USB console |
| `pressure_node/` | #2 ESP-IDF app without Matter. Sends the pressure value over MQTT |
| `lux_node/` | #3 Matter light sensor that also sends the same reading over MQTT (the demo used MQTT) |
| `tools/gpio_smoke/` | wiring check of the light pins without Matter |

## Fixed environment

| Item | Value |
|---|---|
| Board | ESP32-S3-DevKitC-1 compatible, ESP32-S3-WROOM-1 N16R8 (16 MB flash, 8 MB octal PSRAM) |
| ESP-IDF | v5.5.5 |
| esp-matter | release/v1.5, commit `aeefd294b55a` |
| connectedhomeip | `9c2a63634e88` (esp-matter submodule); chip-tool on the Pi is built from the same commit |

On Windows, build inside WSL2 (Ubuntu 24.04); esp-matter supports Windows only through WSL.

## Pins

| Node | Signal | Pin | Behaviour |
|---|---|---|---|
| Light #1 | lamp drive | GPIO4 output | HIGH = on (`GONOGO_BULB_ACTIVE_HIGH`, default y); off level right after boot |
| Light #1 | wall switch | GPIO5 input, internal pull-up | LOW when pressed; falling edge with 50 ms debounce |
| Pressure #2 | FSR406 with 10 kΩ divider | GPIO1 (ADC1 channel 0) | 12 dB attenuation; value rises with pressure (0–4095) |
| Lux #3 | BH1750 SDA / SCL | GPIO8 / GPIO9 | I2C 100 kHz, ADDR unconnected → address `0x23` |

Unused on purpose: GPIO0, 3, 45, 46 (boot straps), 19, 20 (USB), 35–37 (octal PSRAM).

## Source attribution on the light

The light records the source of a command only from what Matter authenticated: the compressed Fabric ID of the
controller's Fabric and the CASE peer node ID (`source_token = case:<fabric>:<node>`), `local:button0` for the wall
switch, or the group for a groupcast command. It never writes A or B; the hub maps sources to automations from its own
registry. The hook never rejects or delays a command and never guesses a source: commands over PASE (during
commissioning) are counted in `pase_commands`, and a command whose Fabric cannot be found is counted in
`source_unresolved` instead of being traced. The hook is in `bulb/main/source_hook.cpp`, the JSON in
`bulb/main/trace_format.c`.

## Device names and MQTT

- `device_id` = `esp32s3-<last 6 hex digits of the MAC, lower case>`; the hub accepts only this form.
- The MQTT user name must equal `device_id`: the broker lets each device publish only under `gonogo/v1/<user>/…` and
  silently drops anything else. The hub side issues one password per device.
- Client ID `gonogo-<device_id>`, keepalive 15 s, last will `{"online":false}` on the `status` topic.
- Broker address, MQTT password and SNTP server (none on the lux node) go in each node's `main/secrets.local.h`, which
  Git ignores; only `secrets.local.h.example` is tracked.

| Topic | Node | QoS | Content |
|---|---|---|---|
| `gonogo/v1/<device_id>/trace` | light | 1 | one message per record; the last 256 are kept until the broker acknowledges them and are resent in order after a reconnect |
| `gonogo/v1/<device_id>/status` | all | 1, retain | every 10 s and right after connecting |
| `gonogo/v1/<device_id>/pressure` | pressure | 0 | every 200 ms: `value` (= `avg`), `raw`, `avg`, `seq`, `mono_ms`, `boot_id` |
| `gonogo/v1/<device_id>/lux` | lux | 0 | every reading (200 ms): `value` (lux, one decimal), `seq`, `mono_ms`, `boot_id` |

`status` holds `online`, `device_id`, `boot_id`, `uptime_s`, `rssi`, `free_heap`, `fw_version` and the node's own fields.
The first `status` after connecting is also printed once on the serial console as `status {json}`.

| Node | Field | Meaning |
|---|---|---|
| light | `fabrics`, `last_seq`, `trace_dropped`, `pase_commands`, `source_unresolved` | Fabric count and trace bookkeeping |
| light | `fabric_ids` | compressed Fabric IDs read from the device's Fabric table (16 upper-case hex digits) |
| light | `button_presses` | wall-switch presses since boot after debounce; each one makes exactly one LOCAL record |
| light | `output_on` | whether GPIO4, read back, is at the on level (not the OnOff attribute) |
| pressure, lux | `sensor_ok`, `sensor_errors` | last reading succeeded; failed readings since boot |

If the access point cannot be read, `rssi` is left out rather than sent as 0. `boot_id` in `pressure` and `lux` equals the
one in `status` of the same boot and tells the hub that `seq` restarted. A failed reading is sent with `value: null`,
never the previous value. A disconnected pressure sensor reads 0 without a read error, so `sensor_ok` does not show it.

## Build and run

Light:

```bash
. ~/esp/esp-idf/export.sh && . ~/esp/esp-matter/export.sh
cd firmware/esp32_s3/bulb
cp main/secrets.local.h.example main/secrets.local.h   # broker address, MQTT password, SNTP server
idf.py -B ~/gonogo-build/bulb build
idf.py -B ~/gonogo-build/bulb -p <PORT> flash monitor
```

Flash and log through the USB-C port marked COM (CH343); the serial console accepts input only there.
The light prints `TRACE {json}` for every OnOff command and switch press and sends the same JSON over MQTT. `timestamp`
is always a UTC string; before SNTP has set the clock, `time_synced` is `false`. The JSON writer can be tested on a PC:

```bash
cd firmware/esp32_s3/bulb
cc -std=gnu11 -Wall -Wextra -Imain -o /tmp/host_trace_format test/host_trace_format.c main/trace_format.c
/tmp/host_trace_format
```

Pressure node (ESP-IDF only, Wi-Fi also in `secrets.local.h`):

```bash
. ~/esp/esp-idf/export.sh
cd firmware/esp32_s3/pressure_node
cp main/secrets.local.h.example main/secrets.local.h   # Wi-Fi, broker address, MQTT password, SNTP server
idf.py -B ~/gonogo-build/pressure_node build
idf.py -B ~/gonogo-build/pressure_node -p <PORT> flash monitor
```

It reads at 20 Hz, sends one message every 200 ms and prints `PRESSURE {json}`. It applies no lying threshold; the hub does.

Wiring check of the light without Matter (`tools/gpio_smoke/`, replaces the app on that board):

```bash
. ~/esp/esp-idf/export.sh
cd firmware/esp32_s3/tools/gpio_smoke
idf.py -B ~/gonogo-build/gpio_smoke build
idf.py -B ~/gonogo-build/gpio_smoke -p <PORT> flash monitor
```

It passes when the lamp toggles every second (`LED ON` / `LED OFF`) and each press prints one `BUTTON` line, even a long press.

## Data model and commissioning values

Light:

- Endpoint 1 = On/Off Light (0x0100) with the clusters of the SDK's `on_off_light`: Identify, Groups, OnOff, Scenes
  Management. No Level Control or Color Control.
- `StartUpOnOff = Off`: the light always starts off after a reboot.
- Discriminator `3840`, passcode `20202021`, VID/PID `0xFFF1`/`0x8000` (SDK test values).
- Wi-Fi credentials are not in the firmware; they arrive during commissioning.

Lux node:

- Endpoint 1 = Light Sensor (0x0106) with Identify and Illuminance Measurement (0x0400).
- Discriminator `3842` (`main/matter_project_config.h`), passcode `20202021`.
- Reads every 200 ms; `MeasuredValue = round(10000 × log10(lux) + 1)`, `0` below 1 lux. The attribute is updated only when
  it moves by 100 or more, or crosses between zero and non-zero; it is null before the first reading and after a failure.
- The same reading goes to MQTT `lux` in plain lux. `main/secrets.local.h` (broker address, MQTT password) must exist
  before building; Wi-Fi comes from commissioning. Subscribing to the Matter attribute from the hub was not tested on
  the hardware.

## Factory reset

The BOOT button is not used. From the serial console:

```text
matter esp factoryreset
```

## Results on the hardware

Light firmware 0.2.1 on two Fabrics: 90 of 90 CASE commands attributed to the right controller, 10 of 10 wall-switch
presses as LOCAL, 5 of 5 group commands as GROUP, and in-order resending after a broker outage
([experiments/registry.csv](../../experiments/registry.csv): `pi-p0-01`, `pi-group-01`, `pi-reconnect-02`).
The contract with the hub is [docs/handoff/pi5-esp32-contract.md](../../docs/handoff/pi5-esp32-contract.md) (Korean).
