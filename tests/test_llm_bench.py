"""LLM bench + llama.cpp backend over real loopback HTTP with a fake server.

The fake server imitates llama-server's OpenAI-compatible response shape.
No model runs; the numbers are not measurements.
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "rpi5"))

import llm_bench  # noqa: E402
from agent import BackendError, LlamaServerBackend  # noqa: E402


def fake_server(answer: str, status: int = 200):
    seen: list[dict] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append(body)
            payload = json.dumps({"model": "fake-model",
                                  "choices": [{"message": {"content": answer}}]}).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


class LlmBenchTests(unittest.TestCase):
    def backend(self, answer: str):
        server, seen = fake_server(answer)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        return LlamaServerBackend(f"http://127.0.0.1:{port}", model_id="fake"), seen

    def test_case_set_is_balanced_and_keyed_by_hold_spec_v2(self) -> None:
        from agent.prompt import reference_answer

        keys = [reference_answer(llm_bench.make_request(rows, 0.0))[1]
                for rows in llm_bench.CASES.values()]
        self.assertEqual((len(keys), keys.count("wait"), keys.count("notify")), (33, 18, 15))

    def test_always_wait_model_fails_the_accuracy_gate(self) -> None:
        # The old failure mode: a model that answers "wait" to everything.
        backend, seen = self.backend('{"pattern": "one_change", "action": "wait"}')
        result = llm_bench.run_bench(backend)
        self.assertEqual(result["statuses"], {"accepted": 33})
        self.assertEqual(result["recall"], {"wait": "18/18", "notify": "0/15"})
        self.assertAlmostEqual(result["action_accuracy"], 18 / 33, places=3)
        self.assertFalse(result["passed"])
        # This fake has no prefix-state endpoints, so the bench used the plain chat path.
        self.assertFalse(result["prefix_cache"])
        chats = [body for body in seen if "response_format" in body]
        self.assertEqual(chats[0]["response_format"]["schema"]["properties"]["action"]["enum"],
                         ["wait", "notify", "ignore"])
        self.assertEqual(chats[0]["messages"][0]["content"], chats[1]["messages"][0]["content"])
        self.assertTrue(result["prompt"].startswith("hold-prompt-v2#"))

    def test_spec_following_model_passes(self) -> None:
        from agent.backend import RawAnswer
        from agent.prompt import build_messages

        class FactReader:
            """Answers from the Facts line only, as the prompt's examples teach."""

            model_id = "fact-reader"

            def complete(self, request, timeout_s):
                facts = build_messages(request)[1]["content"]
                reversals = int(facts.split("reversals_between_S1_S2=")[1].split(",")[0])
                pattern, action = (("back_and_forth", "notify") if reversals >= 2
                                   else ("one_change", "wait"))
                return RawAnswer(json.dumps({"pattern": pattern, "action": action}), self.model_id)

        result = llm_bench.run_bench(FactReader())
        self.assertEqual((result["action_accuracy"], result["passed"]), (1.0, True))

    def test_disallowed_answer_is_counted_invalid(self) -> None:
        backend, _ = self.backend('{"pattern": "one_change", "action": "pause"}')
        result = llm_bench.run_bench(backend)
        self.assertEqual(result["statuses"], {"invalid": 33})
        self.assertFalse(result["passed"])

    def test_server_errors_become_backend_errors(self) -> None:
        server, _ = fake_server("x", status=500)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        backend = LlamaServerBackend(f"http://127.0.0.1:{server.server_address[1]}")
        with self.assertRaises(BackendError):
            backend.complete(llm_bench.make_request(llm_bench.CASES["rev1_A_on_B_off_g30"], 0.0), 1.0)
        unreachable = LlamaServerBackend("http://127.0.0.1:9")
        with self.assertRaises(BackendError):
            unreachable.complete(llm_bench.make_request(llm_bench.CASES["rev1_A_on_B_off_g30"], 0.0), 0.5)


if __name__ == "__main__":
    unittest.main()
