"""Dashboard server tests on loopback with the mock room (no external network)."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from rpi5.app.serve import build_mock_loop  # noqa: E402
from rpi5.dashboard.server import make_server  # noqa: E402

TOKEN = "test-operator-token"


class DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=scratch)
        ready = threading.Event()

        def run_hub() -> None:
            # SQLite connections stay on the thread that runs the hub loop.
            self.loop, self.bus, self.recorder, self.room = build_mock_loop(
                str(Path(self.tmp.name) / "dash.sqlite3"), ai=False, llm=False)
            ready.set()
            try:
                self.loop.run()
            finally:
                self.recorder.close()

        self.runner = threading.Thread(target=run_hub, daemon=True)
        self.runner.start()
        self.assertTrue(ready.wait(5))
        self.server = make_server(self.loop, self.bus, host="127.0.0.1", port=0,
                                  operator_token=TOKEN, mock_controls=True)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self) -> None:
        self.loop.stop()
        self.runner.join(timeout=2)
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=3) as response:
            return response.status, response.headers, response.read()

    def post(self, body: dict, token: str | None = TOKEN):
        data = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if token is not None:
            headers["X-Operator-Token"] = token
        request = urllib.request.Request(self.base + "/api/command", data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_pages_and_state(self) -> None:
        status, headers, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers["Content-Type"])
        self.assertIn("Go / No-Go".encode("utf-8"), body)
        self.assertIn("Matter Interaction Decision Relay".encode("utf-8"), body)
        self.assertIn("Hold일 때만 제한 호출".encode("utf-8"), body)
        self.assertIn("생체 신호는 표시하거나 판단에 사용하지 않습니다".encode("utf-8"), body)
        self.assertIn("심사관용 · 읽기 전용".encode("utf-8"), body)
        self.assertIn("A 정지 12~15초 남으면 인형 제거".encode("utf-8"), body)
        self.assertEqual(self.get("/operator")[0], 200)
        state = json.loads(self.get("/api/state")[2])
        self.assertEqual(state["mode"], "mock")
        self.assertTrue(state["mock_controls"])

    def test_demo_cue_uses_real_scene_counts_and_local_off(self) -> None:
        self.assertEqual(self.post({"name": "scene", "args": {"scene": "C"}})[0], 200)
        before = json.loads(self.get("/api/state")[2])
        self.assertEqual(before["scene_decisions"], {"Go": 0, "No-Go": 0, "Hold": 0})
        self.assertIsNone(before["scene_local_off_at_s"])

        self.assertEqual(self.post({"name": "mock_local", "args": {"command": "OFF"}})[0], 200)
        after = json.loads(self.get("/api/state")[2])
        self.assertIsNotNone(after["scene_local_off_at_s"])
        self.assertGreaterEqual(after["scene_decisions"]["Go"], 1)
        self.assertEqual(after["scene_decisions"], after["decisions"])

        self.assertEqual(self.post({"name": "scene", "args": {"scene": "A"}})[0], 200)
        next_scene = json.loads(self.get("/api/state")[2])
        self.assertEqual(next_scene["scene_decisions"], {"Go": 0, "No-Go": 0, "Hold": 0})
        self.assertIsNone(next_scene["scene_local_off_at_s"])
        self.assertGreaterEqual(next_scene["decisions"]["Go"], 1)

    def test_commands_need_the_operator_token(self) -> None:
        self.assertEqual(self.post({"name": "scene", "args": {"scene": "A"}}, token=None)[0], 403)
        self.assertEqual(self.post({"name": "scene", "args": {"scene": "A"}}, token="wrong")[0], 403)
        status, body = self.post({"name": "scene", "args": {"scene": "A"}})
        self.assertEqual((status, body["ok"], body["scene"]), (200, True, "A"))

    def test_unknown_and_invalid_commands_are_refused(self) -> None:
        self.assertEqual(self.post({"name": "matter_on"})[1]["error"], "unknown_command")
        self.assertEqual(self.post({"name": "scene", "args": {"scene": "Z"}})[0], 409)
        self.assertEqual(self.post({"name": "mock_local", "args": {"command": "TOGGLE"}})[0], 409)

    def test_event_stream_replays_and_streams(self) -> None:
        self.post({"name": "scene", "args": {"scene": "B"}})
        self.post({"name": "mock_local", "args": {"command": "OFF"}})
        with urllib.request.urlopen(self.base + "/events", timeout=3) as stream:
            self.assertIn("text/event-stream", stream.headers["Content-Type"])
            kinds = []
            while "trace" not in kinds:
                line = stream.readline().decode("utf-8").strip()
                if line.startswith("data: "):
                    message = json.loads(line[6:])
                    kinds.append(message["event"]["kind"] if message["type"] == "event" else "state")
        self.assertEqual(kinds[0], "state")
        self.assertIn("scene_reset", kinds)

    def test_hub_loop_survives_a_failing_command(self) -> None:
        def boom(_args):
            raise RuntimeError("simulated fault")

        self.loop._handlers["boom"] = boom
        status, body = self.post({"name": "boom"})
        self.assertEqual((status, body["error"]), (409, "internal:RuntimeError"))
        self.assertEqual(self.post({"name": "scene", "args": {"scene": "A"}})[0], 200)
        self.assertEqual(self.loop.errors, 1)
        del self.loop._handlers["boom"]

    def test_state_is_the_loop_snapshot_and_counts_hub_errors(self) -> None:
        def boom(_args):
            raise RuntimeError("simulated fault")

        self.loop._handlers["boom"] = boom
        self.post({"name": "boom"})
        del self.loop._handlers["boom"]
        self.post({"name": "scene", "args": {"scene": "C"}})
        state = json.loads(self.get("/api/state")[2])
        self.assertEqual((state["scene"], state["hub_errors"]), ("C", 1))

    def test_a_started_slow_command_is_never_reported_as_not_applied(self) -> None:
        import time

        applied = threading.Event()

        def slow(_args):
            time.sleep(0.7)
            applied.set()
            return {}

        self.loop._handlers["slow"] = slow
        from rpi5.app.runtime import OperatorCommand

        result = self.loop.submit(OperatorCommand("slow"), timeout_s=0.5)
        del self.loop._handlers["slow"]
        self.assertTrue(applied.is_set())
        self.assertTrue(result["ok"])

    def test_no_route_can_pause_b_or_send_matter(self) -> None:
        handlers = set(self.loop._handlers)
        self.assertEqual(handlers, {"scene", "release_a", "ai", "mock_local",
                                    "mock_lie_down", "mock_stand_up"})


if __name__ == "__main__":
    unittest.main()
