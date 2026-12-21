# Model card: handoff68 N5 draft v2 on the nRF54LM20B

**Status:** an experimental candidate trained on synthetic data. The USB link and inference path with the Raspberry Pi
were verified; it is not a product model validated against final team labels or real homes. This card extends the model
record of PR #17 with the evidence from the Pi.

## What is on the board

Firmware build `0x00000402` of the nRF54LM20B DK contains an int8 model for the Axon NPU. The engine code in the answers
is `2 = Axon`, the model ID `0x61F42F04`. No Neuton model is on the board.

The model is not a pretrained model from elsewhere: it is a small MLP trained from initial weights with NumPy on a PC.
**68 inputs → Dense 8 (ReLU) → Dense 1 (logit) → sigmoid score**. The score is the repeat risk `p_repeat`; it does not
control the light or the automations.

| Item | Value |
|---|---|
| Training architecture | 68 → 8 (ReLU) → 1 |
| Trained parameters | 561 |
| Format for Nordic | int8 TFLite converted for Axon |
| File size on the board | 2,576 bytes (about 2.5 KiB) |
| Training | NumPy MLP, Adam, learning rate 0.01, batch 128, L2 0.0001, early stopping on validation |
| Run | at most 200 epochs, 74 run, validation minimum at epoch 44, seed 20261009 |

Axon computes the logit and the firmware applies the sigmoid on the CPU. `confidence` is not a calibrated probability of
being right and must not be read as accuracy.

## Data and labels

All data are **synthetic**; no ESP32 sensor or Matter record from a home was used. The raw events come from a Python
simulator on a PC with seed 20261008 and 100 groups for each of 10 situation families: a single ON, the same command
repeated, the user switching, one controller toggling, slow opposition, pairs of automations that keep reversing or
settle, opposition after a long delay, the user interrupting, records that end early, and pauses. The two pair families
create two episodes with different futures per group, giving 1,200 episodes. The family mix is for development and does
not reflect how often each case occurs in a home.

The raw events were kept and the labels recomputed with the 15 s rule of the N5 review; the history up to every event was
turned into the 68 features. That gives 9,630 examples from 9,630 moments for training, validation and test. The weights
were trained with a separate seed, 20261009. The split is by the 1,000 groups; rows from one episode are not independent
user cases.

| Split | Groups | Rows | Rows with a known label | Rows left out (unknown) |
|---|---:|---:|---:|---:|
| Train | 800 | 7,724 | 6,290 | 1,434 |
| Validation | 100 | 959 | 774 | 185 |
| Test | 100 | 947 | 762 | 185 |

### One training row

Each example is one moment. The model gets the 68 integers (0–127 each) built from the history up to that moment; the
label column holds the outcome of the next 15 s as 0, 1 or null. The 9,630 rows are therefore not 9,630 homes but many
moments of 1,200 synthetic episodes.

The 68 inputs are the last 8 events × 8 values = 64 plus 4 summaries. With fewer than 8 events, the empty slots are 0.

| Part | Content of each value |
|---|---|
| 8 events × 8 | source class (three flags LOCAL/CASE/GROUP), same source as the previous event, resulting ON flag, OFF flag, whether the state actually changed, time since the previous event |
| 4 summaries | share of CASE source alternations in the last 8 events, number of distinct CASE sources, time since the last LOCAL in the last 8 (a fixed value if none), events in the last 30 s |

The CSV holds identification and split metadata, f00–f67 and the label. The JSONL examples store the 68 values (q),
the label with its reason and an example request frame. All values are quantised to integers 0–127 as in the contract.

### File size

The local data bundle has 6 files, 13,288,424 bytes (about 13.3 MB / 12.67 MiB): `samples.jsonl` about 8.06 MB, the
training `features_v1.csv` about 2.59 MB, the raw event stream `episodes.jsonl` about 2.63 MB. The files are not in the
repository; [model/](../../model/README.md) regenerates them byte for byte.

The label rule is the draft `handoff15-n5-review-comment-v2`: a repeat (1) is two successful CASE state changes in a row
within 15 s after the current CASE command, each with a source different from and a direction opposite to the previous
CASE command. Rows whose outcome cannot be settled because observation stops, a LOCAL/GROUP boundary or a pause appears
are unknown. The rule is not a final team agreement, and the data manifest marks the team golden-vector check as not done.

## Performance

All numbers are on the **762 synthetic test rows with a known label**. The second row is the int8 model on the board.

| Evaluated | Threshold | Accuracy | Repeat recall | False-alarm rate |
|---|---:|---:|---:|---:|
| PC float MLP candidate | 0.23 | 86.61% | 84.56% | 12.33% |
| PC int8 TFLite (the same model as on the board) | `p_q ≥ 58/255` (about 0.2256) | **84.65%** | **88.03%** | **17.10%** |

The int8 confusion matrix is TP = 228, TN = 417, FP = 86, FN = 31, so the 90% targeted earlier was not reached. The
threshold is for offline evaluation, not a Go/No-Go/Hold or pause threshold on the Raspberry Pi.

## On the Nordic board

For 947 synthetic held-out inputs sent from a Windows PC over the USB virtual serial port COM3, the `p_q` of the PC int8
TFLite and of the Nordic Axon were **identical for 947/947**: largest difference 0/255, 106–124 µs per inference, no
inference error.

This means that the board computes the same score as the PC, not that it got 947 answers right; the accuracy is the
84.65% above. These 947 requests came from a Windows PC host.

Separately, `EXP-2026-10-10-pi-nrf-01` in `experiments/registry.csv` records the Pi's USB handshake, the golden-feature
match and **20/20** Axon inferences, `infer_us = 118`, round trip **10.5 ms** median and 12 ms maximum.
`EXP-2026-10-13-pi-unified-01` records one integrated run with the real ESP32/Matter, Pi, Nordic and local LLM. Neither
re-measures on the Pi the accuracy on the 762 test rows or the 947-input comparison, and neither is an accuracy in a
real home.

No answer before a reset right after power-up was a known problem of the Pi tests at the time; there is no record of a
fix, so it remains to be checked.

## Identifiers

- Trained model (`mlp8.json`) SHA-256: `042ff461ecd58d290ab3caa4e78f35749d76136d11964eb129f717428585e7c2`
- int8 TFLite SHA-256: `d42bde58d2c90d964e80d6887c48309b94d43593c1dacade3fbec991a36ac13c`
- Board firmware SHA-256: `d62a9c78f7b598746fe1af070f0fdd51891467f72220d7904a2cc78b0d0044e6`
- Board used: nRF54LM20B DK, J-Link `1051870911`, build `0x00000402`

In this repository the training code, the trained weights, the TFLite file, the generated header and the firmware are
included: see [model/](../../model/README.md) and [firmware/nrf54lm20_dk/](../../firmware/nrf54lm20_dk/README.md).
