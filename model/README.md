# Repeat-risk model

Training and evaluation of the small model that runs on the nRF54LM20B. Given the last 8 interactions on a light, it
estimates whether two controllers will keep switching it against each other in the next 15 s. Everything here uses
Python and NumPy; the data are synthetic and regenerated from a seed.

| Path | Content |
|---|---|
| `traceprep/` | generator of synthetic interaction histories (10 situation families), labels, group-wise split, validation |
| `handoff68/` | the 68 features of the hub contract, the 15 s labels, training and selection of logistic and MLP models |
| `learning/` | shared NumPy models and metrics (the first 18-feature experiment also lives here) |
| `artifacts/pc_handoff68_n5_draft_v2/` | trained models; `mlp8.json` is the deployed one; `summary.json` holds every metric |
| `scripts/check_reproduction.py` | regenerates the data and retrains, then compares with the shipped files |
| `scripts/evaluate_tflite.py` | metrics of the deployed int8 file on the held-out split |
| `examples/score_vector.py` | scores one feature vector with the deployed file |
| `tests/` | 86 tests: generator, labels, bundle checks, features, training |

## Data

`traceprep generate` builds 1,000 groups (10 families × 100): one ON after the user's switch, the same command repeated,
the user toggling, one controller toggling, slow opposition, opposing pairs that either keep going or settle,
pairs with a long gap, the user interrupting, records that end early, and records with a pause. The two pair
families give two sessions with different futures from the same past, so the data hold 1,200 episodes and 9,630
moments. Groups are split 80/10/10 before samples are taken, so overlapping records never cross splits. The family
mix is balanced for development and says nothing about how often each case happens in a home.

`handoff68 prepare` turns every moment into the 68 bytes the hub sends to the board and labels it:

- **1** if, within the next 15 s, two successful state changes in a row oppose the previous CASE command in both
  source and direction;
- **0** if the full 15 s were observed without such a repeat and without a pause, the user's switch, a group command or
  a gap in the record;
- **unknown** otherwise (1,804 moments), left out of training and of every metric.

| Split | Groups | Moments | With a label | Repeats |
|---|---|---|---|---|
| Train | 800 | 7,724 | 6,290 | 2,212 |
| Validation | 100 | 959 | 774 | 287 |
| Test | 100 | 947 | 762 | 259 |

## Training and selection

Logistic regression and MLPs with 8 to 128 hidden units, Adam (learning rate 0.01, batch 128, L2 1e-4), at most 200
epochs with early stopping on the validation loss, seed 20261009; normalisation from labelled training samples only.
Checkpoint, threshold and model were chosen on the validation split by the lower of accuracy and repeat recall, then
balanced accuracy, then fewer false alarms and parameters. The 8-unit MLP was selected (74 epochs run, weights of
epoch 44, threshold 0.2256); the test split was not used for any choice.

| Model (test, 762 labelled) | Parameters | Accuracy | Repeats found | False alarms |
|---|---|---|---|---|
| Causal rule | – | 76.4% | 73.0% | 21.9% |
| Logistic | 69 | 86.2% | 84.6% | 12.9% |
| **MLP 8** | **561** | **86.6%** | **84.6%** | **12.3%** |
| MLP 32 | 2,241 | 87.5% | 84.6% | 10.9% |
| MLP 128 | 8,961 | 87.7% | 84.2% | 10.5% |
| MLP 8, int8 TFLite on the board | 561 | 84.6% | 88.0% | 17.1% |

The int8 row uses the float threshold on the quantised score, which finds more repeats and raises more false alarms.
`p_repeat` is not calibrated, and `c_q = |2 p_q − 255|` measures how far the score is from the middle, not a
probability of being right. All numbers describe synthetic histories; the label rule was a draft the team had not
fixed, and no real household data were used. More: the [model card](../docs/experiments/nrf54-handoff68-n5-draft-v2-model-card.md) (Korean).

## Reproduce

```bash
cd model
pip install -r requirements.txt                    # NumPy 2.2.6 (the original run); newer versions give the same result
python -m unittest discover -s tests
python scripts/check_reproduction.py               # about 30 s on 2 CPU cores
#   same      synthetic_v1/episodes.jsonl      (11 data files, all "same")
#   selected mlp8; largest weight difference to mlp8.json 8.9e-16
#   RESULT OK

python -m traceprep generate --out data/synthetic_v1 --seed 20261008 --per-family 100
python -m handoff68 prepare --source data/synthetic_v1 --out data/handoff68_n5_draft_v2
pip install ai-edge-litert
python scripts/evaluate_tflite.py --data data/handoff68_n5_draft_v2
#   accuracy 0.8465   repeats found 0.8803   false alarms 0.1710
```

`data/` is not tracked; the two commands above rebuild it. The training manifest records the hashes of an earlier
revision of three `handoff68` files, so `python -m handoff68 validate --model artifacts/pc_handoff68_n5_draft_v2` stops
with "training code differs"; `check_reproduction.py` shows that the current code still trains the same weights.
The int8 file is made by `firmware/nrf54lm20_dk/tools/axon_model_export.py` (TensorFlow).

## Use the model

```bash
python examples/score_vector.py                    # scene B example input
#   p_repeat 0.6160   p_q 157   c_q 59   above validation threshold: True
python examples/score_vector.py --features 0,0,...  # any 68 values in 0..127
```

The hub builds the same 68 bytes with `src/model/features/spec_v1.py` and sends them to the board.
