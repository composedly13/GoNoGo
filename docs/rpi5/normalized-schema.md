# 3파트 데이터 흐름·정규화 스키마 v0.1

실행 정의는 [`configs/rpi5/internal-schema-v0.1.sql`](../../configs/rpi5/internal-schema-v0.1.sql)이며 Pi Recorder가 사용한다. 초기 12개 테이블 설계에 온라인 특징 저장용 `feature_vectors`가 추가돼 현재 **13개**다. 실물 Trace·판정 저장 기록은 종료 정리를 본다. 아래 10/09 도식은 초기 설계 보관본이며 미적용/12개라는 표기를 현재 상태로 해석하지 않는다. 이번 문서 갱신에서 SQL이나 운영 DB를 변경하지 않았다.

**표시 언어:** ESP·노르딕의 계약 용어인 Matter Interaction Trace, CASE, Fabric, Peer Node ID, LOCAL, GROUP, `device_id`·`boot_id`·`seq`·`mono_ms`, `p_repeat`·`confidence`·`infer_us` 등은 그대로 쓴다. 제품 판정명 Go/No-Go/Hold도 기준선대로 유지한다. 그 밖의 역할·기록·연결 설명은 한국어로 쓴다. 영문 `snake_case`는 구현 파일과 대조하기 위한 실제 테이블 이름일 뿐이다.

## 1. 세 파트의 책임

| 파트 | 담당 경계 | 내보내거나 받아야 하는 것 | 저장 위치 |
|---|---|---|---|
| **1파트 · ESP32-S3** | 현재 Matter Command 처리, CASE/LOCAL/GROUP 출처와 상태·시간 관측 | Matter Interaction Trace와 전송 품질 식별자. 출처는 실제 인증 경로로 확인해야 하며 A/B를 기기가 붙이지 않음 | ESP 전송 → Pi에서 원본과 검증 결과 보관 |
| **2파트 · Raspberry Pi 5** | 독립 Controller A/B, 자동화, 수신·기록, 출처 등록 근거, Go/No-Go/Hold, 안전 검사, Hold 전용 Small LLM, A의 다음 Command 생성 정지 | ESP Trace를 검증해 판정하고, 노르딕에 특징 벡터를 보낸 뒤 수치 결과를 받음 | 아래 **12개 테이블 전부 Pi 내부**. 원본·판정·실행 결과를 분리 |
| **3파트 · nRF54LM20B** | Tiny AI 추론만 수행. 정책이나 Matter Command는 처리하지 않음 | Pi의 특징 벡터 입력 → `p_repeat`, `confidence`, `infer_us`, 엔진·모델 식별 결과 | 결과는 Pi의 `inference_results`에 보관. 노르딕에 Pi 판정 테이블을 두지 않음 |

## 2. 요구사항을 기록 단위로 나누기

| 기획서·시연 요구 | 파트 간 경계 | 분리 이유 |
|---|---|---|
| Matter 기기가 본 Source + Command + State + Timing, 기록 누락 0 검증 | ESP의 Matter Interaction Trace → Pi의 원본 수신·상호작용·검사 결과 | MQTT 재전송·USB 대조·잘못된 내용을 한 기록으로 덮어쓰지 않음 |
| Fabric + authenticated CASE Peer Node ID, LOCAL·GROUP 별도 | ESP의 출처 관측 → Pi의 출처 등록 근거 | 형식이 맞는 값과 실제 인증 Source 증거를 혼동하지 않음. Controller ≠ 내부 Routine |
| Tiny AI 반복 위험도와 `confidence` | Pi 특징 벡터 → 노르딕의 `p_repeat`·`confidence` → Pi 판정 | 추론 수치와 Go/No-Go/Hold 정책 판정을 분리. 추론이 없으면 결과를 꾸미지 않음 |
| Hold에서만 제한된 Small LLM | Pi가 허용 선택지·기한·근거를 만들고 답을 재검사 | 요청 당시 허용 목록과 이후 도착한 답·시간 초과를 분리 |
| No-Go는 현재 Matter Command 비차단, A의 다음 Command 생성만 정지 | Pi 판정 → Pi의 A 자동화 | 판정, 정지 요청, 실제 적용, 수동 해제를 다른 기록으로 남김 |
| 장면 A/B/C 전환과 원본 보존 | Pi 장면·운영 조작 | 시연 장면 A/B/C와 Controller A/B를 구별하고 장면 구분이 원본을 지우지 않음 |

