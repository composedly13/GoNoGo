# Sensor thresholds and device health checks

Based on measurements in the demo box on 2026-10-10. Section 5 holds **the measurements inside the demo box and the
values applied**; earlier room-light values and estimates are history only.

## 1. Automation thresholds (`hub.toml` `[automation]`)

| Key | Meaning | Setting | How it is set |
|---|---|---|---|
| `dark_at_or_below_lux` | at or below this "dark" → condition of automation A (occupied + dark + light off) | **270** (measured in the box) | **25%** of the gap between lux p95 with the light off and p05 with it on |
| `bright_at_or_above_lux` | at or above this "bright" (no longer dark) | **520** (measured in the box) | **50%** of the same gap; between the two values the state does not change |
| `lying_at_or_above` | at or above this for `settle_s`: "lying" → condition of automation B | **590** (measured in the box) | **50%** of the gap between the **maximum** of the empty pressure sensor and p05 with the doll lying |
| `up_at_or_below` | at or below this for `settle_s`: "up" | **300** (measured in the box) | **25%** of the same gap |
| `settle_s` | time a pressure state must hold before it changes (against jitter) | 0.5 | longer than the wobble when the doll is put down; increase if the wobble exceeds 0.5 s |
| `sensor_stale_after_s` | without a sensor value for this long the automation stops | 10 | sensors send every 200 ms, so left as is |
| `delay_s` | a command is generated after the condition has held 1.5 s | 1.5 | scenario v1.1 value; changed only for rehearsal timing |

For the empty pressure sensor the **maximum** is used rather than p95: even empty it spikes between 0 and 107, and one
spike must not make "lying".

## 2. Procedure

Measure under demo conditions (inside the box, venue lighting, the real doll). Hold each state for 10 s while the step
runs. Running a step again overwrites the previous value.

```bash
python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor lux --label off
python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor lux --label on
python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor pressure --label empty
python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --sensor pressure --label lying
python scripts/rpi5/calibrate_sensors.py --config ~/gonogo/config/hub.toml --propose
```

- lux `off`: light off, box closed, venue lights on
- lux `on`: light on, otherwise the same
- pressure `empty`: nothing on the pillow, pillow untouched
- pressure `lying`: the doll lying as in the demo; **measure 2–3 positions and keep the lowest result**

Results go to `<state_dir>/calibration/sensors.json`; `--propose` prints only an `[automation]` snippet. `hub.toml` is
edited by a person after checking.

## 3. Pass criteria

| Item | Criterion | If not met |
|---|---|---|
| Lux separation | off p95 < on p05, gap **at least 50 lux** | move the lux sensor towards the light or shade the box |
| Pressure separation | empty maximum < lying p05, gap **at least 300** | adjust the doll's position or weight, or the divider resistor (open item of the ESP32 side) |
| Pressure saturation | lying maximum < 4095 | larger divider resistor for headroom |
| Unusable messages | no null, out-of-range or malformed value in any step | solder the BH1750, check wiring |
| Repeatability | the same step measured 3 times changes the threshold by at most 10% | find the cause (lighting, sensor contact) and measure again |
| Behaviour | with the thresholds applied, scenes A, B and C 3 times each: A generates ON 1.5 s after OFF, B generates OFF after lying, no misfire | adjust the thresholds |

## 4. Device health (`rpi5/app/esp_status.py`)

| Check | Criterion | On the page |
|---|---|---|
| Board offline | last will `{"online": false}` | offline (red) |
| Status lost | no status for more than 30 s (normally every 10 s) | status lost (red) |
| Sensor values lost | no usable value for more than 10 s | sensor values lost (red); the automation stops |
| Sensor fault | last message null, out of range or malformed, or status `sensor_ok: false` | sensor fault (red); start and end logged |
| Pressure short suspected | 4095 held for more than 30 s | warning |
| Sensor messages lost | gaps in the sensor `seq` (QoS 0) | count and share missing |
| Reboot | new `boot_id` | reboots in the last 10 min |
| Switch trace missing | increase of `button_presses` > LOCAL traces received | pressed without a trace: n |
| GPIO output mismatch | `output_on` ≠ light state from traces (status at least 2 s after a change) | GPIO output ≠ OnOff |
| Light → lux | within 2 s after the light changes, lux moves in the same direction by at least `max(5 lux, 5% of the previous value)` | device check ✓/✗; **after measuring, raising it to `light_check_min_delta_lux` from `--propose` (30% of the difference of the on and off medians) is recommended** |
| Device check | time of the last pass of the switch (LOCAL trace), pressure (300 above the lowest value of the last 30 s) and light → lux | all three ✓ right before the demo |

## 5. Measured in the box and applied (2026-10-10, `EXP-2026-10-10-pi-cal-01`)

Inside the box laid out by the ESP32 side, with the real light and sensors, firmware 0.2.0. 10 s per step (50 messages),
no unusable message.

| Step | Min | p05 | Median | p95 | Max |
|---|---|---|---|---|---|
| Lux, light off | 10.8 | 11.7 | 12.5 | 14.2 | 14.2 |
| Lux, light on | 1030.0 | 1030.0 | 1035.4 | 1040.0 | 1040.8 |
| Pressure, empty | 0 | 0 | 0 | 1 | 8 |
| Pressure, doll, run 1 | 1367 | 1370 | 1461 | 1475 | 1481 |
| Pressure, doll, run 2 (used for the calculation) | 1157 | 1163 | 1361 | 1415 | 1453 |
| Pressure, doll, run 3 (deliberately off the sensor, confirmed by the ESP32 side) | 0 | 0 | 0 | 0 | 13 |

**Applied:** `dark_at_or_below_lux = 270`, `bright_at_or_above_lux = 520`, `lying_at_or_above = 590`,
`up_at_or_below = 300` (Pi `hub.toml` and the example settings). The earlier estimate of 2400 would never have seen the
doll (1160–1480) as lying.

**Pass criteria:** lux gap about 1016 lux ✅, pressure gap about 1155 ✅, no saturation ✅, no errors ✅. The zeros of run 3
come from placing the doll **deliberately so that its weight missed the sensor** (issue #15), not from a layout problem;
the demo moves take into account that automation B does not act in such a position.

## 6. One run with the physical inputs (2026-10-10, `EXP-2026-10-10-pi-live-01`)

After the button OFF the lux of 6.7 made A generate a real CASE ON. With the doll on the sensor for about 8 s, pressure 775
(peak 798) passed 590 and B generated a real CASE OFF. After that OFF, lux 14.2 made A generate a CASE ON again. When the
doll was removed the pressure went back to 0. This single run checks the path from sensors through the automations to
Matter commands; it is not a repeated success of scenes A/B/C or a test of the automatic pause. `p0_verified` was still
off then.

From the measurements, the light → lux cross-check should be about `0.3 × (1035.4 - 12.5) ≈ 307 lux` (the code uses
5 lux or 5%).
