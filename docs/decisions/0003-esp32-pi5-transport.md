# ADR 0003: ESP32-S3 ↔ Raspberry Pi 5 연결 방식

- 상태: **본선 적용 기록으로 확정** · 2026-10-16 정리
- 최초 제안: 2026-10-09, PR #11 (팀 작업 저장소)
- 분류: B — 본선 실험을 위한 인터페이스 정교화
- 상세: [Pi↔ESP 계약](../handoff/pi5-esp32-contract.md)

## 적용 결정

| 경계 | 본선 적용 |
|---|---|
| 조명 제어 | Pi의 독립 Controller A/B → Matter CASE-unicast → ESP32-S3 전구 |
| Interaction Trace | ESP → Pi Mosquitto 한 곳, MQTT QoS 1, retain 없음 |
| 센서 | 압력·조도 모두 MQTT, 200 ms 주기(5 Hz), QoS 0, retain 없음 |
| 장치 상태 | 별도 status, retain·Last Will, 10초 주기 |
| 정책 | Pi Rule Gate + Safety Gate가 최종 결정. ESP는 현재 Command 처리·Trace 생성 |
| Source | Fabric context + authenticated CASE Peer Node ID. LOCAL/GROUP 별도 |
| 배선 | 전구 GPIO4 → MOSFET, LOCAL 버튼 GPIO5 |
| Pi↔Nordic | USB VCOM. ESP↔Nordic 직접 배선은 본선 운영 경로 아님 |
| 네트워크 | 같은 LAN의 IPv6·mDNS·기기간 통신 필요. 본선 회의실 2.4 GHz Wi-Fi로 이전 완료(#15) |
| 주소·비밀 | 설치별 로컬 설정과 DHCP 예약. 비밀번호·Fabric 저장소는 Git 밖 |

초기 전용 공유기·Pi 유선·Pi AP 안은 설치 후보였다. 10/15에는 회의실 망으로 ESP 3대를 이전했고, Pi 수신·CASE A/B·LOCAL과 Go/Hold/No-Go를 확인했다. 장소별 IP/SSID는 재사용 기본값이 아니다. 시간 동기는 현장 인터넷 NTP를 사용했다.

## 전달 보장과 실물 근거

- QoS 1은 중복을 허용한다. `(device_id, boot_id, seq)`로 중복·누락을 관리한다. PUBACK은 Pi DB 영구 저장 확인이 아니다.
- USB `TRACE` mirror는 펌웨어에 있으나 정식 P0에서는 사용하지 않았다. #15의 Part 1·2 합의에 따라 장치 `last_seq`, `button_presses`, `trace_dropped` 전후 카운터와 Pi 수신을 대조했다.
- `EXP-2026-10-10-pi-p0-01`: CASE 90/90, 출처 오분류·누락 0, LOCAL 10/10.
- `pi-group-01`: GROUP 5/5 별도 분류. `pi-reconnect-02`: 버퍼 재전송 2/2 및 지연 Trace의 live 판정 격리.
- MQTT 인증·IP·MAC은 CASE Source를 대신하지 않는다. 인증 Node를 내부 Routine으로 해석하지 않는다.
- No-Go는 현재 Matter Command를 차단하지 않고 연동 A의 다음 Command 생성만 잠시 중지한다.

## 채택하지 않은 안과 한계

다른 프로젝트의 UDP 운영 기록은 손실·중복·신선도 설계 참고였다. 그 프로젝트의 패킷·주소·Redis·Docker·모델은 가져오지 않았다. UDP는 Go/No-Go Trace 주 경로로 쓰지 않는다.

전원 손실·버퍼 overflow·허브 정지 중 수신을 완전 보장하지 않는다. 허브 MQTT 구독은 영구 세션이 아니며 허브 정지 중 Trace 누락 사례가 원장에 있다. Controller별 OnOff 구독과 Matter 조도 구독은 현장 기본 경로의 검증과 구분해 후속 점검한다.

## 근거

- [PR #11 합의·보정값 회신](https://github.com/jinsan02/gonogo-aihome/pull/11)
- [이슈 #15 실물·현장 망 기록](https://github.com/jinsan02/gonogo-aihome/issues/15)
- [실험 원장](../../experiments/registry.csv)
- [실험 원장](../../experiments/registry.csv)
