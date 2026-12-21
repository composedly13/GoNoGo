"""Start the hub loop and the dashboard.

    python -m rpi5.app.serve --mock                 # laptop rehearsal with the mock room
    python -m rpi5.app.serve --mock --host 0.0.0.0  # reachable from another device on the LAN
    python -m rpi5.app.serve --config /etc/gonogo/hub.toml   # live (Pi): MQTT + chip-tool

Open ``http://<host>:<port>/`` for the presenter screen and the printed
``/operator#t=...`` link for the operator screen. The token stays in the URL
fragment, which browsers never send to the server.

Live mode needs GONOGO_OPERATOR_TOKEN in the environment when the dashboard
binds to a non-loopback address, so the token never lands in the journal.
"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from rpi5.app import simulate  # noqa: E402
from rpi5.app.runtime import EventBus, HubLoop  # noqa: E402
from rpi5.dashboard.server import make_server  # noqa: E402


def _strict_bool(value) -> bool:
    if type(value) is not bool:
        raise ValueError("enabled must be true or false")
    return value


def mock_handlers(hub, room) -> dict:
    def scene(args):
        room.scene(str(args["scene"]))
        return {"scene": hub.scene}

    def release_a(_args):
        return {"released": hub.release_a()}

    def ai(args):
        return {"ai_enabled": hub.set_ai_enabled(_strict_bool(args.get("enabled")))}

    def mock_local(args):
        command = str(args.get("command", "OFF"))
        if command not in ("ON", "OFF"):
            raise ValueError("command must be ON or OFF")
        room.press_local(command)
        return {}

    def mock_lie_down(_args):
        room.lie_down()
        return {}

    def mock_stand_up(_args):
        room.stand_up()
        return {}

    return {
        "scene": scene, "release_a": release_a, "ai": ai, "mock_local": mock_local,
        "mock_lie_down": mock_lie_down, "mock_stand_up": mock_stand_up,
    }


def build_mock_loop(db_path: str, *, ai: bool = True, llm: bool = True, llm_delay_s: float = 0.8,
                    llm_endpoint: str | None = None, nrf_device: str | None = None):
    clock, recorder, hub, room = simulate.build(db_path, ai=ai, llm=llm, llm_delay_s=llm_delay_s,
                                                llm_endpoint=llm_endpoint, nrf_device=nrf_device,
                                                llm_model_id="lfm2.5-1.2b-instruct-q4_k_m")
    bus = EventBus()
    supervisor = getattr(hub, "llm_supervisor", None)
    if supervisor is not None:
        supervisor.start(5.0)  # keep watching the real llama-server
    step_s = room.step_s
    loop = HubLoop(hub, bus, handlers=mock_handlers(hub, room),
                   step=lambda _dt: room.run_for(step_s), tick_s=step_s)
    return loop, bus, recorder, room


def live_handlers(hub) -> dict:
    return {
        "scene": lambda args: (hub.scene_reset(str(args["scene"])), {"scene": hub.scene})[1],
        "release_a": lambda _args: {"released": hub.release_a()},
        "ai": lambda args: {"ai_enabled": hub.set_ai_enabled(_strict_bool(args.get("enabled")))},
    }


def run_live(config_path: str, host: str | None, port: int | None) -> int:
    from rpi5.app.config import load_settings
    from rpi5.app.live import build_live

    settings = load_settings(config_path)
    if settings.runtime.mode != "live":
        raise SystemExit("config runtime.mode must be live for --config (use --mock for rehearsal)")
    host = host or settings.dashboard.bind
    port = port or settings.dashboard.port
    token = os.environ.get("GONOGO_OPERATOR_TOKEN", "")
    loopback = host in ("127.0.0.1", "localhost", "::1")
    if not token:
        if not loopback:
            raise SystemExit("set GONOGO_OPERATOR_TOKEN before exposing the dashboard on the LAN")
        token = secrets.token_urlsafe(16)
    live = build_live(settings)
    try:
        bus = EventBus()
        loop = HubLoop(live.hub, bus, handlers=live_handlers(live.hub), step=live.step, tick_s=0.05)
        server = make_server(loop, bus, host=host, port=port, operator_token=token,
                             mock_controls=False)
    except BaseException:
        live.close()  # e.g. port in use: stop chip-tool/mosquitto_sub children and close the DB
        raise
    threading.Thread(target=server.serve_forever, name="dashboard", daemon=True).start()
    print(f"LIVE hub running. Presenter: http://{host}:{port}/")
    if loopback and not os.environ.get("GONOGO_OPERATOR_TOKEN"):
        print(f"Operator:  http://{host}:{port}/operator#t={token}")
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    finally:
        loop.stop()
        server.shutdown()
        server.server_close()
        live.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Go/No-Go hub dashboard")
    parser.add_argument("--mock", action="store_true", help="run the mock room")
    parser.add_argument("--config", help="hub.toml for live mode")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int)
    parser.add_argument("--no-ai", action="store_true")
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--llm-delay", type=float, default=0.8)
    parser.add_argument("--llm-endpoint", help="mock room with a real local llama-server")
    parser.add_argument("--nrf-device", help="mock room with a real nRF54 board (e.g. /dev/gonogo-nrf)")
    args = parser.parse_args(argv)
    if args.mock == bool(args.config):
        parser.error("choose exactly one of --mock or --config")
    if args.config:
        return run_live(args.config, args.host, args.port)
    args.host = args.host or "127.0.0.1"
    args.port = args.port or 8081

    token = os.environ.get("GONOGO_OPERATOR_TOKEN") or secrets.token_urlsafe(16)
    scratch = ROOT / "tmp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        loop, bus, recorder, _room = build_mock_loop(
            str(Path(tmp) / "serve.sqlite3"), ai=not args.no_ai, llm=not args.no_llm,
            llm_delay_s=args.llm_delay, llm_endpoint=args.llm_endpoint, nrf_device=args.nrf_device)
        server = make_server(loop, bus, host=args.host, port=args.port,
                             operator_token=token, mock_controls=True)
        threading.Thread(target=server.serve_forever, name="dashboard", daemon=True).start()
        shown = "localhost" if args.host in ("127.0.0.1", "0.0.0.0") else args.host
        print(f"MOCK hub running. Presenter: http://{shown}:{args.port}/")
        print(f"Operator:  http://{shown}:{args.port}/operator#t={token}")
        try:
            loop.run()
        except KeyboardInterrupt:
            pass
        finally:
            loop.stop()
            server.shutdown()
            server.server_close()
            loop.hub.close()
            recorder.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
