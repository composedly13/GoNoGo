"""Saved fixed-prompt state (fast path) of LlamaServerBackend, against a fake llama-server.

The fake imitates the b11172 endpoints the backend uses: /apply-template,
/completion, /slots/<id>?action=..., /v1/chat/completions. No model runs.
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from agent import HoldRequest, InteractionEvidence, LlamaServerBackend, LlmSupervisor  # noqa: E402
from agent.prompt import SYSTEM_PROMPT, build_messages  # noqa: E402
from gate import DEMO_HOLD_ACTIONS  # noqa: E402

ANSWER = '{"pattern":"one_change","action":"wait"}'


class FakeLlama:
    def __init__(self, *, slots: bool = True, splittable: bool = True) -> None:
        self.slots = slots
        self.splittable = splittable
        self.calls: list[tuple[str, dict]] = []
        self.saved: dict[str, str] = {}
        self.cache = ""
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                return

            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.calls.append((self.path, body))
                status, reply = fake.handle(self.path, body)
                payload = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def handle(self, path: str, body: dict):
        if path == "/apply-template":
            system, user = body["messages"][0]["content"], body["messages"][1]["content"]
            tail = "<A>" if self.splittable or "@@" in user else "<A2>"
            return 200, {"prompt": f"<S>{system}<U>{user}{tail}"}
        if path.startswith("/slots/"):
            if not self.slots:
                return 501, {"error": "slot save path not set"}
            action = path.split("action=")[1]
            if action == "erase":
                self.cache = ""
            elif action == "save":
                self.saved[body["filename"]] = self.cache
            elif action == "restore":
                if body["filename"] not in self.saved:
                    return 400, {"error": "missing"}
                self.cache = self.saved[body["filename"]]
            return 200, {"id_slot": 0}
        if path == "/completion":
            prompt = body["prompt"]
            reused = len(self.cache) if prompt.startswith(self.cache) else 0
            self.cache = prompt
            content = "" if body["n_predict"] == 0 else ANSWER
            return 200, {"content": content, "timings": {"prompt_n": len(prompt) - reused}}
        if path == "/v1/chat/completions":
            return 200, {"choices": [{"message": {"content": ANSWER}}], "timings": {"prompt_n": 999}}
        return 404, {}


def hold_request() -> HoldRequest:
    evidence = (InteractionEvidence(uuid4(), "CASE", "case:a", "ON", False, True, 1.5),
                InteractionEvidence(uuid4(), "CASE", "case:b", "OFF", True, False, 38.5))
    return HoldRequest(uuid4(), uuid4(), uuid4(), evidence, DEMO_HOLD_ACTIONS, 1.0, 3.5,
                       demo_scope=True)


class PrefixCacheTests(unittest.TestCase):
    def fake(self, **kwargs) -> FakeLlama:
        server = FakeLlama(**kwargs)
        self.addCleanup(server.close)
        return server

    def test_prepare_saves_the_fixed_prefix_and_each_call_restores_it(self) -> None:
        server = self.fake()
        backend = LlamaServerBackend(server.url, model_id="lfm")
        self.assertTrue(backend.prepare())
        self.assertEqual(list(server.saved.values()), [f"<S>{SYSTEM_PROMPT}<U>"])
        request = hold_request()
        answer = backend.complete(request, 2.5)
        self.assertEqual(answer.text, ANSWER)
        paths = [p for p, _ in server.calls[-2:]]
        self.assertEqual(paths, ["/slots/0?action=restore", "/completion"])
        body = server.calls[-1][1]
        facts = build_messages(request)[1]["content"]
        self.assertEqual(body["prompt"], f"<S>{SYSTEM_PROMPT}<U>{facts}<A>")
        self.assertEqual(body["temperature"], 0)
        self.assertIn("json_schema", body)
        # Only the facts line and the template tail were processed after the restore.
        self.assertEqual(backend.last_timings["prompt_n"], len(facts) + len("<A>"))

    def test_server_without_slot_path_uses_the_plain_chat_path(self) -> None:
        server = self.fake(slots=False)
        backend = LlamaServerBackend(server.url)
        self.assertFalse(backend.prepare())
        self.assertEqual(backend.prefix_error, "HTTPError")
        self.assertEqual(backend.complete(hold_request(), 2.5).text, ANSWER)
        self.assertEqual(server.calls[-1][0], "/v1/chat/completions")

    def test_template_that_cannot_be_split_is_not_used(self) -> None:
        server = self.fake(splittable=False)
        backend = LlamaServerBackend(server.url)
        self.assertFalse(backend.prepare())
        self.assertEqual(backend.prefix_error, "template_not_splittable")

    def test_lost_state_falls_back_in_the_same_call_and_the_supervisor_rebuilds_it(self) -> None:
        server = self.fake()
        backend = LlamaServerBackend(server.url)
        supervisor = LlmSupervisor(backend, lambda: "ok")
        supervisor.check_once()  # warm-up prepares the state
        self.assertTrue(supervisor.status()["prefix_cache"])
        server.saved.clear()  # e.g. /run was wiped
        self.assertEqual(backend.complete(hold_request(), 2.5).text, ANSWER)
        self.assertEqual(server.calls[-1][0], "/v1/chat/completions")
        self.assertTrue(backend.prefix_error.startswith("restore:"))
        supervisor.check_once()
        self.assertTrue(backend.prefix_ready)
        backend.complete(hold_request(), 2.5)
        self.assertEqual(server.calls[-1][0], "/completion")


class TransportFaultTests(unittest.TestCase):
    def test_truncated_or_garbled_http_reply_is_a_backend_error(self) -> None:
        import http.client
        from unittest.mock import patch

        from agent.backend import BackendError

        backend = LlamaServerBackend("http://127.0.0.1:9")
        for fault in (http.client.IncompleteRead(b"{"), http.client.BadStatusLine("x"),
                      UnicodeDecodeError("utf-8", bytes([255]), 0, 1, "bad")):
            with self.subTest(fault=type(fault).__name__):
                with patch("urllib.request.urlopen", side_effect=fault):
                    with self.assertRaises(BackendError):
                        backend._post("/completion", {}, 1.0)


if __name__ == "__main__":
    unittest.main()
