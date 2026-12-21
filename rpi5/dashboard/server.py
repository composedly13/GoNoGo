"""Dashboard HTTP server: presenter view, operator view, SSE event stream.

Routes
  GET  /             presenter screen (read-only)
  GET  /operator     operator screen (buttons need the operator token)
  GET  /events       SSE: replayed recent events, then live events/state
  GET  /api/state    current hub snapshot
  POST /api/command  {"name": ..., "args": {...}} with X-Operator-Token

No route sends a Matter Command or pauses B. Commands are executed by the
hub loop thread, never by the HTTP thread. Stdlib only.
"""

from __future__ import annotations

import hmac
import json
import queue
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from rpi5.app.runtime import EventBus, HubLoop, OperatorCommand

STATIC = Path(__file__).resolve().parent / "static"
MAX_BODY = 4096


def make_handler(loop: HubLoop, bus: EventBus, *, operator_token: str,
                 mock_controls: bool) -> type[BaseHTTPRequestHandler]:
    page = (STATIC / "index.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        server_version = "gonogo-dashboard/0.1"

        def log_message(self, fmt: str, *args: Any) -> None:  # keep tokens out of logs
            return

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, payload: dict[str, Any]) -> None:
            self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path in ("/", "/operator"):
                self._send(HTTPStatus.OK, page, "text/html; charset=utf-8")
            elif path == "/api/state":
                self._json(HTTPStatus.OK, {**loop.state, "mock_controls": mock_controls})
            elif path == "/events":
                self._stream()
            else:
                self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/api/command":
                return self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not_found"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if length <= 0 or length > MAX_BODY:
                self.close_connection = True
                return self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "body_size"})
            raw = self.rfile.read(length)  # drain before any reply
            token = self.headers.get("X-Operator-Token", "")
            if not operator_token or not hmac.compare_digest(token.encode(), operator_token.encode()):
                return self._json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "operator_token"})
            try:
                body = json.loads(raw.decode("utf-8"))
                if not isinstance(body, dict) or not isinstance(body.get("name"), str):
                    raise ValueError("command must be an object with a string name")
                name = body["name"]
                args = body.get("args") or {}
                if not isinstance(args, dict):
                    raise ValueError
            except (ValueError, KeyError, UnicodeDecodeError):
                return self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "bad_json"})
            if name.startswith("mock_") and not mock_controls:
                return self._json(HTTPStatus.FORBIDDEN, {"ok": False, "error": "mock_only"})
            result = loop.submit(OperatorCommand(name, args))
            self._json(HTTPStatus.OK if result.get("ok") else HTTPStatus.CONFLICT, result)

        def _stream(self) -> None:
            client, replay = bus.subscribe()
            try:
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Accel-Buffering", "no")
                self.end_headers()
                hello = {"type": "state", "state": {**loop.state, "mock_controls": mock_controls}}
                for message in [hello, *replay]:
                    self._sse(message)
                while True:
                    try:
                        self._sse(client.get(timeout=15))
                    except queue.Empty:
                        if not bus.is_subscribed(client):
                            break  # dropped as too slow: close so the browser reconnects
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                        continue
                    if not bus.is_subscribed(client) and client.empty():
                        break
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                bus.unsubscribe(client)

        def _sse(self, message: dict[str, Any]) -> None:
            data = json.dumps(message, ensure_ascii=False, default=str)
            self.wfile.write(f"data: {data}\n\n".encode("utf-8"))
            self.wfile.flush()

    return Handler


def make_server(loop: HubLoop, bus: EventBus, *, host: str, port: int, operator_token: str,
                mock_controls: bool) -> ThreadingHTTPServer:
    handler = make_handler(loop, bus, operator_token=operator_token, mock_controls=mock_controls)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
