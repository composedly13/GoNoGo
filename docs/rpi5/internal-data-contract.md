# Pi 내부 데이터 계약 v0.1 — 시연용 최소 구조

2026-10-09 설계안. 이 문서는 **Pi 내부 기록의 분리**를 정의한다. ESP↔Pi 전송 규격, 저장소 엔진, 모델 선택을 승인하지 않는다. 시연 시나리오 v1.1 동기화와 프로젝트 기준선 v1.1을 따른다.

## 왜 입력 스키마부터 시작하나

동일한 Matter Interaction이 MQTT QoS 1 재전송과 USB 대조에서 여러 번 들어올 수 있다. `device_id + boot_id + seq`는 **상호작용 후보의 식별키**이고, 매 수신의 `receipt_id`는 **원본 수신 기록의 식별키**다. 둘을 하나로 합치면 중복·충돌·누락 대조 증거를 잃는다. 기기 JSON의 CASE 필드가 형식에 맞아도 실제 인증 Source hook의 성공을 뜻하지 않는다.

| 단계 | 키·필드 | 현재 구현 | 금지할 해석 |
|---|---|---|---|
| 원본 수신 `RawTraceReceipt` | `receipt_id`(UUID), `received_at_utc`(timezone 포함), `transport`(`mqtt`/`usb`/`mock`), 원본 `payload` bytes | 메모리 타입 및 `src/trace/recorder/sqlite_store.py`의 SQLite 선저장 | 수신 성공 = 유효한 Trace |
| 형식·순번 결과 `TraceAssessment` | `receipt_id` 참조, `validity`, `rejection_code`, `device_id/boot_id/seq`, `sequence_status`, 미해소 gap 수 | 순수 함수와 SQLite의 별도 검사 기록. 실제 수신 어댑터는 미연결 | `valid` = CASE 인증 완료, 최초 관측 전 seq = 누락 |
| Interaction Trace | 공통 필수 11필드 + ESP `trace/1` 확장 제안 | `src/trace/ingest/esp_trace.py`가 형식만 검증 | 기기 제공 `source_token` = 자동화 A/B Routine 신원 |
| 판정·Safety 기록 | `receipt_id`와 episode 참조, Rule/AI 입력 출처, risk/confidence, Go/No-Go/Hold, 이유, A pause 요청·적용 결과 | 아직 미구현 | 판정이 원본 payload를 덮어씀, 현재 Matter Command 차단 |
| Hold 요청/응답 | request/episode/decision 참조, 구조화 Trace 근거, 허용 선택지, monotonic deadline, 응답·timeout·늦은 답의 **적용 가능성** | `src/agent/contracts.py`의 순수 타입·검증 함수. 모델 호출/행동 적용은 미구현 | LLM 자유 명령, No-Go 이후 늦은 답 적용 |
| 운영 marker | 장면 구분, A pause 수동 해제 등 별도 기록 | 아직 미구현 | 원본 삭제 또는 장면 reset으로 pause 자동 해제 |

`TraceAssessment.source_evidence`는 현 단계에서 항상 `device_claim_only`다. Pi가 수신 JSON의 토큰·Fabric·Peer Node ID가 서로 일치함을 검사할 수는 있지만, 그 값이 실제 ESP-Matter callback의 authenticated CASE peer에서 왔는지는 Part 1의 Source hook과 P0 **A→B→A 30회, 오분류 0·기록 누락 0** 대조로 증명해야 한다. Groupcast와 LOCAL은 CASE-unicast에 합치지 않는다. Source Registry가 향후 A/B 표시명을 붙여도 Controller Node와 내부 Routine의 일반적 동일성은 주장하지 않는다.

## 순서·시간 규칙

- UTC `timestamp`는 기기가 보낸 시각, `received_at_utc`는 Pi 수신 시각, `mono_ms`는 기기 부팅 후 단조 시각이다. 셋을 한 필드로 합치지 않는다.
- `(device_id, boot_id, seq)`의 동일 payload는 `duplicate`, 내용이 다르면 `conflict`로 기록한다. 다른 전송 경로의 원본 receipt는 각각 유지한다.
- 처음 본 seq 앞부분은 관측 전 구간이므로 누락으로 단정하지 않는다. 이후 gap은 late fill로 줄어들 수 있다. boot ID 변경은 재부팅 **후보**이며 물리 재부팅 증거가 아니다.
- 메모리 추적기는 순수 테스트용으로 남는다. SQLite 기록기는 원본을 선저장하고 재시작 시 미평가 수신을 복구한다. 연결 단절·버퍼 overflow·별도 quarantine·보관 기간은 다음 구현/계약 항목이다. 실제 운영 DB의 위치·권한·디스크 용량 정책도 미정이다.

## 판정·Hold로 넘길 때 고정할 원칙

- Gate와 Tiny AI의 입력은 실제 Interaction의 `Source + Command + State + Timing` 및 품질 표시다. 자동화의 숨은 조도·압력·재실 조건이나 미래 label은 넣지 않는다. `risk/confidence`는 실제 추론 전까지 `null`이고 Rule-only 결과를 Tiny AI 결과로 표시하지 않는다.
- Go/No-Go는 LLM 호출 0. No-Go는 현재 Matter Command를 표준대로 처리한 뒤 **연동 A의 다음 Command 생성만** Safety Gate 승인 시 pause한다. B는 멈추지 않는다.
- 시연 v1.1의 D3/D6 **권장안(팀 최종 확인란은 미기입)**은 Hold 요청에 `wait`, `notify`, `ignore`만 허용한다. 기준선 최대 vocab에는 `pause`도 있지만 시연 subset에는 없다. 2.5초 timeout은 `wait`; No-Go나 장면 reset 후 늦게 온 답은 기록만 하고 적용하지 않는다. `ignore`도 이후 Rule의 반복 검출을 비활성화하지 않는다. 현재 순수 코드는 이 적용 가능성을 판별할 뿐 실제 행동을 실행하지 않는다.
- 장면 reset은 판정 창과 진행 episode만 비운다. 원본 receipt, 누적 LLM 호출 수, A pause, B는 유지한다. B→C 전환은 압력 해제 → A pause 수동 해제 → A ON 확인 → 장면 구분 순서다.

## 미결정·다음 구현

ESP `trace/1` 확장과 MQTT/USB는 [PR #11](https://github.com/jinsan02/gonogo-aihome/pull/11)의 v0.2 제안이다. 리뷰를 기다리지 않고 R1 SQLite 기록·R2 모의 저장 경계·[R3 출처/품질 후보 판별](source-quality-boundary.md)을 로컬로 만들었으며, 팀 피드백은 이후 반영한다. 이 브랜치의 ESP handoff 파일은 v0.1이다. 판정 위치의 시나리오/기존 계약 충돌도 팀 합의 전에는 고정하지 않는다. 다음 내부 코드는 R4 독립 A/B 자동화 골격이며, 실제 MQTT/USB 어댑터·출처 증거/episode/decision/Safety Gate 연결은 아직 남았다. 실제 Pi 운영 저장소, Matter, LLM, 모델은 실행하지 않았다.
