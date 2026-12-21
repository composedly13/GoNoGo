"""MQTT input through the ``mosquitto_sub`` CLI (no Python MQTT package).

``mosquitto_sub -v -q 1 -F "%t %x"`` prints ``<topic> <payload as hex>`` per
message, which is binary-safe. A reader thread puts parsed messages on a
queue; the hub loop drains it, so the hub stays single-threaded. If the
process exits it is restarted with backoff and the state is reported.

A password is never placed on the command line: when ``password_file`` is
set, a private options file is written for ``mosquitto_sub`` and found via
``XDG_CONFIG_HOME``. Untested against a real broker on the Pi.
"""

from __future__ import annotations

import json
import math
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .config import MqttSettings


@dataclass(frozen=True)
class MqttMessage:
    topic: str
    payload: bytes


def parse_line(line: str) -> MqttMessage | None:
    """Parse ``<topic> <hex>``; return None for anything malformed."""

    line = line.strip()
    if not line or " " not in line:
        return None
    topic, hex_payload = line.rsplit(" ", 1)
    try:
        payload = bytes.fromhex(hex_payload)
    except ValueError:
        return None
    if not topic or "#" in topic or "+" in topic:
        return None
    return MqttMessage(topic, payload)


def topic_matches(pattern: str, topic: str) -> bool:
    p_parts, t_parts = pattern.split("/"), topic.split("/")
    for index, part in enumerate(p_parts):
        if part == "#":
            return True
        if index >= len(t_parts) or (part != "+" and part != t_parts[index]):
            return False
    return len(p_parts) == len(t_parts)


def parse_sensor_value(payload: bytes) -> float | None:
    """Proposed sensor payload: JSON ``{"value": <number>}`` or a bare number."""

    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return None
    value = document.get("value") if isinstance(document, dict) else document
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return float(value)


# Physical ranges (PR #11 S3): FSR406 on a 12-bit ADC, BH1750 counts as lux.
SENSOR_RANGE = {"pressure": (0.0, 4095.0), "lux": (0.0, 65535.0)}


@dataclass(frozen=True)
class SensorReading:
    """One sensor message: a usable ``value``, or the ``problem`` that kept it out."""

    value: float | None
    seq: int | None = None
    problem: str | None = None  # bad_format | sensor_null | out_of_range
    boot_id: str | None = None  # optional in sensor messages (issue #15); seq restarts with it


def parse_sensor_reading(payload: bytes, kind: str) -> SensorReading:
    """Like ``parse_sensor_value`` but says why a message is unusable.

    ``value: null`` is the device saying its read failed (requested on PR #11);
    it is kept apart from a malformed message so a sensor fault is visible.
    """

    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        return SensorReading(None, problem="bad_format")
    raw = document.get("value", ...) if isinstance(document, dict) else document
    seq = document.get("seq") if isinstance(document, dict) else None
    seq = seq if type(seq) is int and seq >= 0 else None
    boot = document.get("boot_id") if isinstance(document, dict) else None
    boot = boot[:32] if isinstance(boot, str) and boot else None
    if raw is None:
        return SensorReading(None, seq, "sensor_null", boot)
    if type(raw) not in (int, float) or not math.isfinite(raw):
        return SensorReading(None, seq, "bad_format", boot)
    low, high = SENSOR_RANGE.get(kind, (-math.inf, math.inf))
    if not low <= raw <= high:
        return SensorReading(None, seq, "out_of_range", boot)
    return SensorReading(float(raw), seq, boot_id=boot)


def parse_status(payload: bytes) -> dict | None:
    """Device status (contract 5.1.5): a JSON object with a boolean ``online``."""

    try:
        document = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(document, dict) or type(document.get("online")) is not bool:
        return None
    return {k: v for k, v in document.items() if isinstance(k, str) and len(k) <= 40}


def build_argv(settings: MqttSettings, topics: Iterable[str]) -> list[str]:
    argv = [settings.mosquitto_sub, "-h", settings.host, "-p", str(settings.port),
            "-q", "1", "-v", "-F", "%t %x", "--id-prefix", "gonogo-hub-"]
    for topic in topics:
        argv += ["-t", topic]
    return argv


