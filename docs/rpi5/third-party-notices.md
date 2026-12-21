# 제3자 구성요소 고지

Pi에서 실행하지만 이 저장소에 **포함하지 않는** 구성요소와 그 라이선스 의무입니다. 발표 자료와 배포 안내에 아래 출처 표기를 넣습니다.

| 구성요소 | 용도 | 라이선스 | 지킬 것 |
|---|---|---|---|
| [LiquidAI LFM2.5-1.2B-Instruct (GGUF Q4_K_M)](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF) | Hold 전용 Small LLM (선정) | [LFM Open License v1.0](https://huggingface.co/LiquidAI/LFM2.5-1.2B-Instruct-GGUF/blob/main/LICENSE) | 연매출 1천만 달러 미만 조건 확인, 라이선스 사본·출처 고지 유지, 수정 시 표시, Liquid AI 상표를 출처 설명 외에 쓰지 않음. 모델 파일은 Pi에서 직접 받고 재배포하지 않음 |
| [Qwen3.5-0.8B](https://huggingface.co/Qwen/Qwen3.5-0.8B) | 예비 Small LLM | Apache-2.0 | 라이선스·NOTICE 유지 |
| [llama.cpp](https://github.com/ggml-org/llama.cpp) | LLM 실행기 (`llama-server`) | MIT | 저작권·라이선스 고지 유지 |
| [connectedhomeip / chip-tool](https://github.com/project-chip/connectedhomeip) | Matter Controller A/B | Apache-2.0 | 라이선스·NOTICE 유지 |
| [Eclipse Mosquitto](https://mosquitto.org/) | MQTT 브로커 | EPL-2.0 / EDL-1.0 | 배포판 패키지 그대로 사용 |

발표 자료 출처 표기 예: "Hold 판단: LFM2.5-1.2B-Instruct (© Liquid AI, LFM Open License v1.0), 실행: llama.cpp (MIT)".

허브 코드 자체는 Python 표준 라이브러리만 씁니다. 이 고지는 법률 자문이 아니며, 상업 조건이 바뀌면 [Small LLM 선정](sllm-selection.md)의 라이선스 검토를 다시 합니다.