## 3. 정규화 결과 — 파트별 테이블

아래는 **생성·연관되는 파트**에 따라 묶은 표다. 실제 테이블은 모두 Pi에 있다. `receipt_id` 등 키 이름은 코드 계약과 맞추기 위해 그대로 쓴다. **정확한 컬럼 이름·순서·형식은 SQL 파일이 기준**이며, `tests/test_internal_schema.py`가 12개 테이블의 컬럼 이름과 순서를 전부 확인한다. 팀 리뷰 전에는 확정된 운영 DB 명세로 취급하지 않는다.

| 연관 파트 | 한국어 이름 (실제 테이블) | 기본키 | 내용·역할 |
|---|---|---|---|
| **ESP → RPi** | 원본 수신 (`raw_receipts`) | `receipt_id` | 수신 1건의 시각·경로·원본 bytes. 중복·오류도 보존 |
| **ESP → RPi** | 상호작용 기록 (`interaction_traces`) | `interaction_id` | 유효한 Matter Interaction Trace. `(device_id,boot_id,seq)`는 유일 |
| **ESP → RPi** | 수신 검사 결과 (`receipt_assessments`) | `receipt_id` | RPi가 계산한 형식·순번 검사. 출처 신뢰도는 우선 `device_claim_only` |
| **RPi** | 출처 등록 근거 (`source_bindings`) | `binding_id` | Fabric+CASE Peer Node ID ↔ 직접 관리 Controller A/B 등록 근거. 실제 P0 검증 필요 |
| **RPi** | 판정 사건 (`episodes`) | `episode_id` | 판정 사건·시연 장면 A/B/C. Controller A/B와 다른 이름 공간 |
| **RPi** | 판정 결과 (`gate_decisions`) | `decision_id` | Go/No-Go/Hold, 정책 버전, 해당 상호작용·추론 결과 참조 |
| **RPi** | Hold 요청 (`hold_requests`) | `request_id` | Hold 요청의 생성 시각·기한·판정 참조 |
| **RPi** | Hold 허용 행동 (`hold_allowed_actions`) | `(request_id,action)` | 안전 검사 후 허용된 행동 목록. 시연 Hold에는 정지 제외 |
| **RPi** | Hold 답 (`hold_responses`) | `response_id` | Small LLM 답·오류·시간 초과·늦은 답·실제 적용 여부 |
| **RPi** | 자동화 조정 (`automation_actions`) | `action_id` | A의 **다음 Command 생성만** 정지 요청·적용·해제 |
| **RPi** | 운영 조작 기록 (`operation_markers`) | `marker_id` | 장면 구분·A 정지 수동 해제 기록 |
| **RPi** | 온라인 특징값 (`feature_vectors`, 스키마 v2) | `interaction_id` | 허브가 판정 순간 만든 68바이트와 영향을 준 가장 오래된 기록. 학습 export가 이 값을 그대로 씀(재계산 없음). 기존 v1 DB는 열 때 자동으로 표가 추가됨 |
| **노르딕 → RPi** | 추론 결과 (`inference_results`) | `inference_id` | nRF의 `p_repeat`·`confidence`·`infer_us`·엔진·모델 식별. RPi 대체 추론도 출처를 구별해 기록 |

