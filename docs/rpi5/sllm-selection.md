# Choosing the local small LLM for Hold

Re-selected on 2026-10-09. **Chosen: LiquidAI LFM2.5-1.2B-Instruct (GGUF Q4_K_M, about 731 MB)**, spare: Qwen3.5-0.8B.
The choice came from official model cards and benchmarks, **before measuring on the Pi**. Both models were then measured
on the Pi under the same conditions with [`scripts/rpi5/llm_bench.py`](../../scripts/rpi5/llm_bench.py), with the spare model
or rule-only as the way out if the criteria were not met. The earlier tentative choice (Qwen2.5-1.5B Q4_K_M) stays only for
comparison.

## What the model does and its time budget

- One Hold, only at the first long-gap B OFF of scene C. The model answers one of `wait`/`notify`/`ignore` allowed by the
  safety gate and a reason of at most 40 characters. A llama.cpp JSON schema constraint enforces the format, and the hub
  checks request, scene, deadline and allowed action again.
- **The real margin is about 1.5 s**: 1.5 s after the Hold, A's ON becomes a No-Go that replaces the waiting Hold. 2.5 s is
  the final deadline.
- On the Pi 5 CPU (4 × Cortex-A76), **prompt processing (prefill) dominates the answer time**. The key criteria are
  therefore (1) an architecture with fast CPU prefill, (2) a short prompt, (3) a short output.

## Candidates

