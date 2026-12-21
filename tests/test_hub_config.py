"""hub.toml loader tests: the committed example loads; unsafe settings are refused."""

from __future__ import annotations

import sys
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from gate import RunMode, SourceAttribution  # noqa: E402
from rpi5.app.config import ConfigError, load_settings, parse_settings  # noqa: E402

EXAMPLE = ROOT / "configs" / "rpi5" / "hub.example.toml"


def example() -> dict:
    return tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))


class HubConfigTests(unittest.TestCase):
    def test_committed_example_loads(self) -> None:
        settings = load_settings(EXAMPLE)
        self.assertEqual(settings.run_mode, RunMode.LIVE)
        self.assertEqual(settings.source_attribution, SourceAttribution.UNVERIFIED)
        self.assertEqual(settings.controller("A").controller_node_id, 0xA001)
        self.assertEqual(settings.controller("B").peer_node_hex, "000000000000B001")
        self.assertEqual(settings.rule_policy().short_reversal_s, 5.0)
        self.assertFalse(settings.runtime.ai_enabled)

    def test_esp_roles_take_device_ids_once_each(self) -> None:
        doc = example()
        doc["esp"] = {"light": "esp32s3-a1b2c3", "pressure": "esp32s3-b2b2b2", "lux": ""}
        self.assertEqual(parse_settings(doc).esp.pressure, "esp32s3-b2b2b2")
        for bad in ({"light": "ESP32S3-A1B2C3"}, {"light": "esp32s3-a1b2c3", "lux": "esp32s3-a1b2c3"}):
            doc["esp"] = bad
            with self.assertRaises(ConfigError):
                parse_settings(doc)
        doc["esp"] = {"lux_via": "zigbee"}
        with self.assertRaises(ConfigError):
            parse_settings(doc)
        self.assertEqual(load_settings(EXAMPLE).esp.lux_via, "matter")  # PR #11 S1

    def test_inline_secret_is_refused(self) -> None:
        doc = example()
        doc["mqtt"]["password"] = "hunter2"
        with self.assertRaisesRegex(ConfigError, "secrets must not be inline"):
            parse_settings(doc)

    def test_unknown_section_or_key_is_refused(self) -> None:
        doc = example()
        doc["mqt"] = {}
        with self.assertRaises(ConfigError):
            parse_settings(doc)
        doc = example()
        doc["rule"]["short_reversal"] = 3
        with self.assertRaisesRegex(ConfigError, "unknown key"):
            parse_settings(doc)

    def test_live_mock_source_and_unevidenced_p0_are_refused(self) -> None:
        doc = example()
        doc["runtime"]["source_attribution"] = "mock"
        with self.assertRaisesRegex(ConfigError, "live mode"):
            parse_settings(doc)
        doc = example()
        doc["runtime"]["source_attribution"] = "p0_verified"
        with self.assertRaisesRegex(ConfigError, "p0_evidence"):
            parse_settings(doc)
        doc["runtime"]["p0_evidence"] = "ledger:P0-2026-10-11-run3"
        self.assertEqual(parse_settings(doc).source_attribution, SourceAttribution.P0_VERIFIED)

    def test_controllers_must_be_one_a_and_one_b(self) -> None:
        doc = example()
        doc["controllers"]["beta"]["alias"] = "A"
        with self.assertRaises(ConfigError):
            parse_settings(doc)

    def test_bad_values_are_refused(self) -> None:
        cases = [
            ("rule", "hold_reversal_s", 1.0),
            ("safety", "pause_s", "60"),
            ("nrf", "baud", 115200.0),
        ]
        for section, key, value in cases:
            with self.subTest(key=key):
                doc = example()
                doc[section][key] = value
                with self.assertRaises((ConfigError, ValueError)):
                    parse_settings(doc)
        doc = example()
        doc["controllers"]["alpha"]["storage_dir"] = "../escape"
        with self.assertRaisesRegex(ConfigError, "inside state_dir"):
            parse_settings(doc)
        doc = example()
        doc["controllers"]["alpha"]["fabric_context"] = "xyz"
        with self.assertRaisesRegex(ConfigError, "16 hex"):
            parse_settings(doc)


if __name__ == "__main__":
    unittest.main()
