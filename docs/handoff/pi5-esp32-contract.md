# 계약: Raspberry Pi 5 ↔ ESP32-S3

- 버전: **v1.0 — 본선 적용 기록** · 2026-10-16
- 경계: Part 2 Pi 5 허브 ↔ Part 1 ESP32-S3 전구·압력·조도
- 근거: PR #11 Part 1 회신, PR #14 펌웨어, #15 실물·현장 결과, 실험 원장
- 결정 기록: [ADR 0003](../decisions/0003-esp32-pi5-transport.md)

## 1. 실제 연결과 네트워크

| 경로 | 적용 |
|---|---|
| Pi Controller A/B → 전구 | Matter CASE-unicast, 독립 Fabric A/B |
| 전구 → Pi | MQTT QoS 1 Interaction Trace + 상태 |
| 압력·조도 → Pi | MQTT 센서값. 자동화 조건에만 사용 |
| Pi → nRF54 | USB VCOM, 최근 Interaction 특징 68개 |
| Pi 정책 | Rule Gate → Safety Gate → 연동 A 다음 Command 생성 일시 정지 |

ESP는 현재 Matter Command를 표준대로 처리한다. A는 재실 ON·연동/정지 가능, B는 수면 OFF·비연동, 물리 버튼 OFF는 LOCAL이다. 최종 Go/No-Go/Hold와 안전 정책은 Pi가 결정한다.

