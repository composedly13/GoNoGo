# 계약: Raspberry Pi 5 ↔ nRF54LM20B

- 버전: **v1.0 + 보완 (Part 2·3 내용 합의, 후속 PR에서 Part 3 승인 대기)** · 작성 2026-10-08 / 보완 2026-10-09
  - 2장 전송: [ADR 0002](../decisions/0002-pi5-nrf54-link.md)에 따라 USB 가상 시리얼로 변경
  - 3장 프레임, 5장 특징, 6장 출력: Part 3 검토(F1~F9, confidence)를 반영해 확정안으로 정리
  - 이전 버전: v0.1 (제안) · 2026-10-06, commit `aeda53a`
  - [PR #10](https://github.com/jinsan02/gonogo-aihome/pull/10)은 병합됐고 Part 3가 [보완안에 댓글로 동의](https://github.com/jinsan02/gonogo-aihome/pull/10#issuecomment-6073941694)했습니다. 이 댓글로 **인터페이스 내용은 Part 2·3 간 합의**로 기록합니다. 기존 formal review 표시는 `CHANGES_REQUESTED`였으며, 보완은 후속 PR(`docs/nrf54-contract-v1.1`)로 올립니다. 실물 시험 완료로 취급하지 않습니다.
- 경계: Part 2 (Pi 5, 허브) ↔ Part 3 (nRF54LM20B, Tiny AI)
- 표기: `[기준선]` 이미 정해짐 · `[합의]` v1.0에서 Part 2·3가 합의한 내용 (Part 3 승인으로 확정) · `[제안]` 합의 필요 · `[확인]` 실물·SDK 검증 필요

```text
Pi 5 (Part 2)                                                   nRF54LM20B (Part 3)
 Recorder ─▶ Feature Builder ── ③ INFER_REQ (USB 가상 시리얼) ──▶ frame_codec ─▶ Neuton (CPU)
                 │                                                            └▶ LiteRT (Axon NPU)
 Gate ◀──────────┴──────────── ③ INFER_RESP ◀──────────────────── p_repeat · confidence · infer_us
  └ 150ms 안에 응답이 없으면 Pi fallback 모델 (같은 특징 벡터)
 데이터셋 export (Git 밖) ───────── 학습 ─────────▶ model.h / Neuton 모델 ─▶ 펌웨어
```

---

## 1. 역할 경계

| # | 항목 | 내용 | 구분 |
|---|---|---|---|
| 1.1 | Tiny AI 출력 | `p_repeat`(반복 위험)와 `confidence` | [기준선] |
| 1.2 | 판정 위치 | Go·No-Go·Hold 판정과 기준값은 **Pi(`src/gate`)**에 있습니다. nRF54는 숫자만 돌려줍니다 | [기준선] 판정 분리 · [합의] 위치 |
| 1.3 | 특징 계산 위치 | **Pi가 계산**하고 nRF54는 받은 벡터로 추론만 합니다. CPU 모델, NPU 모델, Pi fallback이 같은 입력을 받아야 비교가 공정하기 때문입니다 | [합의] |
| 1.4 | Matter 여부 | nRF54는 Matter 기기가 아닙니다. Thread 경로는 이번 범위 밖입니다 | [기준선] 분리 시연 허용 · [제안] 범위 |
| 1.5 | AI 전에 할 일 | Source Kill Test 통과 전에는 AI 작업을 우선하지 않습니다. 그 전에는 프로토콜과 mock만 준비합니다 | [기준선] |

## 2. ③ 전송: USB 가상 시리얼

근거와 대안 비교는 [ADR 0002](../decisions/0002-pi5-nrf54-link.md)에 있습니다. BLE NUS(v0.1)는 확장안으로 옮겼습니다.

| # | 항목 | 내용 | 구분 |
|---|---|---|---|
| 2.1 | 케이블 | DK의 **디버거(J-Link) USB 포트 ↔ Pi 5 USB 포트**, 허브를 거치지 않음. 전원도 같은 케이블로 공급 | [제안] ADR 0002 |
| 2.2 | 장치 이름 | udev 규칙으로 DK 시리얼 번호 → `/dev/gonogo-nrf` 고정 | [제안] |
| 2.3 | 사용할 포트 | DK가 내놓는 가상 시리얼 중 **앱 UART가 연결된 포트** | [확인] Part 3 |
| 2.4 | 포트 열 때 리셋 | Pi가 포트를 열 때 DK가 리셋되는지 | [확인] Part 3 |
| 2.5 | 시리얼 설정 | 115200bps, 8N1, 흐름 제어 없음 (안정되면 1Mbps 검토) | [제안] |
| 2.6 | 로그 분리 | **프로토콜 포트에 로그를 섞지 않음.** 디버그 로그는 RTT 또는 다른 포트 | [제안] |
| 2.7 | 시작 절차 | ① 포트를 연 뒤 `GET_INFO` → `INFO` 확인 ② `PING` → `STATUS`의 `feature_spec`이 Pi와 다르면 AI 경로를 끄고 fallback ③ 이후 4.6 | [제안] |
| 2.8 | 표시 LED | DK LED1 = 요청 수신 대기, LED2 = 추론할 때 깜빡임 | [제안] |

### 2.9 공유된 진단 결과와 남은 검증

Part 3의 [PR 리뷰](https://github.com/jinsan02/gonogo-aihome/pull/10)에 따르면 Windows의 `gonogo-nordic-base 0.1.0`, nRF54LM20B/PCA10184에서 앱 UART는 **COM3 / VCOM 1**이었습니다. 115200bps·8N1·흐름 제어 없음, DTR=true/RTS=false로 포트를 5회 다시 열었을 때 uptime/버튼 카운트가 유지됐고 진단 PING은 10/10 통과했다고 보고했습니다. 이는 팀원 보고이며 이번 문서 작업에서 재시험하지 않았습니다.

- 현재 펌웨어는 **ASCII 진단 프로토콜이며 AI 미탑재**입니다. 이 결과는 3장 `0xA5` 바이너리 프레임이나 모델 추론의 성공 증거가 아닙니다.
- Windows COM3를 Pi 장치 이름으로 하드코딩하지 않습니다. Pi 앱 UART 매핑·port-open reset, 바이너리 PING/INFO/INFER 응답은 미검증입니다.
- J-Link 실제 serial은 해당 리뷰/로컬 장치 설정에서 관리하고 배포 예시에 복제하지 않습니다.

## 3. 프레임 형식 `[합의]`

### 3.1 공통 구조

```text
+------+-----+------+--------+--------+-----------+--------+
| 0xA5 | ver | type | req_id |  len   |  payload  | crc16  |
|  1B  | 1B  |  1B  | u16 LE | u16 LE |  len B    | u16 LE |
+------+-----+------+--------+--------+-----------+--------+
 off 0   1     2      3..4     5..6     7..6+len    7+len..8+len
```

| 항목 | 정의 |
|---|---|
| 바이트 순서 | 2바이트 이상 정수는 모두 **리틀엔디언** |
| `ver` | `0x01` |
| `req_id` | Pi가 0부터 1씩 올리고 65535 다음은 0. 응답은 요청의 `req_id`를 그대로 돌려줌 |
| `len` | payload 길이(바이트). 헤더 7바이트와 CRC 2바이트는 포함하지 않음 |
| CRC 종류 | CRC-16/CCITT-FALSE: 다항식 `0x1021`, 초기값 `0xFFFF`, 입출력 반전 없음, 최종 XOR `0x0000`. 확인값 `"123456789"` → `0x29B1` |
| CRC 범위 | **`ver`(오프셋 1)부터 payload 끝까지.** `0xA5`는 포함하지 않음 |
| CRC 위치 | 프레임 **마지막 2바이트**, 리틀엔디언 |
| 최대 길이 | 프레임 전체 244바이트 이하 (`len ≤ 235`). USB에는 제한이 없지만 BLE 확장안과 맞추기 위해 유지 |
| 재동기화 | 수신 쪽은 `0xA5`를 찾아 헤더와 `len`만큼 읽고 CRC를 확인. CRC가 틀리면 처음 `0xA5` 다음 바이트부터 다시 찾음 |

### 3.2 메시지

| type | 이름 | 방향 | payload (순서대로) | 크기 |
|---|---|---|---|---|
| `0x01` | INFER_REQ | Pi → nRF | `feature_spec u8` (=1) · `model_select u8` (0 기본, 1 Neuton, 2 Axon, 3 둘 다) · `n u8` (=68) · `features int8[n]` (5장) | 71B |
| `0x81` | INFER_RESP | nRF → Pi | `status u8` (**성공 응답은 항상 0**) · `count u8` · `count`개의 기록 [`engine u8` · `p_repeat u8` · `confidence u8` · `reserved u8` (=0) · `infer_us u32`] | 2 + 8×count |
| `0x02` | PING | Pi → nRF | 없음 | 0B |
| `0x82` | STATUS | nRF → Pi | `proto u8` · `feature_spec u8` · `n_features u8` · `models u8` (bit0 Neuton, bit1 Axon) · `uptime_s u32` · `infer_count u32` · `error_count u16` | 14B |
| `0x03` | GET_INFO | Pi → nRF | 없음 | 0B |
| `0x83` | INFO | nRF → Pi | `fw_build u32` · `neuton_model_id u32` · `axon_model_id u32` (학습 산출물 해시의 앞 4바이트) | 12B |
| `0xEE` | ERROR | nRF → Pi | `code u8` · `detail u8` (문제가 된 요청의 type, 모르면 0) | 2B |

- **`engine`**은 추론을 실행한 엔진입니다: `1` Neuton (CPU), `2` LiteRT (Axon NPU). 어떤 학습 결과물인지는 INFO의 모델 식별자로만 구분합니다 (v0.1의 응답 필드 `model_id`를 이름만 바꿈, 바이트 배치는 같음).
- **`count = 2`(두 엔진 모두 응답)일 때** Pi는 설정한 기본 엔진의 기록을 화면·판정 참고값으로 쓰고, 다른 엔진 기록은 비교(N10, V9)용으로만 저장합니다. 기본 엔진 기본값은 Axon, Axon 모델이 없으면 Neuton입니다. `[제안]` 2026-10-09
- 출력 값의 표현은 6장에 있습니다.

### 3.3 오류 처리

| 상황 | nRF 동작 | Pi 동작 |
|---|---|---|
| **CRC가 정상**인 요청을 처리하지 못함 | ERROR 프레임 (`req_id`는 요청 값) | 그 요청은 fallback으로 판단 |
| **CRC 오류** (F8의 예외) | **응답하지 않고 폐기**, 재동기화 | 150ms 타임아웃 → fallback |
| 처리 성공 | INFER_RESP, `status = 0` | nRF 결과 사용 |

**ERROR 코드:** `2` 지원하지 않는 `ver` · `3` 길이 오류 · `4` 알 수 없는 type · `5` `feature_spec` 불일치 · `6` 요청한 모델 없음 · `7` 처리 중(동시 요청). 코드 `1`(CRC 오류)은 위 규칙에 따라 보내지 않으며 번호만 예약합니다.

### 3.4 예시 (CRC 검증: `tests/test_handoff_examples.py`)

| 내용 | 바이트 |
|---|---|
| PING, req_id 1 | `A5 01 02 01 00 00 00 87 79` |
| STATUS (spec 1, 특징 68개, 두 모델, 가동 3600초, 추론 1200회, 오류 0) | `A5 01 82 01 00 0E 00 01 01 44 03 10 0E 00 00 B0 04 00 00 00 00 F5 DF` |
| INFER_REQ 시험용 (spec `0xFE`, Neuton, 특징 4개 `127 0 64 100`), req_id 42 | `A5 01 01 2A 00 07 00 FE 01 04 7F 00 40 64 35 11` |
| INFER_RESP (Neuton, `p_repeat` 217 ≈ 0.851, `confidence` 179 ≈ 0.702, 412µs) | `A5 01 81 2A 00 0A 00 00 01 01 D9 B3 00 9C 01 00 00 67 E8` |
| ERROR (지원하지 않는 `ver`, type 0x01) | `A5 01 EE 2A 00 02 00 02 01 A7 74` |

v0.1의 INFER_RESP 예시(`confidence` 166, CRC `E2 B1`)는 6.3의 공식과 맞지 않아 위 값으로 고쳤습니다. `feature_spec = 0xFE`는 프로토콜 시험 전용이며, nRF54는 이 값에 고정 응답을 돌려줘도 됩니다.

## 4. 시간과 재시도

| # | 항목 | 내용 | 구분 |
|---|---|---|---|
| 4.1 | 동시 요청 | 한 번에 하나. 응답을 받거나 타임아웃이 나야 다음 요청을 보냅니다 | [합의] |
| 4.2 | Pi 타임아웃 | **150ms**. 넘으면 재시도하지 않고 Pi fallback으로 판단하며 `ai_source = "fallback"`을 남깁니다 | [합의] |
| 4.2a | fallback이 없을 때 | 검증된 Pi fallback 모델이 **설정돼 있을 때만** `ai_source = "fallback"`과 수치를 씁니다. 없으면 `ai_source = "unavailable"`로 기록하고 `p_repeat`·`confidence`를 비워 둡니다(값을 만들지 않음). 판정은 Pi Rule로 계속합니다 | [제안] 2026-10-09 |
| 4.3 | 늦은 응답 | `req_id`가 맞지 않거나 타임아웃 뒤 도착하면 버립니다 | [합의] |
| 4.4 | nRF 처리 시간 | 추론 1회는 20ms 이하를 목표로 합니다 (측정 후 조정) | [제안] [확인] |
| 4.5 | 측정 | nRF는 `infer_us`(입력 준비부터 출력까지, 전송 제외), Pi는 왕복 `rtt_ms`를 기록합니다. 둘을 분리해야 NPU 이득과 전송 지연을 따로 볼 수 있습니다 | [합의] |
| 4.6 | 상태 확인 | Pi는 5초마다 PING. 3번 연속 응답이 없으면 포트를 다시 열고, 그동안은 fallback | [제안] |
| 4.7 | AI 끄기 | `hub.toml`에서 AI 경로를 끄면 Rule만으로 동작합니다. 시연 중 문제가 생기면 이 스위치로 대응합니다 | [제안] |

## 5. 특징 벡터 `feature_spec = 1` `[합의]`

Part 2와 Part 3가 **같은 정의**를 씁니다. Pi의 Feature Builder 구현이 기준이고, 학습 데이터도 이 구현으로 만듭니다. 정의를 바꾸면 `feature_spec`을 올립니다.

### 5.1 입력 범위와 기준
| 항목 | 정의 |
|---|---|
| 기록 범위 | **같은 기기(`device_id`)·같은 부팅(`boot_id`)·같은 대상(`resolved_target`)**의 Interaction만 사용. 부팅이 바뀌면 기록을 새로 시작 |
| 창 | 최근 **K = 8**개 Interaction, **오래된 것부터** 슬롯 0~7. **슬롯 7이 현재(요청을 만든) Interaction** |
| 시각 | 모든 시간 계산은 기기 단조 시계 `mono_ms` 기준. 기준 시각은 **현재 Interaction의 `mono_ms`** |
| 기록 부족 (F2) | 실제 기록이 8개보다 적으면 **앞쪽 슬롯 전체를 0**으로 채움. 실제 기록은 `is_local`·`is_case`·`is_group` 중 **정확히 하나가 1**(전송 바이트 127)이라 0 채움과 구분됨 |

### 5.2 Interaction 하나당 8개 (슬롯 i = 0..7, 인덱스 `8i + j`)
| j | 이름 | 값 (0~1) |
|---|---|---|
| 0 | `is_local` | `source_class = LOCAL`이면 1 |
| 1 | `is_case` | `source_class = CASE`이면 1 |
| 2 | `is_group` | `source_class = GROUP`이면 1 |
| 3 | `same_source_as_prev` | 바로 앞 슬롯의 `source_token`과 같으면 1. **창 안 첫 실제 기록은 0** (F3) |
| 4 | `dir_on` | 결과 방향이 ON이면 1. `command_kind`가 ON이면 ON, OFF면 OFF, **TOGGLE이면 `post_state`로 결정** (F4) |
| 5 | `dir_off` | 결과 방향이 OFF이면 1 |
| 6 | `state_changed` | `pre_state ≠ post_state`이면 1 |
| 7 | `log_dt` | `min(1, log2(1 + delta_t) / 6)`, `delta_t`는 Trace의 초 단위 값 |

### 5.3 창 전체 요약 4개
| 인덱스 | 이름 | 값 (0~1) |
|---|---|---|
| 64 | `alternations` | 창 안 **CASE 기록만 순서대로 추려** 이웃끼리 `source_token`이 다른 횟수 ÷ 7 (F5). **출처 교대량일 뿐 ON/OFF 반복을 확정하는 값이 아님** |
| 65 | `distinct_case_sources` | 창 안 서로 다른 CASE `source_token` 수 ÷ 4, 최대 1 |
| 66 | `since_last_local` | 창(최근 8개) 안의 마지막 LOCAL부터 현재까지의 초 `s`로 `min(1, log2(1 + s) / 8)`. **창 안에 LOCAL이 없으면 1** (F6) |
| 67 | `rate_30s` | 현재 시각 기준 최근 30초 안의 Interaction 수(현재 포함, **8개 제한 없이** 같은 기기·부팅·대상 전체) ÷ 16, 최대 1 (F6) |

### 5.3a 골든 입력 예시

[`examples/nrf54-features-scene-b.json`](examples/nrf54-features-scene-b.json): 장면 B(LOCAL OFF → A ON +1.5초 → B OFF +3.0초)의 기록, 68바이트 특징 벡터, 그대로 보낼 INFER_REQ 프레임(req_id 7). Pi Feature Builder 출력이며 nRF 펌웨어의 입력 처리·프레임 수신 시험에 씁니다. 가상의 계약 예시이고 측정 데이터가 아닙니다. `[제안]`

### 5.4 양자화 (F1)
- 각 값 `x ∈ [0, 1]`을 `q = min(127, floor(x × 127 + 0.5))`로 int8에 넣습니다. 전송 값은 0~127만 씁니다.
- 총 **N = 68**바이트, 순서는 인덱스 0~67.
- 모델 입력 양자화 파라미터: scale `1/127`, zero point `0`.
- Python의 `round()`(짝수 쪽 반올림)나 C의 `roundf`를 쓰지 않고 위 식을 그대로 씁니다.

### 5.5 넣지 않는 것
A/B 라벨, Controller의 내부 Routine, 재실·어두움·수면·조도·압력 같은 숨겨진 자동화 정보. 출처는 "직전과 같은가"와 "몇 개인가"로만 표현해서, 특정 Controller 이름을 외우는 모델이 되지 않게 합니다. `[기준선]` 숨겨진 정보 분리

## 6. 출력 의미 `[합의]`

| # | 항목 | 내용 |
|---|---|---|
| 6.1 | `p_repeat` | 현재 Interaction 이후 반복이 이어질 확률 추정값. 전송 값 `p_q = min(255, floor(p × 255 + 0.5))`, 실제 값 `p_q / 255` |
| 6.2 | 학습 라벨 | 현재 Interaction 이후 **15초 안에**, 같은 기기·부팅·대상에서 **바로 앞 CASE 명령과 출처가 다르고 방향도 반대인(ON↔OFF)** 상태 변화 CASE 명령이 **2건 이상** 확인되면 `repeat = 1`. 0/null과 비교 경계는 아래 보완안을 따르며 Part 3 재검토 대상입니다. Recorder 기록으로 `src/train`에서 계산 |
| 6.3 | `confidence` | v1 정의: **`c_q = abs(2 * p_q - 255)`**. `p_hat = p_q / 255`, `c_hat = c_q / 255`이면 **`c_hat = abs(2 * p_hat - 1)`**이 정확합니다. 전송 `c_q`는 1~255의 홀수이며 0은 나오지 않습니다 |
| 6.4 | `confidence`의 뜻 | 반복/비반복 중 **한쪽으로 얼마나 치우쳤는지**이며 **"판단이 맞을 확률"이 아닙니다.** 연속값 직관은 p=0.5에서 0이지만, 전송은 p=0.5 → p_q=128 → c_q=1 → c_hat=1/255입니다. `p_repeat`에서 계산되는 값이라 독립 정보도 아니며 보정은 별도 검증 항목입니다 |
| 6.5 | Gate 기준값 | Pi 설정 파일에 둡니다. nRF54는 기준값을 모릅니다 |

- 6.2의 15초는 학습 설정이며 전송 프레임에는 영향이 없습니다. 시연 자동화(1.5초 간격)와 시나리오 C(약 40초 간격)에서는 6초와 15초의 정답이 같습니다. `[합의]`
- **같은 `p_q`에 대한 confidence 변환 결과**만 Pi fallback과 nRF에서 정수 단위로 일치합니다. 서로 다른 모델이 다른 `p_q`를 내면 confidence도 다릅니다. 예: p_q=217 → c_q=179, p_q=153 → c_q=51.

### 6.2a 1 / 0 / null — 리뷰 보완 제안

[Part 3 라벨 리뷰](https://github.com/jinsan02/gonogo-aihome/pull/10#discussion_r4220622018)를 반영한 **보완 제안**입니다. 기존 15초·출처/방향 교대 2건 기준은 유지하되, 관측 부족이나 개입으로 사라진 반복을 정상 0으로 학습하지 않습니다. 아래의 LOCAL/GROUP·상태 미변경 비교 규칙은 Part 3 확인 후 확정합니다. 아직 라벨러 구현·데이터 생성은 하지 않았습니다.

| 라벨 | 조건 | 학습/평가 |
|---|---|---|
| `1` | 같은 device/boot/target의 유효한 기록에서, 관측 중단·개입 **전에** 미래 15초 내 반복 조건을 이미 확인 | 유지. 그 뒤 개입/종료가 와도 확인된 1은 보존 |
| `0` | 개입·누락 없이 미래 15초 **전체**를 관측했고 반복 조건이 없음 | 사용. 기록이 없다는 사실만으로 0을 주지 않음 |
| `null` | 반복 확인 전에 수집 종료·재부팅·누락·관측 중단·A pause 등으로 미래를 확인할 수 없음 | 학습/정답 기반 평가에서 제외, 제외 사유·건수는 따로 보고 |

- 미래 범위는 현재 기기 단조 시각 `t`의 **(t, t+15초]**입니다. 원본 seq/mono_ms와 운영 marker의 순서를 함께 보관합니다. 조건 충족과 개입의 선후가 불명확하면 보수적으로 null 처리합니다.
- A pause는 원본 Trace와 분리된 **개입 marker**로 남깁니다. 멈춘 결과 Command가 안 온 것을 낮은 위험의 정답으로 바꾸지 않습니다. No-Go 판정 자체도 학습 정답이 아닙니다.
- 개입 중/개입 후 관측을 새 정상 사례로 자동 사용하지 않습니다. 사용하려면 pause 해제, A/B 정상 복귀, 새 관측 session/episode 시작과 사용할 특징 이력의 비개입 조건을 확인해야 합니다. 확인되지 않으면 null입니다. 이 이력 정리 기준은 Part 2·3 합의 전 미확정입니다.
- GROUP을 기준 시점으로 한 Controller-aware 라벨은 이 보완안에서 null로 제외합니다. 현재 시점의 LOCAL은 새 관측 시작점으로 사용할 수 있으며, 이후 충분한 CASE 관측이 필요합니다.

### 6.2b CASE 비교 경계 — Part 3 확인 요청

- 현재 Interaction이 CASE면 이를 초기 '직전 CASE'로 사용합니다. 현재 LOCAL이면 이전 episode의 CASE를 이어 붙이지 않고 초기 비교자를 비웁니다.
- **미래 구간 중간**에 LOCAL/GROUP이 나타나면 CASE 비교를 초기화하고 그 시점부터 결과 확인이 개입된 것으로 분리합니다. 이미 반복 1을 확인한 경우만 유지하고, 아니라면 현재 sample은 null입니다. 해당 명령도 원본과 feature에서는 삭제하지 않습니다.
- 상태 변화 없는 CASE도 '직전 CASE'는 갱신합니다. 다만 반복 횟수에는 더하지 않습니다. 같은 방향 CASE도 비교자를 갱신하지만 횟수에는 더하지 않습니다.
- 횟수에 더하는 CASE는 유효한 성공·상태 변화 기록이며, 직전 CASE와 출처가 다르고 ON/OFF 방향이 반대여야 합니다. TOGGLE 방향은 post_state로 정합니다. 유효하지 않은 기록은 관측 품질 실패로 처리합니다.
- F5 `alternations`는 CASE만 추린 **출처 교대 특징**입니다. 이 라벨의 개입·방향·상태 변화 조건과 다르므로 특징 값을 정답으로 재사용하지 않습니다.

보완안의 기대 예시(모두 가상의 계약 예시이며 측정값/Dataset가 아님). 아래 X/Y는 CASE 비교 규칙 시험용 출처 이름이며 시연의 자동화 A(ON)/B(OFF) 역할을 바꾸지 않습니다.

| 기준 시점과 미래 관측 | 기대 라벨 | 이유 |
|---|---|---|
| 현재 CASE A ON → B OFF(+1.5초) → A ON(+3초), 모두 상태 변화·개입 전 | `1` | 미래 교대 2건 확인 |
| 위 반복 확인 뒤 +4초 A pause/수집 종료 | `1` | 이미 확인된 1 보존 |
| 현재 CASE A ON, 미래 15초 전체에서 A ON만/추가 Command 없음, 무개입·관측 정상 | `0` | 완전 관측에서 반복 없음 |
| 현재 CASE A ON → B OFF 1건, +3초 수집 종료/누락/재부팅 | `null` | 미래 전체 미확인 |
| 현재 CASE A ON → B OFF 1건, +3초 A pause | `null` | 개입으로 다음 반복이 사라짐 |
| 현재 CASE A ON → LOCAL OFF 또는 GROUP, 그 전에 반복 미확인 | `null` | 비교 초기화·개입 구간 |
| 현재 CASE X ON → Y ON(상태 미변경) → Y OFF(변화) → X ON(변화), 15초 전체 정상 | `0` | Y ON이 비교자를 갱신: Y OFF는 같은 출처라 횟수 0, 뒤 X ON만 1건 |
| 현재 LOCAL OFF → A ON → B OFF → A ON, 모두 15초 안·개입 없음 | `1` | 첫 A는 비교자 설정, 이후 교대 2건 |
| GROUP 기준 sample 또는 pause 중 sample | `null` | Controller-aware/비개입 조건 부족 |

### 6.3a 정수 confidence 경계

| 입력 | p_q | c_q | 수신 c_hat |
|---|---|---|---|
| p=0 | 0 | 255 | 1 |
| 전송 p_q=127 | 127 | 1 | 1/255 |
| p=0.5 | 128 | 1 | 1/255 |
| p=1 | 255 | 255 | 1 |

`tests/test_handoff_examples.py`가 이 경계와 동일 p_q에 한정한 변환을 검사합니다. 이는 계약 수학/예시 검사이며 실제 모델 보정·성능 검증이 아닙니다.

## 7. 모델과 데이터 전달

| # | 항목 | 내용 | 구분 |
|---|---|---|---|
| 7.1 | 데이터셋 export | Pi Recorder → `features_v1.csv`. 열: `device_id, boot_id, seq, timestamp, session_id, f00..f67, label`. null은 학습/정답 기반 평가 export에서 제외하고 제외 사유·관측 종료·개입 marker는 별도 감사 기록으로 남기는 보완안입니다. **Git에 올리지 않고** 팀 공유 드라이브로 전달합니다 | [기준선] 커밋 금지 · [제안] 형식/제외 기록 |
| 7.2 | 데이터 분할 | 행 단위가 아니라 **세션 단위**로 나눕니다. 같은 반복 구간이 학습과 평가에 동시에 들어가면 성능이 부풀려지기 때문입니다 | [제안] |
| 7.3 | Neuton | Edge AI Lab에서 학습하려면 데이터를 웹에 올려야 합니다. **팀 결정이 필요**합니다. 안 쓰면 Neuton은 제외하고 LiteRT만 씁니다 | [제안] 결정 필요 |
| 7.4 | LiteRT (Axon) | PC에서 TensorFlow로 학습 → int8 양자화 → Axon 컴파일러 → `model.h`와 `model_test_vectors.h` | [제안] |
| 7.5 | Axon 제약 | 모든 레이어 8비트 양자화, 노드당 입력 2개 이하, ReLU 계열만 NPU에서 실행 (Sigmoid·Tanh·Softmax는 CPU) | Nordic 자료 |
| 7.6 | 정합성 검사 | 같은 입력에 대해 PC의 TFLite 결과와 nRF54 결과의 `p_q` 차이가 **±2 이내**인지 확인합니다. 시험 입력은 Part 2가 `examples/`에 골든 벡터로 둡니다 | [제안] |
| 7.7 | 모델 식별 | 학습 산출물 해시를 INFO의 모델 식별자로 펌웨어에 넣습니다. Recorder는 매 판정에 `engine`과 모델 식별자를 같이 저장합니다 | [합의] |
| 7.8 | 가중치 보관 | 모델 파일은 Git에 올리지 않습니다. 펌웨어에 들어가는 `model.h`를 커밋할지는 크기와 라이선스를 보고 결정합니다 | [기준선] 가중치 커밋 금지 · [제안] 결정 필요 |
| 7.9 | Pi fallback | 같은 특징 벡터를 쓰는 Logistic 모델. 기준 모델 비교에도 씁니다 | [제안] |
| 7.10 | 기존 모델 | 현재 Part 3 모델(입력 18개, 6초 기준)은 v1 계약(입력 68개, 15초 기준)으로 **재학습**합니다. 18개 입력 정의는 `feature_spec = 2` 후보로 검토합니다 | [합의] |

## 8. 확장안

| # | 확장 | 내용 | 시점 |
|---|---|---|---|
| 8.1 | ESP#1 ↔ nRF UART 직결 | 3장과 **같은 프레임**. nRF54LM20B GPIO 범위 1.7~3.6V라 DK 입출력 전압을 3.3V로 맞출 수 있는지 확인 필요. ESP#1이 특징 계산을 맡아야 함 | M4(10/12) 이후 여유가 있을 때 |
| 8.2 | BLE NUS (v0.1 안) | Service `6E400001-B5A3-F393-E0A9-E50E24DCCA9E`, `peripheral_uart` 기반. 프레임 하나가 알림 하나에 들어가도록 244바이트 제한 유지 | 시연 후 |

## 9. 대시보드에 보낼 정보

시연 모니터링 화면이 각 파트의 상태를 보여 줄 수 있게, Pi는 nRF54에서 다음 값을 모아 대시보드로 넘깁니다. `[제안]`

- 포트 연결 상태, 마지막 PING 응답 시각
- 요청별 `engine`, `p_repeat`, `confidence`, `infer_us`, `rtt_ms`, `ai_source`(nrf/fallback). **fallback 값은 nRF 결과로 표시하지 않음**
- STATUS의 `infer_count`, `error_count`

## 10. 각 파트가 만들 mock

| 파트 | mock | 내용 |
|---|---|---|
| Part 2 | `mock_nrf54` | 가상 시리얼 쌍(socat 등)으로 같은 프레임을 주고받는 가짜 응답기 (고정값 또는 간단한 규칙) |
| Part 3 | 프레임 시험기 | Pi 없이 PC에서 3.4의 예시 바이트를 가상 시리얼로 보내 응답을 확인하는 스크립트 |

---

## 결정 항목

| ID | 결정할 것 | v1.0 | 결정자 | 상태 |
|---|---|---|---|---|
| N1 | ③ 전송 방식 | USB 가상 시리얼 (ADR 0002) | Part 2·3 | 내용 합의 · GitHub 반영/실물 검증 별도 |
| N2 | 프레임 형식과 type 목록 | 3장 (F7·F8·F9 반영) | Part 2·3 | 내용 합의 · GitHub 반영/실물 검증 별도 |
| N3 | 타임아웃과 fallback | 150ms, 재시도 없음 | Part 2·3 | 내용 합의 · GitHub 반영/실물 검증 별도 |
| N4 | `feature_spec = 1` 정의 | 5장 (F1~F6 반영, K=8, N=68) | Part 2·3 | 내용 합의 · GitHub 반영/실물 검증 별도 |
| N5 | 학습 라벨 정의 | 6.2·6.2a/b (15초, 1/0/null, 개입·CASE 비교 경계) | Part 2·3 | 내용 합의 · GitHub 반영/실물 검증 별도 |
| N6 | `confidence` 정의 | 6.3·6.4·6.3a (정수 최솟값·복원값·같은 p_q 조건) | Part 2·3 | 내용 합의 · GitHub 반영/실물 검증 별도 |
| N7 | Edge AI Lab 사용 여부 | 팀 결정 (데이터 외부 업로드) | 팀 | 결정 필요 |
| N8 | `model.h` 커밋 여부 | 크기·라이선스 확인 후 | Part 3 | 결정 필요 |
| N9 | 데이터셋 export 형식과 전달 방법 | CSV, 공유 드라이브 | Part 2·3 | 제안 |
| N10 | 정합성 허용 오차 | `p_q` ±2 | Part 3 | 제안 |
| N11 | ~~BLE 연결 파라미터와 MTU~~ | USB로 바뀌어 삭제 | — | 삭제 |
| N12 | ESP#1 UART 직결 시도 여부 | M4 이후 선택 | 팀 | 제안 |
| N13 | 기존 18개 입력 모델 | v1(68개)로 재학습, 18개는 `feature_spec = 2` 후보 | Part 3 | 내용 합의 · GitHub 반영/실물 검증 별도 |

**Part 3가 가장 먼저 확인할 것:** 2.3 (앱 UART 가상 포트), 2.4 (포트 열 때 리셋 여부), 3.4의 예시 프레임에 대한 응답.
