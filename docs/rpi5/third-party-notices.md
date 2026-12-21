# Third-party components

Components that run on the Pi but are **not included** in this repository, and their license obligations. Slides and
deployment notes carry the attributions below.

| Component | Use | License | What to keep |
|---|---|---|---|
| [LiquidAI LFM2.5-1.2B-Instruct (GGUF Q4_K_M)](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF) | Hold-only small LLM (chosen) | [LFM Open License v1.0](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF/blob/main/LICENSE) | check the condition of annual revenue below USD 10 M, keep a copy of the license and the attribution, mark changes, use the Liquid AI marks only for attribution; the model file is downloaded on the Pi and not redistributed |
| [Qwen3.5-0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B) | spare small LLM | Apache-2.0 | keep the license and NOTICE |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | LLM runner (`llama-server`) | MIT | keep the copyright and license notice |
| [connectedhomeip / chip-tool](https://github.com/project-chip/connectedhomeip) | Matter controllers A/B | Apache-2.0 | keep the license and NOTICE |
| [Eclipse Mosquitto](https://mosquitto.org/) | MQTT broker | EPL-2.0 / EDL-1.0 | distribution package used as is |

Example attribution in slides: "Hold decision: LFM2.5-1.2B-Instruct (© Liquid AI, LFM Open License v1.0), run with
llama.cpp (MIT)".

The hub code itself uses only the Python standard library. This notice is not legal advice; if the commercial conditions
change, the license review in [choosing the small LLM](sllm-selection.md) is done again.