- ESP는 2.4 GHz Wi-Fi. Pi와 같은 LAN에서 IPv6·mDNS·기기간 통신을 허용한다.
- 연습망에서 Pi Wi-Fi를 사용했고, 10/15에는 회의실 망으로 ESP 3대 이전과 Pi 수신을 확인했다(#15). 유선 고정·전용 공유기·Pi AP는 필수가 아니다.
- Pi 주소는 설치별 DHCP 예약/로컬 설정으로 관리한다. 과거 IP/SSID는 현재 기본값이 아니다.
- MQTT 운영 목적지는 Pi 한 곳, 포트 1883. 익명 거부, 기기별 계정과 토픽 ACL. 사용자명은 `device_id`.
- Wi-Fi/MQTT 비밀은 Git 밖 로컬 빌드 설정으로 주입한다. 브로커 주소 변경 시 Part 1은 다시 빌드·업로드했다. 콘솔 비밀번호 주입은 구현하지 않았다.
- 현장 SNTP는 인터넷 NTP를 사용했다. UTC 미동기 시 `time_synced=false`; 기기 내 순서·간격은 `boot_id/seq/mono_ms`, Pi 수신 시각은 별도 기록한다.

## 2. Matter·Source·배선

| 항목 | 본선 기록 |
|---|---|
| ESP SDK | esp-matter release/v1.5 `aeefd294b55a`, connectedhomeip `9c2a63634e88` |
| Pi chip-tool | connectedhomeip `9c2a636` 계열 |
| 펌웨어 | Part 1 `0.2.1` (PR #14). 현장 빌드는 주소 변경, 같은 코드 |
| 전구 | EP1 On/Off Light, 부팅 OFF |
| Controller | alpha/A `0xA001`, beta/B `0xB001`, 저장소 분리 |
| 전구 Node ID | Fabric A `0x1001`, B `0x2001` |
| Source hook | `PreCommandReceived` SubjectDescriptor와 FabricTable에서 인증 CASE peer·Compressed Fabric ID 획득 |
| 출처 | CASE / LOCAL / GROUP 분리. PASE는 Trace 제외·진단 카운터 |
| 전구 출력 / 버튼 | GPIO4 → MOSFET / GPIO5, 풀업·50 ms debounce |
| 압력 / 조도 | FSR406 GPIO1 ADC·10 kΩ / BH1750 GPIO8/9 I²C |

Source Registry는 Pi의 로컬 `hub.toml` Controller 설정과 DB 등록 기록을 사용한다. 대응 키는 **Fabric context + authenticated CASE Peer Node ID**이며 Fabric Index·MQTT 계정만으로 A/B를 만들지 않는다. Controller Node 뒤의 개별 Automation Routine은 식별하지 못한다.

상태가 바뀌지 않는 Command도 기록한다. LOCAL 버튼 토글은 실제 결과 방향 ON/OFF와 `local_input=button_press`로 기록한다. Groupcast는 개별 Controller 귀속으로 해석하지 않는다. 기존 Fabric은 현장 Wi-Fi 이전 후에도 유지됐다.

## 3. MQTT 토픽과 메시지

| 용도 | 토픽 | 주기·전송 |
|---|---|---|
| Trace | `gonogo/v1/<device_id>/trace` | Interaction당 1건, QoS 1, retain 없음 |
| 상태 | `gonogo/v1/<device_id>/status` | 10초, retain·Last Will (`online=false`) |
| 압력 | `gonogo/v1/<device_id>/pressure` | 200 ms, QoS 0, retain 없음 |
| 조도 | `gonogo/v1/<device_id>/lux` | 200 ms, QoS 0, retain 없음 |

Client ID는 `gonogo-<device_id>`, 기기 ID는 `esp32s3-<MAC 뒤 6자리 소문자 hex>`. 각 계정은 자기 토픽에만 발행한다. 센서도 `device_id`, `boot_id`, RSSI, `fw_version` 등 상태를 보낸다.

### Trace 필드

UTF-8 JSON 1개/메시지, `schema_version=trace/1`. 기존 [스키마](../../configs/interaction_trace.schema.json)의 필수 필드를 유지한다.

| 필드 | 의미 |
|---|---|
| `timestamp`, `time_synced` | RFC 3339 UTC와 동기 여부 |
| `device_id`, `boot_id`, `seq`, `mono_ms` | 기기·부팅·순서·단조시각. seq는 부팅마다 1부터 |
| `source_class`, `source_token`, `auth_mode` | CASE/LOCAL/GROUP. `case:<cfid>:<peer>`, `local:button0`, `group:<cfid>:<group>` |
| `fabric_context`, `fabric_index` | Compressed Fabric ID 16 hex와 디버깅 Index. LOCAL은 null |
| `case_peer_node_id`, `group_id` | 해당 출처의 16 hex peer / 4 hex group, 나머지 null |
| `command_kind`, `matter_command`, `resolved_target` | ON/OFF/TOGGLE, 원래 명령명, `ep1/OnOff` |
| `pre_state`, `post_state`, `result` | boolean 전후 상태와 SUCCESS/실패 |
| `delta_t` | 같은 대상의 직전 Interaction부터 지난 초, 출처 무관, 첫 건 0 |
| `local_input` | LOCAL이면 `button_press`, 아니면 null |

ESP Trace에 A/B, `p_repeat`, `confidence`, `decision`을 넣지 않는다. 예시: [CASE](examples/trace-case.json), [LOCAL](examples/trace-local.json), [GROUP](examples/trace-group.json), [status](examples/esp32-status.json).

센서는 `value`, `seq`, `mono_ms` 등을 포함한다. 압력은 ADC 원값 0~4095, 조도는 lux 또는 오류 시 null. 보정값은 조도 어두움 270/밝음 520 lux, 압력 누움 590/해제 300. 이는 [10/10 상자 실측](../rpi5/sensor-calibration.md) 설정이며 고정 방식이 바뀌면 다시 측정한다. 센서값이 10초 이상 없으면 자동화 조건을 알 수 없음으로 처리한다.

전구 status의 `button_presses`, `output_on`, `last_seq`, `trace_dropped`를 수신 Trace·GPIO 결과와 대조한다. 단순 online은 신선한 센서·유효 Source 보장이 아니다.

## 4. 전달 보장과 장애

- QoS 1 중복은 `(device_id, boot_id, seq)`로 처리한다. PUBACK은 브로커 수신 확인이며 Pi DB commit 확인이 아니다.
- 전구 Trace 버퍼는 최근 256건, PUBACK 전 보관. 전원 손실·재부팅·overflow에는 완전 전달 보장이 없다. 누락과 `trace_dropped`를 기록한다.
- USB `TRACE {json}` mirror는 구현됐지만 정식 P0는 아래 카운터 대체안을 사용했다.
- 늦게 온 Trace는 원본 저장 후 이력으로 분리한다. 과거 기록으로 live Hold/LLM/정지를 새로 실행하지 않는다.
- 허브 MQTT 영구 세션은 미사용. 허브 정지 중 누락 사례는 원장 `pi-scene-c-03`에 있다.
- 최종 시연 경로의 조명 상태는 Trace 기반이다. Controller별 OnOff 구독·Matter 조도 구독은 후속 실물 검증으로 분리한다.

## 5. Kill Test 결과와 합의 반영

| 시험 | 근거·결과 |
|---|---|
| A→B→A 30회 | `EXP-2026-10-10-pi-p0-01`: CASE 90/90, 출처 오분류 0·누락 0 |
| LOCAL | 같은 원장, 10/10 |
| 생성 측 대조 | #15 사전 합의로 USB 대신 `last_seq +100`, `button_presses +10`, `trace_dropped +0`과 Pi 수신 대조 |
| GROUP | `pi-group-01`: 5/5, CASE와 별도 분류 |
| 재전송·지연 격리 | `pi-reconnect-02`: 2/2, live LLM·pause 0 |
| 현장 망 | #15 10/15 Pi 회신: 새 boot의 seq 1~11 연속, A/B CASE·LOCAL·세 판정 확인 |

E1~E6/E8/E10~E13의 전송·출처·LOCAL·버퍼 원칙은 Part 1 회신과 실물 결과로 반영했다. E7 SDK pin은 PR #14 기준이다. E14 확장 필드는 기존 필수 스키마를 바꾸지 않고 parser·예시에 구현됐다. E15 status·Source 신선도는 진단과 Pi 품질 판정으로 구분한다.

S1~S4/S9~S11/S14는 MQTT 센서 5 Hz·status·실측 문턱값으로 정리했다. S5 구독은 후속 검증, S6 Node ID·S7 계정은 적용, S8 네트워크는 현장 망 기록, S12 Fabric 2개는 확인, S13 USB는 카운터 대체안이다. 초기 E9 예비보드·초기화 절차는 향후 재등록 때 별도 확인한다.

근거: [PR #11](https://github.com/jinsan02/gonogo-aihome/pull/11), [펌웨어 #14](https://github.com/jinsan02/gonogo-aihome/pull/14), [통합 #15](https://github.com/jinsan02/gonogo-aihome/issues/15), [원장](../../experiments/registry.csv). 본선 종료는 모든 초기 제안·후속 검증의 완료를 의미하지 않는다.