| Candidate | Size (Q4) | Instruction following (IFEval) | Architecture and CPU speed | Korean | License | Verdict |
|---|---|---|---|---|---|---|
| **[LFM2.5-1.2B-Instruct](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct)** ([official GGUF](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF)) | Q4_K_M 731 MB | **86.2** | hybrid architecture designed for CPUs; prefill 335 / decode 70 tok/s with llama.cpp Q4_0 on a Snapdragon mobile CPU, 719 MB (model card) | one of 8 officially supported languages | LFM Open License v1.0: commercial use allowed under USD 10 M annual revenue, notice obligations | **chosen** |
| [Qwen3.5-0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B) (2026-02) | about 0.5–0.6 GB | 52.1 | Gated DeltaNet hybrid + vision encoder (text-only use possible), non-thinking by default; no official GGUF (community) | 201 languages | Apache-2.0 | **spare** (smallest, free license) |
| [Qwen3.5-2B](https://huggingface.co/Qwen/Qwen3.5-2B) | about 1.3 GB | 61.2 | same architecture, larger | 201 languages | Apache-2.0 | left out as unlikely to fit 1.5 s |
| [Qwen2.5-1.5B-Instruct](https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF) | 1.12 GB | lower (2024 generation) | about 7–12 tok/s decode reported on the Pi 5 | supported | Apache-2.0 | earlier tentative choice → comparison only |
| [Gemma 4 E2B](https://knightli.com/ja/2026/04/08/gemma4-on-raspberry-pi5-benchmark/) | several GB | — | about 7.8 s to the first token reported on the Pi 5 CPU | supported | Gemma terms | left out (too slow) |

Why: of the candidates up to 2B it has **the highest instruction-following score** (86.2 against 52–61), it is **designed
for CPU inference**, which helps with prefill, the bottleneck on the Pi, it supports Korean officially, and the maker ships
the official GGUF. No public measurement of this model on a Pi 5 was found; the speeds above are from other devices and
were **checked on the Pi**.

## License review (2026-10-09, not legal advice)

Comparing the [LFM Open License v1.0](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF/blob/main/LICENSE) with the
[competition rules](https://linkareer.com/activity/338955), **LFM2.5 can be used in this competition**.

| Question | License text | Our case |
|---|---|---|
| Is prize money "commercial use"? | commercial use = use for direct or indirect commercial advantage or **monetary compensation** | prize money (e.g. KRW 3 M for the grand prize) is possible, so **treated conservatively as commercial use** |
| Condition for commercial use | allowed if the user (and controlling, controlled or jointly controlled entities) has **annual revenue below USD 10 M** | a team of students and individuals is far below → **allowed** |
| Registration or notification | not required | not applicable |
| Obligations when distributing | provide a copy of the license, mark changes, keep attribution and notices, include NOTICE | the model file is not in the repository or the submission and is downloaded on the Pi; attribution in documents and slides |
| Copyright clause of the competition | entrants keep copyright, the organiser uses entries within the stated purpose, **entrants are liable for infringing others' rights** | fine as long as the license conditions are kept; [third-party notices](third-party-notices.md) maintained |

**Check again** if the work is done for a member's employer whose revenue exceeds the limit, if the organiser or partners
redistribute the result with the model commercially after the award, or if later commercialisation approaches USD 10 M of
annual revenue. Then obtain a commercial license from Liquid AI or **switch to Qwen3.5-0.8B (Apache-2.0)**; switching only
changes the model file and `model_id` in the settings.

## Laptop measurements (2026-10-09, llama.cpp b11172, model SHA-256 checked)

| Test | Result |
|---|---|
| Format | valid JSON 21/21 (schema constraint) |
| Latency | prompt about 182 tokens, **median 0.67 s / max 0.72 s**, first call 0.75 s (x86 laptop, 4 threads; not Pi numbers) |
| Cache | with the hybrid architecture the whole prompt is processed again for every request (the checkpoint option does not reuse it) → **prompt length is latency** |
| Answers (first prompt v1) | scene C → `wait` ✓, but **`wait` in every case**. "14/21 agreement" came from repeating 3 questions (same answers at temperature 0), and most expected answers were wait |
| Server failure | server killed → Hold falls back to `wait` immediately without a call; restart → normal after warm-up |
| Whole demo | mock room + real LFM: scene C Hold → LFM `wait` in 0.7 s → No-Go pauses A |

### Improving accuracy (2026-10-09, laptop, synthetic questions)

**Expected answers v2 (`hold-spec-v2`)**: two or more reversals → `back_and_forth`/`notify`, otherwise `one_change`/`wait`.

`undoes_person → notify` of v1 was dropped. The rule creates a Hold only with two CASE commands after a LOCAL, so the
automation in between **always** undid the person's action, which made this pattern true for every Hold with a LOCAL. It
also contradicted the expected answer for scene C (`wait`).

**Prompt length experiment** (33 questions: 18 wait / 15 notify)

| Prompt | Tokens | Action accuracy | Share of notify found | Median latency |
|---|---|---|---|---|
| facts only | 117 | 0.55 | 0.00 | 0.54 s |
| v1 (event + facts + 3 patterns) | 183 | 0.58 | 0.07 | 0.70 s |
| + Tiny AI value | 168 | 0.55 | 0.00 | 0.66 s |
| **facts + 2 examples (v2, adopted)** | **175** | **1.00** | **1.00** | **0.64 s** |
| short instruction + 2 examples | 143 | 0.91 | 0.80 | 0.60 s |
| 3 examples + long explanation + Tiny AI | 405 | 1.00 | 1.00 | 1.22 s |

- **What changed the accuracy was the two examples, not the length.** Length only adds latency (about 2.4 ms per token on
  the laptop).
- **The Tiny AI value (p = 0.15/0.95) did not change a single answer**, not even with the instruction "consider notify at
  0.8 or above". It is therefore left out of the prompt.
- **v2 checks**
  - `llm_bench.py`: 33 questions × 2 → accuracy 1.00 (wait 36/36, notify 30/30), median 0.64 s, max 0.70 s.
  - 10 unseen situations (TOGGLE, 5.5 s and 119 s gaps, a LOCAL in the middle and so on): 10/10.
  - Scene C in the mock room: `wait`, 0.6 s.

**Conclusion for the design**
- The expected answer depends on one fact (the number of reversals), so under this criterion **the LLM gives the same
  answers as the rule (`reference_answer`), not better ones.**
- The value of the LLM is a safe answer within the allowed choices and a fixed explanation. Any gain over rule-only is
  measured separately in V10 from the export labels (whether repeats actually followed a Hold) and not overstated.
- The model writes no free sentences (pattern code → fixed Korean sentence); the hub computes the facts.

## Speeding up inference (2026-10-09, laptop measurements + Pi estimate)

The model is **loaded once and stays in memory**; the fixed part of the prompt is **computed once and saved**.

| Step | What it does | Effect |
|---|---|---|
| Stay in memory | `--load-mode mmap+mlock`, `LimitMEMLOCK=infinity` | the model (about 0.7 GB) is never paged out or swapped; the first Hold does not wait for the disk |
| Warm-up | every time the server (re)starts, `LlmSupervisor` prepares the fixed state and makes one Hold-shaped call | the first Hold already takes the fast path |
| Reuse the fixed state | `LlamaServerBackend.prepare()` processes the system prompt and examples (about 141 tokens) once and saves them to `/run/gonogo-llm` (RAM, about 1.9 MB); each Hold restores it and processes only the facts line | **input processed: 175 → 34 tokens** |
| On failure | without the save path, or if restoring fails, the normal chat path gives the same answer; after a failed restore the supervisor rebuilds the state | same accuracy, only slower |

Because LFM2 is a hybrid architecture, llama-server's ordinary cache cannot reuse an earlier computation that shares only
the beginning. The state computed **exactly up to the end of the fixed part** is therefore saved and restored.

**Laptop results** (LFM2.5-1.2B Q4_K_M, bench 33 questions × 2)

| Path | Input processed | Median / max latency | Accuracy |
|---|---|---|---|
| normal path | 175 tokens | 0.625 s / 0.672 s | 1.00 |
| **reusing the fixed state** | **34 tokens** | **0.312 s / 0.344 s** | 1.00 |
| scene C Hold in the mock room | 34 tokens | 0.6 s → **0.28 s** | `wait` ✓ |

### Measured on the Pi 5 (2026-10-10, registry `EXP-2026-10-10-pi-llm-01`)

**Conditions**
- Pi 5 8 GB, Debian 13, NVMe.
- llama.cpp b11172 built on the Pi (GCC 14, `GGML_NATIVE`, 5 min 15 s).
- `-t 4 -fa on`, SafeWave stopped.
- Started by hand, so mlock was not active (user limit 8 MB; systemd `LimitMEMLOCK` solves it).

| Measurement | Result |
|---|---|
| `llama-bench` prompt processing | pp34 78 / pp175 **81.6** / pp512 80.7 tok/s (about 2% slower without fa) |
| `llama-bench` generation | tg16 **16.3** / tg128 15.7 tok/s |
| bench, normal path (175 tokens) | median **2.92 s**, max 3.11 s → 1/33 within 2.5 s; almost every Hold would time out to wait |
| **bench, reusing the fixed state (34 tokens)** | median **1.23 s**, max **1.42 s** → **33/33 within 1.5 s**, accuracy **0.97** (wait 18/18, notify 14/15; the one miss, 3 reversals with a 90 s gap → wait, is on the safe side) → **passed** |
| Temperature and power | 71 °C during the run, `throttled=0x0` |

Compared with the estimate (about 100 tok/s prompt processing, about 10 tok/s generation), prompt processing was slower
and generation faster. The conclusion is the same: **only with the reused fixed state does the Pi fit the scene C budget
(1.5 s).**

**Estimate made beforehand (for reference)**: no public Pi measurement of the 1.2B model existed. Scaling Liquid AI's
published Pi 5 numbers for the 230M model (prompt 523 / generation 42 tok/s) by size gives about 100 tok/s prompt and
about 10 tok/s generation.
- Normal path: 175/100 + 13/10 ≈ **3.0 s** (2.4–3.8); likely beyond the 2.5 s deadline.
- Fixed state reused: 34/100 + 13/10 + restore ≈ **1.7 s** (1.3–2.1); within the deadline, at the edge of the 1.5 s budget.

The bottleneck is now **the 13 output tokens**. A one-word output (accuracy 0.79) and pattern names only (0.55) lose
accuracy and are not used. To go faster, measure on the Pi and choose between:
- Q4_0 quantisation, which is repacked into a layout optimised for ARM (downloading the file needs approval);
- the spare model Qwen3.5-0.8B, whose accuracy has to be checked again with the bench.

## Settings applied

| Item | Value | Why |
|---|---|---|
| Runner | llama.cpp `llama-server`, `127.0.0.1:8080` only | a process separate from the hub, not exposed |
| Service | [`gonogo-llm.service`](../../deploy/rpi5/systemd/gonogo-llm.service): llama.cpp **b11172** pinned, `--threads 4 --threads-batch 4 --ctx-size 1024 --parallel 1 --load-mode mmap+mlock --flash-attn on --slot-save-path /run/gonogo-llm` | one Hold at a time, resident in memory, fixed state reused |
| Operation | `LlmSupervisor`: health every 5 s, one warm-up when ready, 30 s block after 3 failures in a row, one Hold at a time | compatibility and error handling |
| Prompt | `hold-prompt-v2`: system (2 patterns → action guidance + 2 examples) + one facts line computed by the hub (reversals, gap, human input), about 175 tokens; the bench records the prompt fingerprint (hash) | examples decide accuracy, length decides latency; no controller identity, sensor values or Tiny AI value |
| Output | JSON schema `{pattern: enum, action: enum}`, `temperature 0`, `max_tokens 32`; the reason on the page is a fixed Korean sentence per pattern | enforced format, no free sentences |
| Settings | `llm.model_id = "lfm2.5-1.2b-instruct-q4_k_m"` in `configs/rpi5/hub.example.toml` | model identified in records and on the page |

## Gate for the measurement on the Pi (V8)

1. After the P0 source kill test, prepare the model file and `llama-server` with approval (this repository downloads nothing).
2. With the hub, Matter A/B, MQTT and the page running: `python scripts/rpi5/llm_bench.py --model-id lfm2.5-1.2b-q4_k_m --passes 3`, then the same for Qwen3.5-0.8B.
3. Pass criteria:
   - **every answer allowed (valid JSON)**
   - **action accuracy at least 0.90** (33 questions, expected answers v2); the share of notify found is checked separately
   - **maximum below 2.5 s**
   - the share within the scene C margin (**below 1.5 s**), total RSS, swap and temperature are recorded too
   - repeated whenever the prompt or model changes, with results and the prompt fingerprint in the registry
4. If LFM2.5 misses 1.5 s and the 0.8B model makes it, switch to the spare. If neither keeps 2.5 s, switch the LLM off and
   show rule-only (Hold → `wait`) as it is. If V10 finds no added value over rule-only, no need for the LLM is claimed.

The speeds and scores in the candidates table are quoted from public material, not measured in this project; this
project's measurements are in the laptop and Pi sections above.
