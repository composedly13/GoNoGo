"""Read-only preflight for the Pi: is everything in place before starting the hub?

    python scripts/rpi5/preflight.py --config /etc/gonogo/hub.toml

Changes nothing: no install, no Matter Command, no MQTT publish, no model run.
Exit code 0 when every required check passes; warnings do not fail.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import sys
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for path in (ROOT / "src", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from rpi5.app.config import ConfigError, HubSettings, load_settings  # noqa: E402


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # "ok" | "fail" | "warn"
    detail: str


def _which(binary: str) -> str | None:
    return binary if os.path.isabs(binary) and os.access(binary, os.X_OK) else shutil.which(binary)


def run_checks(settings: HubSettings, *, which: Callable[[str], str | None] = _which,
               exists: Callable[[str], bool] = os.path.exists,
               port_free: Callable[[str, int], bool] | None = None,
               http_ok: Callable[[str], bool] | None = None,
               sha256: Callable[[str], str] | None = None,
               free_bytes: Callable[[str], int | None] | None = None,
               clock_synced: Callable[[], bool | None] | None = None) -> list[Check]:
    checks: list[Check] = []

    def add(name: str, ok: bool, detail: str, *, warn: bool = False) -> None:
        checks.append(Check(name, "ok" if ok else ("warn" if warn else "fail"), detail))

    add("python>=3.11", sys.version_info >= (3, 11), sys.version.split()[0])
    rt = settings.runtime
    add("mode", rt.mode == "live", f"runtime.mode={rt.mode}", warn=True)
    add("source attribution", rt.source_attribution == "p0_verified",
        f"{rt.source_attribution} (A is never auto-paused until P0 passes)", warn=True)
    state = Path(rt.state_dir)
    add("state dir writable", state.is_dir() and os.access(state, os.W_OK), str(state))
    free_b = (free_bytes or _free_bytes)(str(state))
    if free_b is not None:  # a full disk makes every Trace commit fail
        add("state dir free space", free_b >= MIN_FREE_BYTES,
            f"{free_b / 2**30:.1f} GiB free (want >= {MIN_FREE_BYTES / 2**30:.0f} GiB)", warn=True)
    synced = (clock_synced or _clock_synced)()
    if synced is not None:  # journal/export use wall-clock UTC; a jump mid-run skews labels
        add("clock synchronized", synced,
            "NTP synchronized" if synced else "not yet: start the hub after time sync", warn=True)
    add("mosquitto_sub", which(settings.mqtt.mosquitto_sub) is not None, settings.mqtt.mosquitto_sub)
    if settings.mqtt.password_file:
        pw = Path(settings.mqtt.password_file)
        readable = pw.is_file() and os.access(pw, os.R_OK)
        add("mqtt password file", readable, str(pw))
        if readable and os.name == "posix":
            add("mqtt password file mode", pw.stat().st_mode & 0o007 == 0,
                "must not be world-readable")
    add("chip-tool", which(settings.matter.chip_tool) is not None, settings.matter.chip_tool)
    for c in settings.controllers:
        store = state / c.storage_dir if c.storage_dir else None
        add(f"controller {c.name} storage", store is not None and store.is_dir(),
            f"{store} (commissioned with --commissioner-name {c.name})")
        add(f"controller {c.name} fabric_context", bool(c.fabric_context),
            "empty: no Source binding candidate", warn=True)
    if rt.ai_enabled:
        add("nRF device", exists(settings.nrf.device), settings.nrf.device)
    if rt.llm_enabled:
        url = settings.llm.endpoint.rstrip("/") + "/health"
        ok = (http_ok or _http_ok)(url)
        add("llama-server", ok, url)
        model = settings.llm.model_file
        if model:
            present = exists(model)
            add("llm model file", present, model)
            if present and settings.llm.model_sha256:
                digest = (sha256 or _sha256)(model)
                add("llm model sha256", digest == settings.llm.model_sha256,
                    "matches pinned hash" if digest == settings.llm.model_sha256 else f"got {digest[:16]}…")
    token = os.environ.get("GONOGO_OPERATOR_TOKEN", "")
    loopback = settings.dashboard.bind in ("127.0.0.1", "localhost", "::1")
    add("operator token", bool(token) or loopback,
        "set GONOGO_OPERATOR_TOKEN in /etc/gonogo/runtime.env" if not token else "set")
    free = (port_free or _port_free)(settings.dashboard.bind, settings.dashboard.port)
    add("dashboard port free", free, f"{settings.dashboard.bind}:{settings.dashboard.port}")
    return checks


MIN_FREE_BYTES = 1 << 30


def _free_bytes(path: str) -> int | None:
    try:
        import shutil

        return shutil.disk_usage(path).free
    except OSError:
        return None


def _clock_synced() -> bool | None:
    import subprocess

    try:
        out = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                             capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return None  # not systemd (laptop): skip the check
    value = out.stdout.strip()
    return None if value not in ("yes", "no") else value == "yes"


def _sha256(path: str) -> str:
    import hashlib

    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _http_ok(url: str) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", default=os.environ.get("GONOGO_CONFIG", "/etc/gonogo/hub.toml"))
    args = parser.parse_args(argv)
    try:
        settings = load_settings(args.config)
    except (OSError, ConfigError) as exc:
        print(f"FAIL config: {exc}")
        return 1
    checks = run_checks(settings)
    for check in checks:
        print(f"{check.status.upper():4}  {check.name:<28} {check.detail}")
    failed = [c for c in checks if c.status == "fail"]
    print(f"\n{len(failed)} failed, {sum(c.status == 'warn' for c in checks)} warnings")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
