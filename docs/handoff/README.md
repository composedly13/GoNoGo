# 파트 간 계약

본선(2026-10-15)에 적용한 파트 간 계약이다. PR·이슈 번호는 팀 작업 저장소(jinsan02/gonogo-aihome)의 것이다.

| 문서 | 경계 | 현재 상태 |
|---|---|---|
| [pi5-esp32-contract.md](pi5-esp32-contract.md) | Part 1 ESP ↔ Part 2 Pi | v1.0 본선 적용 기록. PR #11 회신·#14 펌웨어·#15 실물/현장 결과 반영 |
| [pi5-nrf54-contract.md](pi5-nrf54-contract.md) | Part 2 Pi ↔ Part 3 Nordic | PR #10/#13 USB VCOM 계약·보완 병합, Pi 추론 20/20 확인 |
| [examples/](examples/) | Trace·상태·Nordic 프레임 | 계약 예시, 실측 데이터 아님 |

## 적용 경계

- ESP는 현재 Matter Command 처리와 Interaction Trace 생성, 센서는 MQTT 입력을 담당한다.
- Pi가 특징 68개·Rule 판정·Safety Gate·허용된 Hold LLM 선택·연동 A 조정을 담당한다.
- Nordic은 USB VCOM으로 반복 위험과 confidence를 반환한다. 조명 제어·최종 정책은 Pi에 있다.
- Source는 Fabric context + authenticated CASE peer. ESP가 A/B를 임의로 붙이지 않는다.
- 센서값·재실·수면 내부 Rule은 자동화 조건이며 Tiny AI 특징·Hold LLM 입력에 넣지 않는다.
- P0는 CASE 90/90·LOCAL 10/10, GROUP 5/5, 재전송 2/2 근거를 남겼다. USB mirror 대신 팀 합의한 장치 카운터를 대조했다.

## 후속 변경

실제 구현 위치는 [ESP 펌웨어](../../firmware/esp32_s3/README.md), [Pi 조립](../../rpi5/README.md), [특징·Nordic 클라이언트](../../src/README.md)다. 계약·형식 테스트와 기기 실물 검증은 별개이며 문서 갱신만으로 wire 필드나 DB 속성명을 바꾸지 않는다.

Neuton·UART 직결·외부 학습 도구 사용은 본선 필수 경로에 포함하지 않는다. 후속 도입 시 별도 합의한다.

계약을 바꾸면 관련 파트 리뷰·예시·테스트를 함께 갱신한다. 호환 필드 추가는 minor, 호환이 깨지는 변경은 major로 관리하며 합의와 실물 검증을 구분한다.
