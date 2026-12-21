# Pi 허브 입출력 계약 (모듈 경계)

모듈 사이 경계 함수의 입력·출력·실패 동작, 허브 이벤트 형식을 한곳에 둡니다.

- **고정 방법:** `tests/test_interfaces.py`가 아래 함수의 매개변수 이름·반환 타입과 이벤트 필드를 고정합니다. 경계를 바꾸면 테스트가 실패합니다. 그때 이 문서, 호출하는 쪽, 읽는 쪽을 함께 고칩니다.
- **다른 파트와의 계약:** ESP Trace, nRF 프레임, export 형식은 [handoff](../handoff/) 계약이 기준입니다. 이 문서는 Pi 내부 경계만 다룹니다.

## 1. 판정 경로 (Trace 한 건)

| 순서 | 함수 | 입력 | 출력 | 실패 시 |
|---|---|---|---|---|
| 1 | `TraceIngress.accept` | 받은 바이트, 전송 경로(mqtt/usb/mock) | `receipt_id` | 저장 실패는 예외로 전파. 저장 전에는 수신 확인을 보내지 않음 |
| 2 | `parse_esp_trace` | Trace JSON 바이트 | 검증된 Trace | `TraceValidationError` → 판정하지 않고 `trace_not_judged` |
| 3 | `review_source` | 수신 검사 결과, registry 버전, A/B 후보 binding | 출처 품질·후보 | 예외 없음. 후보는 인증 증거가 아님 |
| 4 | `InteractionWindow.append` | `InteractionRecord` | 같은 기기·부팅·대상의 이력(오래된 것부터) | 순서가 어긋나면 `ValueError` → `trace_not_judged`(`out_of_order`) |
| 5 | `evaluate_rule` | 이력, `RulePolicy` | Go/No-Go/Hold, 근거, 간격 | 이력이 비었거나 범위가 섞이면 `ValueError`(프로그램 오류) |
| 6 | `check_pause` | `SafetyContext`, `SafetyPolicy` | 정지 대상(A만), 막은 이유, Hold 선택지 | 예외 없음. 조건 하나라도 빠지면 정지 안 함 |
| 7 | `Routine.pause` | 현재 시각, 정지 길이, 판정 ID | `PauseRecord` | B는 `PauseNotAllowed`. 이미 정지 중이면 연장만 함 |
| 8 | `build_features_v1`, `lookback_start` | 이력 | 68바이트(spec 1), 영향을 준 가장 오래된 기록 | 허브가 실패를 잡아 "특징 없음"으로 처리. 판정은 계속 진행 |
| 9 | `NrfInferenceClient.infer` | 68바이트 | `InferenceResult`(`ai_source` = nrf/fallback/unavailable) | 입출력 오류·150ms 초과·잘못된 프레임은 unavailable/fallback. 예상 못 한 예외는 허브가 unavailable로 바꿈 |
| 10 | `Hub.on_trace` | 바이트, 전송 경로 | 없음(이벤트로 출력) | A 정지를 먼저 적용하고, 특징·추론·기록은 그 뒤에 함 |

**평가 중 예외(저장 오류 아님):** 그 수신만 이번 실행에서 보류하고 다음 Trace는 계속 평가합니다. 원본은 남고 재시작 때 다시 평가합니다. 보류 수는 장치 상태 `trace_deferred`로 화면에 나옵니다. 저장 오류(`sqlite3.Error`)는 보류하지 않고 그대로 올려 다음 호출에서 재시도합니다.

`resolve_direction`은 ON/OFF/TOGGLE의 결과 방향(F4)을 정하는 **유일한 정의**입니다. Rule, 특징값, Hold 프롬프트, 학습 라벨이 모두 이 함수를 씁니다.

## 2. Hold 경로 (LLM)