`inference_results.model_id` 저장 형식: nRF 엔진(`nrf_neuton`, `nrf_axon`)은 계약 3.2 INFO 프레임의 해당 `*_model_id` u32를 **`0x` + 대문자 16진수 8자리**(예: `0x0000F00D`)로 저장하며 DB CHECK로 강제한다. `pi_fallback`은 Pi 대체 추정기 자신의 식별자를 쓰므로 이 형식에서 제외한다. `p_repeat`·`confidence`는 0~1 범위 CHECK이며 각각 `p_q/255`, `c_q/255`로 저장한다. (PR #12 Part 3 리뷰 반영)

원본 bytes와 `source_token`은 사후 대조를 위해 그대로 보존하는 예외다. 그 밖에는 같은 값을 여러 행에 복사하지 않고 수신·상호작용·추론·판정·Hold·운영 조작을 각각 분리했다. 추론 점수는 판정 테이블에 재기록하지 않고 결과 키로 연결한다. 보관 기간과 장비 적용 방식은 Pi 실측·파트 간 계약 승인 후 정한다.

## 4. 3파트 흐름도

```mermaid
flowchart LR
    subgraph ESP["1파트 · ESP32-S3"]
        E["Matter Interaction Trace<br/>CASE · Fabric · Peer Node ID<br/>LOCAL · GROUP · device_id · boot_id · seq"]
    end
    subgraph PI["2파트 · Raspberry Pi 5 · 모든 테이블 저장"]
        R["원본 수신<br/>raw_receipts"] --> V["상호작용·검사 결과<br/>interaction_traces · receipt_assessments"]
        B["출처 등록 근거<br/>source_bindings"] --> D["Go/No-Go/Hold 판정<br/>gate_decisions"]
        V --> F["특징 벡터 구성"]
        V --> D
        I["추론 결과 보관<br/>inference_results"] --> D
        D --> H["Hold 요청·허용 행동·답<br/>hold_requests · hold_allowed_actions · hold_responses"]
        D --> A["A 다음 Command 생성 정지<br/>automation_actions"]
        O["장면·운영 조작<br/>episodes · operation_markers"] --> D
    end
    subgraph NRF["3파트 · nRF54LM20B"]
        N["Tiny AI<br/>p_repeat · confidence · infer_us"]
    end
    E -->|"Trace 전송"| R
    F -->|"특징 벡터"| N
    N -->|"추론 수치"| I
```

## 5. 안전 경계와 미구현 항목

처리 순서는 `ESP Trace 수신 → Pi 원본 보관·검사 → 출처 근거 확인 → 필요 시 노르딕 추론 → Pi 판정 → Hold 또는 A의 다음 생성 정지`다. **원본 선저장·형식/순번 평가·모의 수신 경계·출처 후보 분류는 로컬 코드로 구현**했으나, 실제 ESP 수신·Pi 운영 DB·추론 연결·판정 실행은 아직 미구현이다. 형식 검사 통과는 CASE 인증 성공이 아니다. `source_bindings`의 P0 확인 상태도 테이블 값만으로 증명되지 않으며, ESP의 실제 인증 경로와 A→B→A 30회 오분류·누락 0 증거가 필요하다.

Hold 답의 `received_mono_s`는 Small LLM이 만든 시간이 아니라 **Pi가 수신 때 찍은 시각**이어야 한다. `request_id`·`episode_id`도 Pi가 관리한다. 모델 출력은 허용 행동과 짧은 이유뿐이고, 화면에 이유를 표시할 때는 텍스트로 처리한다. 실제 적용 여부는 Pi가 확인한 뒤 기록한다. 기본 계약에는 `pause`가 있지만 시연 v1.1의 Hold 권장 선택지에서는 빼며, 정지는 규칙 No-Go의 안전 검사 경로에서만 다룬다.

서로 다른 테이블의 관계—판정과 추론의 대상 일치, 실제 Hold일 때만 요청 생성, 등록된 CASE identity와 P0 증거 일치, 대기 선택지 포함—는 테이블 정의만으로 모두 보장되지 않는다. 후속 Pi 판정 연결 코드에서 검증한다. R3는 출처 후보를 표시할 뿐 자동 정지 권한을 주지 않는다. 출처 불명이나 내용 충돌은 자동 정지 근거로 쓰지 않는다. 실제 측정 수치·A/B 출처·Small LLM 답을 꾸며 넣지 않는다.
