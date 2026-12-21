"""Static checks for Pi deployment files and the read-only preflight."""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "rpi5"))

import preflight  # noqa: E402
from rpi5.app.config import parse_settings  # noqa: E402

DEPLOY = ROOT / "deploy" / "rpi5"
SECRETISH = re.compile(r"(password|token|secret)\s*=\s*\S{6,}", re.IGNORECASE)


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class DeployFileTests(unittest.TestCase):
    def test_hub_service_runs_unprivileged_with_the_real_entry_point(self) -> None:
        unit = read(DEPLOY / "systemd" / "gonogo-hub.service")
        self.assertIn("User=gonogo", unit)
        self.assertNotIn("User=root", unit)
        self.assertIn("-m rpi5.app.serve --config ${GONOGO_CONFIG}", unit)
        self.assertTrue((ROOT / "rpi5" / "app" / "serve.py").is_file())
        self.assertIn("ReadWritePaths=/var/lib/gonogo", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("EnvironmentFile=/etc/gonogo/runtime.env", unit)

    def test_llm_service_is_loopback_and_points_at_the_selected_model(self) -> None:
        unit = read(DEPLOY / "systemd" / "gonogo-llm.service")
        self.assertIn("--host 127.0.0.1", unit)
        self.assertIn("/var/lib/gonogo/models/LFM2.5-1.2B-Instruct-Q4_K_M.gguf", unit)
        self.assertNotIn("0.0.0.0", unit)
        # Resident model and the saved fixed-prompt state in RAM (inference-time optimization).
        self.assertIn("--load-mode mmap+mlock", unit)
        self.assertIn("LimitMEMLOCK=infinity", unit)
        self.assertIn("--slot-save-path /run/gonogo-llm", unit)
        self.assertIn("RuntimeDirectory=gonogo-llm", unit)

    @unittest.skipIf(os.name == "nt" or shutil.which("sh") is None, "POSIX sh needed")
    def test_home_layout_render_keeps_hardening_and_rewrites_every_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "GONOGO_HOME": tmp, "GONOGO_OWNER": "csi"}
            done = subprocess.run(["sh", str(ROOT / "scripts" / "rpi5" / "install_home.sh"),
                                   "--render"], env=env, capture_output=True, text=True,
                                  timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            hub = Path(tmp, "deploy", "gonogo-hub.service").read_text(encoding="utf-8")
            llm = Path(tmp, "deploy", "gonogo-llm.service").read_text(encoding="utf-8")
            config = Path(tmp, "config", "hub.toml").read_text(encoding="utf-8")
            runtime = Path(tmp, "config", "runtime.env").read_text(encoding="utf-8")
            for text in (hub, llm, config, runtime):
                for old in ("/opt/gonogo", "/var/lib/gonogo", "/etc/gonogo"):
                    self.assertNotIn(old, text)
            self.assertIn("User=csi", hub)
            self.assertIn(f"ReadWritePaths={tmp}/state", hub)
            self.assertIn("ProtectHome=read-only", hub)
            self.assertIn(f"ExecStart={tmp}/llama.cpp/build/bin/llama-server", llm)
            self.assertIn("--load-mode mmap+mlock", llm)
            self.assertIn("LimitMEMLOCK=infinity", llm)
            self.assertIn(f'state_dir = "{tmp}/state"', config)
            self.assertRegex(runtime, r"GONOGO_OPERATOR_TOKEN=\S{20,}")
            self.assertEqual(oct(Path(tmp, "config", "runtime.env").stat().st_mode & 0o777), "0o600")

    def test_broker_requires_auth_and_hub_is_read_only(self) -> None:
        conf = read(DEPLOY / "mqtt" / "gonogo.conf")
        self.assertIn("allow_anonymous false", conf)
        self.assertNotIn("allow_anonymous true", conf)
        self.assertIn("password_file", conf)
        self.assertIn("acl_file", conf)
        acl = read(DEPLOY / "mqtt" / "gonogo.acl.example")
        self.assertIn("topic read gonogo/v1/#", acl)
        self.assertNotIn("topic write gonogo/v1/#", acl)
        self.assertIn("pattern write gonogo/v1/%u/trace", acl)

    def test_udev_example_keeps_device_identity_out_of_git(self) -> None:
        rule = read(DEPLOY / "udev" / "99-gonogo-nrf.rules.example")
        self.assertIn("__JLINK_SERIAL__", rule)
        self.assertIn('ATTRS{idVendor}=="1366"', rule)
        self.assertIn('SYMLINK+="gonogo-nrf"', rule)

    def test_no_secret_values_are_committed(self) -> None:
        paths = [*DEPLOY.rglob("*"), ROOT / "configs" / "rpi5" / "runtime.env.example",
                 ROOT / "configs" / "rpi5" / "hub.example.toml"]
        for path in paths:
            if path.is_file():
                with self.subTest(path=path.name):
                    self.assertIsNone(SECRETISH.search(read(path)))
        self.assertIn("GONOGO_OPERATOR_TOKEN=\n", read(ROOT / "configs" / "rpi5" / "runtime.env.example"))

    def test_install_script_is_dry_run_by_default_and_installs_nothing(self) -> None:
        script = read(ROOT / "scripts" / "rpi5" / "install.sh")
        self.assertIn("APPLY=0", script)
        commands = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
        for forbidden in ("apt ", "apt-get", "pip ", "curl ", "wget ", "systemctl start"):
            self.assertNotIn(forbidden, commands)
        sh = shutil.which("sh")
        if sh:
            result = subprocess.run([sh, "-n", str(ROOT / "scripts" / "rpi5" / "install.sh")],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)


class PreflightTests(unittest.TestCase):
    def settings(self, **runtime):
        doc = tomllib.loads(read(ROOT / "configs" / "rpi5" / "hub.example.toml"))
        doc["runtime"].update(runtime)
        return parse_settings(doc)

    def test_reports_missing_pieces_without_changing_anything(self) -> None:
        checks = preflight.run_checks(
            self.settings(state_dir=str(ROOT / "tmp" / "does-not-exist")),
            which=lambda b: None, exists=lambda p: False,
            port_free=lambda h, p: True, http_ok=lambda u: False,
        )
        status = {c.name: c.status for c in checks}
        self.assertEqual(status["state dir writable"], "fail")
        self.assertEqual(status["chip-tool"], "fail")
        self.assertEqual(status["mosquitto_sub"], "fail")
        self.assertEqual(status["source attribution"], "warn")
        self.assertNotIn("nRF device", status)  # ai disabled in the example

    def test_enabled_ai_and_llm_are_checked(self) -> None:
        checks = preflight.run_checks(
            self.settings(state_dir=str(ROOT), ai_enabled=True, llm_enabled=True),
            which=lambda b: "/usr/bin/" + b, exists=lambda p: True,
            port_free=lambda h, p: True, http_ok=lambda u: True,
            sha256=lambda p: "b1b3de114215d9507409a662a501a631095a479a419584e8a2ded6304b19b4f5",
        )
        status = {c.name: c.status for c in checks}
        self.assertEqual((status["nRF device"], status["llama-server"]), ("ok", "ok"))
        self.assertEqual(status["llm model sha256"], "ok")
        tampered = preflight.run_checks(
            self.settings(state_dir=str(ROOT), llm_enabled=True),
            which=lambda b: "/usr/bin/" + b, exists=lambda p: True,
            port_free=lambda h, p: True, http_ok=lambda u: True, sha256=lambda p: "0" * 64,
        )
        self.assertEqual({c.name: c.status for c in tampered}["llm model sha256"], "fail")

    def test_low_disk_and_unsynced_clock_are_warnings(self) -> None:
        checks = preflight.run_checks(
            self.settings(state_dir=str(ROOT)), which=lambda b: "/usr/bin/" + b,
            exists=lambda p: True, port_free=lambda h, p: True,
            free_bytes=lambda p: 200 << 20, clock_synced=lambda: False)
        status = {c.name: c.status for c in checks}
        self.assertEqual((status["state dir free space"], status["clock synchronized"]),
                         ("warn", "warn"))
        quiet = preflight.run_checks(
            self.settings(state_dir=str(ROOT)), which=lambda b: "/usr/bin/" + b,
            exists=lambda p: True, port_free=lambda h, p: True,
            free_bytes=lambda p: None, clock_synced=lambda: None)
        self.assertNotIn("clock synchronized", {c.name for c in quiet})  # not systemd: skipped

    def test_bad_config_fails_cleanly(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(preflight.main(["--config", str(ROOT / "tmp" / "missing.toml")]), 1)
        self.assertIn("FAIL config", out.getvalue())


if __name__ == "__main__":
    unittest.main()