| 함수 | 입력 | 출력 | 실패 시 |
|---|---|---|---|
| `HoldService.submit` | `HoldRequest`(근거, Safety Gate 선택지, 2.5초 기한) | `HoldRecord`(`called` = 실제로 모델을 불렀는지) | LLM 꺼짐·중단·처리 중이면 부르지 않고 바로 `wait` 경로 |
| `HoldService.poll` | 요청 ID, 현재 episode, 규칙 No-Go 여부 | `HoldResolution` | 대기 중이면 pending. 기한 초과·오류는 `wait` |
| `resolve_hold` | 요청, 응답, 현재 episode, 시각, No-Go 여부 | 적용/시간 초과/허용 외/폐기/No-Go 대체 | 순수 함수. 행동을 실행하지 않음 |
| `build_messages` | `HoldRequest` | system+user 메시지(약 170토큰) | 센서 값·Controller 이름은 넣지 않음 |
| `LlamaServerBackend.prepare` | 시간 제한 | 고정 프롬프트 상태를 저장했는지 | 저장 경로 없음·템플릿 분리 불가 → False(일반 경로로 동작). 예열 때 supervisor가 호출 |
| `LlamaServerBackend.complete` | 요청, 남은 시간 | `RawAnswer` | 저장 상태를 불러와 사실 한 줄만 처리. 불러오기에 실패하면 같은 호출 안에서 일반 경로로 처리. 연결 실패·시간 초과·이상한 응답은 `BackendError` |
| `parse_answer` | 모델 답 문자열 | (행동, 패턴별 고정 한국어 문장) 또는 None | `{"pattern","action"}` 형식만 받음. 모델이 쓴 문장은 화면에 내보내지 않음 |
| `LlmSupervisor.allow_call` / `LlmSupervisor.check_once` / `LlmSupervisor.record` | 없음 / 상태 확인 / 호출 성공 여부 | 호출 가능 여부와 이유 / 상태 / 없음 | 3회 연속 실패 → 30초 차단 후 시험 호출 1회. 재시작 후 예열에 성공하면 실패 횟수 초기화 |

## 3. 운영·어댑터

| 함수 | 입력 | 출력 | 실패 시 |
|---|---|---|---|
| `Hub.scene_reset` | 장면 A/B/C | 없음 | 그 밖의 값은 `ValueError`. 판정 창만 비우고 A 정지는 유지 |
| `Hub.release_a` | 메모 | 해제 여부 | 정지 중이 아니면 False |
| `Hub.set_ai_enabled` | bool | 실제 적용된 값 | nRF가 없으면 False |
| `Hub.note` | 어댑터 이벤트 종류, 필드 | `HubEvent` | 허브 전용 종류나 목록에 없는 종류는 `ValueError` |
| `Hub.snapshot` | 없음 | 화면 상태 dict | 장치 상태 오류는 `status_error`로 표시 |
| `HubLoop.submit` | `OperatorCommand` | `{"ok": ...}` | 시작 전이면 취소. 이미 실행 중이면 끝날 때까지 기다리고, 적용된 명령을 "적용 안 됨"으로 알리지 않음 |
| `Routine.step` | 현재 시각, 조건 | 보낼 명령 또는 None | 정지 중이면 None |
| `ChipToolSession.send` | `CommandIntent`, 시각 | `CommandOutcome`(수락 여부, 지연) | 시간 초과·종료는 실패 결과로 반환 |
| `MqttRouter.route` | MQTT 메시지 | 처리한 종류 | 메시지 하나의 오류는 `input_error`로 남기고 다음 메시지를 처리 |
| `EspStatusBoard.update` | `device_id`, 상태 메시지(계약 5.4), 시각 | 일지에 남길 (state, detail) 목록 | 형식이 틀린 필드는 버림. Last Will(`online` 하나)은 마지막 값을 유지. `boot_id`가 바뀌면 카운터를 새로 시작. `online`은 도달 여부일 뿐 새 CASE 출처 관측이 아님 |
| `EspStatusBoard.observe` / `on_trace` / `poll` / `view` | `device_id`, 토픽 종류, 시각, 센서 값 또는 `problem`(`parse_sensor_reading`: bad_format/sensor_null/out_of_range), `seq` / 판정된 Trace의 출처·`post` / 시각 / 시각 | 장애 시작·해제 메모 / 없음 / (기기, state, detail) / 역할별 행 | 범위 밖·null·형식 오류 값은 자동화로 가지 않음. 센서 `seq` 누락률, 압력 4095 고정 30초, 재부팅, 전구 상태 변화 뒤 2초 안 조도 변화(전구↔조도 교차 확인), 스위치·압력·전구→조도의 마지막 동작 확인(`evidence`). `[esp]` 설정이 비면 토픽으로 역할을 정함. 추적 기기 수는 16대로 제한 |
| `load_settings` | `hub.toml` 경로 | `HubSettings` | 모르는 키·잘못된 값은 `ConfigError` |

