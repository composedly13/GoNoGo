"""Run demo scenes A/B/C end to end on a laptop with mocks only.

    python -m rpi5.app.simulate               # all scenes, Rule + mock nRF + mock LLM
    python -m rpi5.app.simulate --no-ai --no-llm
    python -m rpi5.app.simulate --journal tmp/run.jsonl

Output is a mock timeline: mock Source, fixture Tiny AI numbers, scripted
LLM answers. It is not a measurement and not Source Attribution evidence.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from dataclasses import asdict
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from agent import HoldService  # noqa: E402
from model.clients import NrfInferenceClient  # noqa: E402
from rpi5.app.esp_status import EspStatusBoard  # noqa: E402
from rpi5.app.hub import Hub, HubConfig, HubEvent  # noqa: E402
from rpi5.app.nrf_link import NrfLink, link_view  # noqa: E402
from rpi5.app.sensor_timeline import SensorTimeline  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.demo_room import MOCK_EPOCH, MOCK_FABRICS, DemoRoom  # noqa: E402
from agent import LlamaServerBackend, LlmSupervisor, http_health_probe  # noqa: E402
from rpi5.mocks.llm import RealTimeBackend, ScriptedLlmBackend, VirtualTimeSpawn, run_now  # noqa: E402
from rpi5.mocks.nrf_device import MockNrfBehavior, MockNrfTransport  # noqa: E402
from trace.recorder import SQLiteTraceRecorder  # noqa: E402

SCHEMA = ROOT / "configs" / "rpi5" / "internal-schema-v0.1.sql"
# Scripted answers use the same {"pattern", "action"} schema as the real model.
SCRIPTED_PATTERN = {"wait": "one_change", "notify": "back_and_forth", "ignore": "one_change"}
# Mock device ids for the three ESP rows (format of contract 5.1.3; not real boards).
MOCK_ESP = {"light": "esp32s3-a1b2c3", "pressure": "esp32s3-0000b2", "lux": "esp32s3-0000c3"}


def fixture_p_q(features: bytes) -> int:
    """Mock nRF fixture: rises with CASE source alternation (feature 64)."""

    return min(255, 40 + features[64] * 6)


def build(db_path: str, *, ai: bool, llm: bool, llm_answer: str | None = None,
          llm_delay_s: float = 0.8, llm_endpoint: str | None = None, llm_model_id: str = "real",
          nrf_device: str | None = None):
    """Mock room + hub. ``nrf_device`` swaps the mock nRF for a real board on that serial
    port (Pi <-> nRF integration run): mock Interactions, real features, real inference."""

    clock = VirtualClock(0.0)
    recorder = SQLiteTraceRecorder(db_path, SCHEMA)
    config = HubConfig()
    existing = {(b.fabric_context, b.case_peer_node_id)
                for b in recorder.list_bindings(config.registry_version)}
    for alias, key in (("A", "alpha"), ("B", "beta")):
        fabric, peer, _ = MOCK_FABRICS[key]
        if (fabric, peer) in existing:
            continue  # reopened database: keep the existing candidate
        recorder.register_pending_binding(
            registry_version=config.registry_version, fabric_context=fabric,
            case_peer_node_id=peer, controller_alias=alias,
        )
    nrf = None
    if ai and nrf_device is None:
        nrf = NrfInferenceClient(
            MockNrfTransport(clock, MockNrfBehavior(p_q_for=fixture_p_q)), clock=clock
        )
        nrf.handshake()
    backend = None
    spawn = VirtualTimeSpawn(clock, llm_delay_s)
    supervisor = None
    if llm and llm_endpoint:
        # Real llama-server in the loop: synchronous call, virtual time += wall time.
        real = LlamaServerBackend(llm_endpoint, model_id=llm_model_id)
        backend = RealTimeBackend(real, clock)
        supervisor = LlmSupervisor(real, http_health_probe(llm_endpoint))
        supervisor.check_once()  # health + one warm-up before the first Hold
        hold = HoldService(backend, clock=clock, spawn=run_now, supervisor=supervisor)
    else:
        if llm:
            kwargs = {"advance_clock": False}
            backend = (ScriptedLlmBackend(clock, **kwargs) if llm_answer is None
                       else ScriptedLlmBackend(clock, llm_answer, **kwargs))
        hold = HoldService(backend, clock=clock, spawn=spawn)
    room = DemoRoom(None, clock)
    hub = Hub(config, recorder, clock=clock, automation_a=room.a, nrf=nrf, hold=hold,
              utc_clock=lambda: MOCK_EPOCH + timedelta(seconds=clock()))
    room.hub = hub
    room.before_tick.append(spawn.run_due)
    esp = EspStatusBoard(MOCK_ESP)

    def esp_status() -> dict:
        # Mock boards are fresh at every refresh; sensor rows show the room's mock values.
        now = clock()
        esp.update(room.light.device_id, room.light.status(), now)
        for role, value in (("pressure", room.pressure), ("lux", room.lux)):
            esp.update(MOCK_ESP[role], {"online": True, "fw_version": "mock", "fabrics": 0}, now)
            esp.observe(MOCK_ESP[role], role, now, value)
        esp.poll(now)
        return {"esp": esp.view(now), "esp_evidence": esp.evidence(now)}

    hub.status_providers.append(esp_status)
    timeline = SensorTimeline({})  # mock values are normalized; no thresholds shown

    def sensor_tick() -> None:
        timeline.reading("lux", room.lux)
        timeline.reading("pressure", room.pressure)
        now = clock()
        for data in timeline.check({"lux": room.a.condition(now), "pressure": room.b.condition(now)}):
            hub.note("sensor_state", **data)

    room.before_tick.append(sensor_tick)
    # Mock lux is a fixed room value, so only the switch evidence is fed (no light-to-lux check).
    hub.subscribe(lambda e: esp.on_trace(e.data.get("source_class"), None, clock())
                  if e.kind == "trace" else None)
    if supervisor is not None:
        hub.status_providers.append(lambda: {"llm": supervisor.status()})
        hub.llm_supervisor = supervisor
    if ai and nrf_device is not None:
        from model.clients.serial_posix import PosixSerialTransport

        # Real board: wall-clock timeouts (150 ms), ping/reopen every 5 s like the live hub.
        link = NrfLink(lambda: PosixSerialTransport(nrf_device, baud=115200), kind="device",
                       note=lambda **kw: hub.note("input_status", source="nrf", **kw),
                       attach=hub.attach_nrf)
        link.tick()
        room.before_tick.append(link.tick)
        hub.status_providers.append(lambda: {"nrf": link.status()})
        hub.nrf_link = link
    elif nrf is not None:
        hub.status_providers.append(lambda: {"nrf": link_view(nrf, kind="mock", configured=True)})
    return clock, recorder, hub, room


def run_demo(room: DemoRoom) -> None:
    """Demo v1.1 scene script (times are scene-relative, unmeasured)."""

    room.scene("A")
    room.press_local("OFF")
    room.run_for(4.0)           # A ON at +1.5, then stable -> Go

    room.scene("B")
    room.press_local("OFF")
    room.lie_down()
    room.run_for(6.0)           # A ON +1.5, B OFF +3.0 -> No-Go, A paused

    room.stand_up()             # B -> C transition (D4 order)
    room.run_for(1.0)
    room.release_a()
    room.run_for(2.0)           # A ON confirmed before the scene marker
    room.scene("C")
    room.press_local("OFF")
    room.run_for(37.9)          # A ON +1.5, long quiet gap
    room.lie_down()
    room.run_for(8.0)           # B OFF ~+40.5 -> Hold, A ON -> No-Go, B OFF


def describe(event: HubEvent) -> str | None:
    d = event.data
    if event.kind == "trace":
        who = d["candidate"] or d["source_class"]
        return (f"Trace  {who:<5} {d['command']:<3} {'ON' if d['pre'] else 'OFF'}→"
                f"{'ON' if d['post'] else 'OFF'}  Δt={d['delta_t_s']:.1f}s  출처={d['source_evidence']}")
    if event.kind == "decision":
        ai = d["ai"]
        ai_text = "AI 꺼짐" if ai["ai_source"] == "off" else (
            f"AI[{ai['ai_source']}] p={ai['p_repeat']} c={ai['confidence']}")
        gap = "" if d["gap_s"] is None else f" gap={d['gap_s']:.1f}s"
        return f"판정   {d['decision']:<5} ({d['reason']}{gap})  {ai_text}"
    if event.kind == "a_paused":
        return f"실행   A 다음 생성 정지 (지연 {d['latency_s'] * 1000:.0f}ms, 모의)"
    if event.kind == "hold_requested":
        return f"Hold   LLM 요청 선택지={d['allowed']} 장면 호출={d['calls_scene']} 누적={d['calls_total']}"
    if event.kind == "hold_resolved":
        return f"Hold   결과={d['status']} 행동={d['action']} 적용={d['applied']} 이유={d['reason']}"
    if event.kind == "scene_reset":
        return f"──── 장면 {event.scene} (A 정지 유지={d['a_paused']}) ────"
    if event.kind == "a_released":
        return "운영   A 정지 해제(시연 조작) — 판정 창 새로 시작"
    if event.kind == "trace_not_judged":
        return f"기록   판정 제외: {d.get('rejection') or d.get('sequence_status')}"
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Mock end-to-end run of demo scenes A/B/C")
    parser.add_argument("--no-ai", action="store_true", help="Rule only, no mock nRF")
    parser.add_argument("--no-llm", action="store_true", help="LLM disabled: Hold falls back to wait")
    parser.add_argument("--llm-delay", type=float, default=0.8,
                        help="scripted LLM latency in virtual seconds (>2.5 shows timeout)")
    parser.add_argument("--llm-answer", choices=("wait", "notify", "ignore"), default="wait")
    parser.add_argument("--llm-endpoint", help="use a real local llama-server instead of the script")
    parser.add_argument("--nrf-device", help="use a real nRF54 board on this serial port")
    parser.add_argument("--journal", help="write every hub event as JSON lines")
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as tmp:
        answer = json.dumps({"pattern": SCRIPTED_PATTERN[args.llm_answer],
                             "action": args.llm_answer})
        clock, recorder, hub, room = build(
            str(Path(tmp) / "sim.sqlite3"), ai=not args.no_ai, llm=not args.no_llm,
            llm_answer=answer, llm_delay_s=args.llm_delay, llm_endpoint=args.llm_endpoint,
            llm_model_id="lfm2.5-1.2b-instruct-q4_k_m", nrf_device=args.nrf_device)
        try:
            run_demo(room)
        finally:
            recorder.close()
    print("MOCK RUN — 모의 출처·고정 AI 값·스크립트 LLM 답. 측정값이 아닙니다.")
    for event in hub.events:
        line = describe(event)
        if line:
            print(f"{event.at_mono_s:7.1f}s  {line}")
    print("요약:", json.dumps(hub.snapshot(), ensure_ascii=False))
    if args.journal:
        out = Path(args.journal)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as fh:
            for event in hub.events:
                fh.write(json.dumps(asdict(event), ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