def _options_env(settings: MqttSettings) -> tuple[dict[str, str] | None, str | None]:
    """Return (env, tempdir) carrying credentials via mosquitto_sub's options file."""

    if not settings.username and not settings.password_file:
        return None, None
    lines = []
    if settings.username:
        lines.append(f"-u {settings.username}")
    if settings.password_file:
        password = Path(settings.password_file).read_text(encoding="utf-8").strip()
        lines.append(f"-P {password}")
    tmp = tempfile.mkdtemp(prefix="gonogo-mqtt-")
    os.chmod(tmp, 0o700)
    options = Path(tmp) / "mosquitto_sub"
    options.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(options, 0o600)
    env = dict(os.environ, XDG_CONFIG_HOME=tmp)
    return env, tmp


PopenFactory = Callable[..., subprocess.Popen]


class MosquittoSubscriber:
    def __init__(
        self,
        settings: MqttSettings,
        topics: Sequence[str],
        *,
        popen: PopenFactory = subprocess.Popen,
        on_status: Callable[[str, str], None] | None = None,
        backoff_s: Sequence[float] = (0.5, 1.0, 2.0, 5.0),
    ) -> None:
        self._settings = settings
        self._topics = tuple(topics)
        self._popen = popen
        self._on_status = on_status or (lambda state, detail: None)
        self._backoff = tuple(backoff_s)
        self.messages: queue.Queue[MqttMessage] = queue.Queue(maxsize=10_000)
        self.dropped = 0
        self.malformed = 0
        self._stop = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="mqtt-sub", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        if self._thread is not None:
            self._thread.join(timeout=3)

    def drain(self, limit: int = 1000) -> list[MqttMessage]:
        out = []
        while len(out) < limit:
            try:
                out.append(self.messages.get_nowait())
            except queue.Empty:
                break
        return out

    def _run(self) -> None:
        attempt = 0
        while not self._stop.is_set():
            env, tmp = None, None
            try:
                env, tmp = _options_env(self._settings)
                self._proc = self._popen(
                    build_argv(self._settings, self._topics), stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, text=True, env=env, bufsize=1,
                    encoding="utf-8", errors="replace",
                )
                self._on_status("connected", "mosquitto_sub started")
                attempt = 0
                assert self._proc.stdout is not None
                for line in self._proc.stdout:
                    message = parse_line(line)
                    if message is None:
                        self.malformed += 1
                        continue
                    try:
                        self.messages.put_nowait(message)
                    except queue.Full:
                        self.dropped += 1
                code = self._proc.wait()
                detail = f"exit {code}"
            except OSError as exc:
                detail = f"start failed: {exc.__class__.__name__}"
            except Exception as exc:  # noqa: BLE001 - report and restart instead of dying silently
                detail = f"reader error: {exc.__class__.__name__}"
                if self._proc is not None and self._proc.poll() is None:
                    self._proc.terminate()
            finally:
                if tmp:
                    shutil.rmtree(tmp, ignore_errors=True)
            if self._stop.is_set():
                break
            self._on_status("disconnected", detail)
            delay = self._backoff[min(attempt, len(self._backoff) - 1)]
            attempt += 1
            self._stop.wait(delay)
        self._on_status("stopped", "")


class MqttRouter:
    """Route drained messages: Trace -> hub, pressure -> B, lux -> A."""

    def __init__(self, settings: MqttSettings, *, on_trace: Callable[[bytes], None],
                 on_pressure: Callable[[float], None], on_lux: Callable[[float], None],
                 on_status: Callable[[str, dict], None] | None = None) -> None:
        self._settings = settings
        self.settings = settings
        self._on_trace = on_trace
        self._on_pressure = on_pressure
        self._on_lux = on_lux
        self._on_status = on_status
        self.ignored = 0

    def route(self, message: MqttMessage) -> str:
        s = self._settings
        if topic_matches(s.trace_topic, message.topic):
            self._on_trace(message.payload)
            return "trace"
        if topic_matches(s.pressure_topic, message.topic):
            reading = parse_sensor_reading(message.payload, "pressure")
            if reading.value is not None:  # out of range or null never drives automation B
                self._on_pressure(reading.value)
                return "pressure"
        elif topic_matches(s.lux_topic, message.topic):
            reading = parse_sensor_reading(message.payload, "lux")
            if reading.value is not None:
                self._on_lux(reading.value)
                return "lux"
        elif self._on_status is not None and topic_matches(s.status_topic, message.topic):
            status = parse_status(message.payload)
            parts = message.topic.split("/")
            if status is not None and len(parts) >= 3:
                self._on_status(parts[2], status)
                return "status"
        self.ignored += 1
        return "ignored"


def monotonic() -> float:
    return time.monotonic()