## 4. 오프라인 (학습 데이터)

| 함수 | 입력 | 출력 | 실패 시 |
|---|---|---|---|
| `label_sample` | 샘플, 같은 기기·부팅 기록, 개입·중단 구간, 특징 시작 시각, 관측 끝 | 1/0/None + 사유 | 순수 함수. 순서가 불명확하면 None |
| `collect` | DB 경로(읽기 전용), journal 이벤트, 정지 길이 | 학습 행, 제외 행, 세션 | 스키마 v1이면 `ExportRefused` |

## 5. 허브 이벤트 (`rpi5/app/events.py`)

모든 이벤트는 `seq, at_mono_s, kind, scene, mode, data` 형식입니다. 화면(SSE), 일지(JSONL), report·export가 같은 이벤트를 읽습니다. 아래 표는 `kind`별 `data` 필드입니다.

| kind | data 필드 | 읽는 곳 |
|---|---|---|
| `trace` | receipt_id, seq, source_class, source, candidate, source_evidence, quality, command, pre, post, delta_t_s, sequence_status | 화면 타임라인, report(V6) |
| `trace_not_judged` | receipt_id, rejection (+validity, sequence_status) | 화면 |
| `decision` | decision_id, receipt_id, decision, reason, gap_s, reversal_chain, policy, involved, ai, llm_called, safety_blocked, safety_policy | 화면, report(V4·V7) |
| `a_paused` | decision_id, until_mono_s, latency_s | 화면, report(V6) |
| `a_pause_expired` | expired_at_mono_s | 화면 |
| `notify` | decision_id, origin(no_go/hold), message | 화면 알림 띠 |
| `hold_requested` | decision_id, request_id, allowed, llm_enabled, llm_called, error, calls_scene, calls_total | 화면, report(호출 수) |
| `hold_resolved` | decision_id, request_id, status, action, applied, reason, model_id, error, llm_called, elapsed_s | 화면, report(V8) |
| `scene_reset` | episode_id, note, a_paused | 화면 |
| `a_released` | released, note, window_restarted | 화면, report |
| `ai_toggled` | enabled | 화면 |
| `shutdown` | episode_id | 일지(관측 끝) |
| `startup` | mode, bindings, ai, ai_requested, llm, light_view, matter_session, p0_evidence | 일지 |
| `input_status` | source(mqtt, esp:<id>, nrf, chip-tool:<이름>, llm), state, detail. `esp:<id>`의 state는 online/offline/trace_dropped(detail = 기기가 버린 누적 수)/rebooted/sensor_fault/sensor_ok/sensor_saturated/light_check/light_check_failed/button_without_trace | 일지, export(입력 중단은 online/offline만 읽음) |
| `input_error` | topic, error, detail | 일지 |
| `command_intent` | routine, controller, command | report(V6) |
| `command_outcome` | controller, command, accepted, latency_s, error | report(명령 지연) |
| `sensor_state` | sensor(lux/pressure), automation(A/B), state(dark/bright, lying/up, stale), value, (threshold, peak) | 화면 타임라인(맥락 행), 일지(보정·리허설). 원시 값이 아니라 자동화 조건이 바뀐 순간만. Gate로 가지 않음 |
