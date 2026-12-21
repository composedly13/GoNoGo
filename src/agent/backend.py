"""Small LLM backends for Hold. No model is downloaded or started here.

``LlamaServerBackend`` talks to an already-running local llama.cpp server
(b11172) with stdlib ``urllib``. The endpoint must be loopback.

Fast path, used when ``prepare()`` succeeds:
1. ``prepare()`` splits the chat template around the user message.
2. It processes the fixed part once: system prompt, two examples, and template
   tokens (about 140 tokens).
3. It saves that model state to a slot file (``--slot-save-path``).
4. Each Hold restores the state, then sends the whole prompt to
   ``/completion``. The server sees the cached prefix and processes only the
   facts line (about 34 tokens).

The hybrid LFM2 model cannot roll its state back to a shared prefix, so the
cache must hold *exactly* the prefix when a request arrives; restoring a saved
slot gives that. Laptop, LFM2.5-1.2B Q4_K_M: processed tokens 175 -> 34,
call 0.64 -> 0.31 s, accuracy unchanged.

Without a slot path, or if any step fails, the backend falls back to the
plain chat endpoint. That path gives the same answers, only slower.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any, Protocol
from urllib.parse import urlparse

from .contracts import HoldRequest
from .prompt import SYSTEM_PROMPT, answer_schema, build_messages, prompt_fingerprint

_MARKER = "@@GONOGO_HOLD_FACTS@@"


@dataclass(frozen=True)
class RawAnswer:
    text: str
    model_id: str | None


class HoldBackend(Protocol):
    model_id: str

    def complete(self, request: HoldRequest, timeout_s: float) -> RawAnswer: ...


class BackendError(RuntimeError):
    pass


class LlamaServerBackend:
    def __init__(self, endpoint: str = "http://127.0.0.1:8080", *, model_id: str = "unconfigured",
                 max_tokens: int = 32, slot_id: int = 0) -> None:
        parsed = urlparse(endpoint)
        if parsed.scheme != "http" or parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Hold LLM endpoint must be a local loopback http server")
        self._base = endpoint.rstrip("/")
        self.model_id = model_id
        self._max_tokens = max_tokens
        self._slot = slot_id
        self._slot_file = f"gonogo-hold-{prompt_fingerprint()}.bin"
        self._template: tuple[str, str] | None = None  # (before user text, after user text)
        self.prefix_ready = False
        self.prefix_error: str | None = None
        self.last_timings: dict[str, Any] | None = None

    # -- HTTP -----------------------------------------------------------------
    def _post(self, path: str, body: dict, timeout_s: float) -> dict:
        http = urllib.request.Request(
            self._base + path, data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            with urllib.request.urlopen(http, timeout=max(0.05, timeout_s)) as response:
                document = json.loads(response.read(65536).decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError,
                HTTPException) as exc:  # ValueError covers bad JSON and UTF-8
            raise BackendError(exc.__class__.__name__) from exc
        if not isinstance(document, dict):
            raise BackendError("unexpected_response_shape")
        return document

    # -- fixed-prefix state -----------------------------------------------------
    def prepare(self, timeout_s: float = 30.0) -> bool:
        """Process and save the fixed prompt state once (after every server start)."""

        self.prefix_ready = False
        try:
            marked = self._post("/apply-template", {"messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": _MARKER}]}, timeout_s)["prompt"]
            before, _, after = str(marked).partition(_MARKER)
            if not after and _MARKER not in str(marked):
                raise BackendError("template_without_user_text")
            probe = "Facts: reversals_between_S1_S2=1, gap_s=1.0, person_input_before=no."
            check = self._post("/apply-template", {"messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": probe}]}, timeout_s)["prompt"]
            if check != before + probe + after:
                raise BackendError("template_not_splittable")
            self._template = (before, after)
            self._post(f"/slots/{self._slot}?action=erase", {}, timeout_s)
            self._post("/completion", {"prompt": before, "n_predict": 0, "cache_prompt": True,
                                       "id_slot": self._slot}, timeout_s)
            self._post(f"/slots/{self._slot}?action=save", {"filename": self._slot_file}, timeout_s)
        except (BackendError, KeyError, TypeError) as exc:
            self.prefix_error = str(exc) or exc.__class__.__name__
            return False
        self.prefix_ready = True
        self.prefix_error = None
        return True

    # -- calls --------------------------------------------------------------------
    def build_body(self, request: HoldRequest) -> dict:
        """Plain chat request (fallback path)."""

        return {
            "messages": build_messages(request),
            "temperature": 0,
            "max_tokens": self._max_tokens,
            "response_format": {"type": "json_object", "schema": answer_schema(request)},
        }

    def complete(self, request: HoldRequest, timeout_s: float) -> RawAnswer:
        deadline = time.monotonic() + max(0.05, timeout_s)
        if self.prefix_ready and self._template is not None:
            try:
                self._post(f"/slots/{self._slot}?action=restore", {"filename": self._slot_file},
                           deadline - time.monotonic())
            except BackendError as exc:
                # e.g. server restarted: answer slowly now; the supervisor prepares again.
                self.prefix_ready = False
                self.prefix_error = f"restore:{exc}"
            else:
                before, after = self._template
                document = self._post("/completion", {
                    "prompt": before + build_messages(request)[1]["content"] + after,
                    "n_predict": self._max_tokens, "temperature": 0, "cache_prompt": True,
                    "id_slot": self._slot, "json_schema": answer_schema(request),
                }, deadline - time.monotonic())
                self.last_timings = document.get("timings")
                if "content" not in document:
                    raise BackendError("unexpected_response_shape")
                return RawAnswer(str(document["content"]), document.get("model") or self.model_id)
        document = self._post("/v1/chat/completions", self.build_body(request),
                              deadline - time.monotonic())
        self.last_timings = document.get("timings")
        try:
            text = document["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise BackendError("unexpected_response_shape") from exc
        return RawAnswer(str(text), document.get("model") or self.model_id)
