# nRF54LM20B firmware: repeat-risk inference over USB

A Zephyr application for the nRF54LM20B DK. The hub sends 68 feature bytes in a binary frame over the DK's USB
serial port; the board runs the int8 MLP on the Axon NPU, applies the sigmoid on its CPU and answers with the repeat
risk `p_q` (p_repeat = p_q / 255), the confidence byte `c_q = |2 p_q − 255|` and the inference time. The board does not
control the light and does not decide Go, No-Go or Hold.

| Path | Content |
|---|---|
| `src/main.c` | UART receive ring, frame dispatch, LEDs, button |
| `src/link_core.c` | frame format, INFO, STATUS, PING and INFER handling, error codes |
| `src/n5_axon.c` | Axon NPU inference of the deployed model; `generated/` holds the compiled model header |
| `src/n5_mlp8.c`, `n5_model_weights.h` | the same MLP in C floats (experimental `feature_spec 0xFD` path and host tests) |
| `common/` | shared core and CRC-16/CCITT-FALSE |
| `axon_n5/` | deployed model `n5_handoff68_int8.tflite`, firmware `zephyr-0x402.hex`, golden inputs and board results |
| `validation/` | earlier link and CPU-model checks |
| `tools/` | build, flash, serial and model probes, TFLite export from `model/` |
| `tests/` | host tests of the frame code, client and model export |

## Deployed build

| Item | Value |
|---|---|
| Target | `nrf54lm20dk/nrf54lm20b/cpuapp` |
| SDK | nRF Connect SDK 3.4.0 (toolchain `dcbdc366a1`), Edge AI add-on 2.3.0, Axon compiler 1.5.0 |
| Firmware | build `0x00000402`, `axon_n5/zephyr-0x402.hex`, SHA-256 `d62a9c78…0044e6` |
| Model | MLP 68 → 8 (ReLU) → 1, 561 parameters, int8 TFLite 2,576 bytes, SHA-256 `d42bde58…a36ac13c` |
| Model ID in INFO | `0x61F42F04` (first 4 bytes of the SHA-256 of `mlp8.json`, little-endian) |
| Serial | application UART on the J-Link VCOM, 115200 8N1, no flow control; logs go to RTT only |

`STATUS.models = 2` means the Axon model is loaded. A request for the Neuton engine (`model_select = 1`) returns
`ERROR 6` because no Neuton model is on this build. `feature_spec = 1` is the contract with the hub
([docs/handoff/pi5-nrf54-contract.md](../../docs/handoff/pi5-nrf54-contract.md), Korean); `0xFD` runs the C float MLP
and `0xFE` is a fixed-answer protocol fixture.

## Results

| Check | Result |
|---|---|
| Board vs TFLite on a PC, 947 held-out inputs (`axon_n5/contract-v1-heldout-validation.json`) | 947/947 identical `p_q`, 106–124 µs per inference, no inference error |
| USB from a Windows host (`axon_n5/contract-v1-protocol-validation.json`) | PING 100/100, round trip 4.07 ms mean, 16 ms max; no reset in 5 port reopens |
| From the Raspberry Pi 5 (`pi-nrf-01` in [experiments/registry.csv](../../experiments/registry.csv)) | 20/20 requests, 118 µs, round trip 10.5 ms median, 12 ms max |

After power-up the board answered only after a reset (`pi-nrf-01`); reopening the port does not reset it.

## Build, flash and check

Host tests (no board, no SDK):

```bash
pip install ziglang tensorflow-cpu pyserial      # plus Node.js for the WebAssembly runner
python tools/test_link.py                        # frame, CRC and model core in C: 23/23
python -m unittest discover -s tests             # protocol, client, model export
```

Build with an installed nRF Connect SDK 3.4.0 and the Edge AI add-on:

```bash
west build -b nrf54lm20dk/nrf54lm20b/cpuapp -d build . -- -DZEPHYR_EXTRA_MODULES=<path to sdk-edge-ai-2.3.0>
```

`tools/build.py` and `tools/device.py` do the same with the Windows install paths of the original setup
(`C:\ncs\…`, nRF Connect for VS Code). To flash the shipped firmware instead of a new build, program
`axon_n5/zephyr-0x402.hex` with `nrfutil device program`.

On the Pi (or any host with the DK on USB):

```bash
python3 tools/serial_probe.py --port /dev/ttyACM0 --out /tmp/protocol.json        # INFO, PING, CRC recovery
python3 tools/axon_n5_probe.py --port /dev/ttyACM0 --sweep-test-split --out /tmp/heldout.json
```

The second command needs the held-out features (`model/data/handoff68_n5_draft_v2/`, regenerated as in
[model/](../../model/README.md)); it passes when all 947 inputs answer and the largest `p_q` difference is at most 2.

## Re-export the model

```bash
python tools/axon_model_export.py --out /tmp/axon_n5    # from model/artifacts/…/mlp8.json and model/data/…
```

The normalisation is folded into the first Dense layer, the network ends at the logit (the compiler's sigmoid
approximation could differ by more than 2/255), and inputs are calibrated on the training split only. With a newer
TensorFlow the file bytes differ from the shipped one, but all 947 held-out scores are the same.
