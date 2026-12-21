# R3 출처·기록 품질 경계 v0.1

2026-10-09 Pi 내부 판별 코드 기준. 이 문서는 기준선 v1.1의 Source Attribution 목표를 낮추거나 P0 실물 검증을 대체하지 않는다. R1/R2 저장 경계 위에서 **무엇이 기록된 사실이고 무엇이 아직 기기 주장인지**만 구분한다.

## 입력과 책임

- `raw_receipts`는 수신 원본. `receipt_assessments`는 형식·순번 품질. `interaction_traces`는 최초 유효 수신의 정규화된 필드다.
- `source_bindings`는 운영자가 **직접 등록한 CASE Fabric context + Peer Node ID ↔ Controller A/B 후보**다. R3 API는 `pending` 등록만 허용한다. A는 재실 ON·연동 가능, B는 수면 OFF·외부/비연동으로 유지한다. 등록표가 Controller 뒤의 개별 Routine을 증명하지 않는다.
- 현재 `source_evidence=device_claim_only`다. `CASE` JSON의 형식과 등록표 일치, 또는 DB의 `evidence_status=p0_verified` 값만으로 실제 authenticated CASE Source가 확인된 것은 아니다. 코드가 해당 값을 자동 승격하지 않는다.
- R3는 `LOCAL`, `GROUP`, `CASE`를 합치지 않는다. `LOCAL`도 현 단계에서는 기기가 주장한 물리 입력이다. Groupcast는 개별 Controller A/B 후보에 붙이지 않는다.

## 품질·출처 판정표

| 수신 상태 | 품질 표기 | 출처 후보 표시 | 자동 A 정지 근거 |
|---|---|---|---|
| 원본만 저장, 아직 검사 전 | `pending` | 없음 | 불가 |
| 형식 오류 | `invalid` | 없음 | 불가 |
| 동일 seq·동일 내용 재수신 | `duplicate` | 없음. 최초 Interaction은 별도 보존 | 불가 |
| 동일 seq·다른 내용 | `conflict` | 없음. 기존 Interaction의 Source를 이번 수신에 복사하지 않음 | 불가 |
| 첫 수신·재부팅 후보·gap·늦은 채움·역순·시각 미동기화 | `history_only` | CASE의 정확한 Fabric+Peer 등록 후보만 표시 가능 | 불가 |
| `in_order`, 미해소 gap 0, 시각 동기화 | `contiguous_claim` | CASE의 정확한 Fabric+Peer 등록 후보만 표시 가능 | **아직 불가**. 품질은 인증 증거가 아님 |

`candidate_alias=A/B`는 설명용 후보이지 확정 Source label이 아니다. 품질과 인증은 독립 축이다. 현재 R3의 `automatic_pause_eligible`는 항상 `false`다. 불확실한 수신을 Go/No-Go/Hold로 임의 판정하지도 않는다. 후속 Gate는 별도 실제 Source hook·P0 근거와 안전 조건을 요구해야 한다. 현재 Matter Command 비차단 원칙은 그대로다.

## 코드 경계와 후속 확인

`src/trace/source_review.py`는 순수 판별 함수, `src/trace/recorder/sqlite_store.py`는 DB에서 평가 결과·후보 등록표를 읽고 `pending` 후보를 기록하는 저장 어댑터다. 수신·저장(R1/R2), 출처 품질(R3), 정책(R6)을 섞지 않는다. 모의 예시와 임시 SQLite로 CASE/LOCAL/GROUP, 정확한 Fabric+Peer 일치, 중복·충돌·gap·시각 미동기화, 재시작을 검사한다. 실물 ESP/Pi 연결, 인증 CASE hook, P0 **A→B→A 30회, 오분류 0·누락 0**은 수행하지 않았다. PR #11/#12 피드백이 오면 wire/DB 매핑을 갱신한다.
