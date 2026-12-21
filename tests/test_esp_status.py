"""ESP status view for the dashboard (contract 5.4 / 8) and the hub's seq-gap count.

Status documents here are hand-written examples of the proposed format, not
messages from a real ESP32-S3.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from rpi5.app import simulate  # noqa: E402
from rpi5.app.esp_status import MAX_DEVICES, STALE_S, EspStatusBoard, clean_status  # noqa: E402
from rpi5.mocks.demo_room import MockLight  # noqa: E402
from train.export import journal_breaks  # noqa: E402

STATUS = {"online": True, "device_id": "esp32s3-a1b2c3", "boot_id": "5e1f0a3c",
          "uptime_s": 812, "rssi": -58, "free_heap": 151232, "fabrics": 2,
          "last_seq": 41, "trace_dropped": 0, "pase_commands": 0, "fw_version": "0.3.1"}


LIGHT, PRESSURE, LUX = "esp32s3-a1b2c3", "esp32s3-b2b2b2", "esp32s3-c3c3c3"
EXPECTED = {"light": LIGHT, "pressure": PRESSURE, "lux": LUX}


def rows(board: EspStatusBoard, now: float) -> dict:
    return {row["role"] or row["device_id"]: row for row in board.view(now)}


class EspStatusBoardTests(unittest.TestCase):
    def test_contract_fields_reach_the_light_row(self) -> None:
        board = EspStatusBoard(EXPECTED)
        self.assertEqual(board.update(LIGHT, STATUS, 10.0), [("online", "")])
        light = rows(board, 12.0)["light"]
        self.assertEqual((light["rssi"], light["last_seq"], light["trace_dropped"], light["fabrics"]),
                         (-58, 41, 0, 2))
        self.assertEqual((light["status_age_s"], light["health"], light["configured"]),
                         (2.0, "ok", True))

    def test_three_roles_have_rows_before_anything_is_heard(self) -> None:
        view = EspStatusBoard(EXPECTED).view(0.0)
        self.assertEqual([(r["role"], r["device_id"], r["health"]) for r in view],
                         [("light", LIGHT, "never_seen"), ("pressure", PRESSURE, "never_seen"),
                          ("lux", LUX, "never_seen")])
        unknown = EspStatusBoard().view(0.0)
        self.assertEqual([(r["role"], r["device_id"]) for r in unknown],
                         [("light", None), ("pressure", None), ("lux", None)])

    def test_roles_are_learned_from_topics_when_not_configured(self) -> None:
        board = EspStatusBoard(sensor_stale_s=10.0)
        board.observe(PRESSURE, "pressure", 1.0, 2410.0)
        board.observe(LUX, "lux", 1.0, 12.0)
        board.observe(LIGHT, "trace", 1.0)
        view = rows(board, 3.0)
        self.assertEqual((view["pressure"]["device_id"], view["pressure"]["value"],
                          view["pressure"]["configured"]), (PRESSURE, 2410.0, False))
        self.assertEqual(view["lux"]["health"], "ok")  # fresh values, no status needed
        self.assertEqual(view["light"]["health"], "no_status")  # Trace is not a heartbeat

    def test_sensor_values_going_quiet_is_shown(self) -> None:
        board = EspStatusBoard(EXPECTED, sensor_stale_s=10.0)
        board.update(PRESSURE, {"online": True}, 0.0)
        board.observe(PRESSURE, "pressure", 0.0, 2410.0)
        self.assertEqual(rows(board, 5.0)["pressure"]["health"], "ok")
        self.assertEqual(rows(board, 11.0)["pressure"]["health"], "value_stale")

    def test_wrong_topic_and_unknown_boards_are_listed(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.observe(LUX, "pressure", 0.0, 1.0)            # lux board publishing pressure
        board.observe("esp32s3-dddddd", "lux", 0.0, 3.0)    # a fourth board
        view = rows(board, 1.0)
        self.assertEqual(view["lux"]["unexpected_topics"], ["pressure"])
        self.assertEqual(view["esp32s3-dddddd"]["health"], "unassigned")

    def test_wrong_types_and_unknown_fields_are_dropped(self) -> None:
        cleaned = clean_status({"online": True, "rssi": "-58", "last_seq": True,
                                "trace_dropped": 1.5, "uptime_s": float("nan"),
                                "boot_id": "x" * 99, "evil": "<script>"})
        self.assertEqual(cleaned, {"online": True, "boot_id": "x" * 32})

    def test_last_will_keeps_the_last_known_counters(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, STATUS, 0.0)
        self.assertEqual(board.update(LIGHT, {"online": False}, 5.0), [("offline", "")])
        light = rows(board, 5.0)["light"]
        self.assertEqual((light["online"], light["last_seq"], light["rssi"], light["health"]),
                         (False, 41, -58, "offline"))

    def test_rising_trace_dropped_is_noted_once_and_a_reboot_resets(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, STATUS, 0.0)
        self.assertEqual(board.update(LIGHT, {**STATUS, "trace_dropped": 3}, 10.0),
                         [("trace_dropped", "3")])
        self.assertEqual(board.update(LIGHT, {**STATUS, "trace_dropped": 3}, 20.0), [])
        rebooted = {**STATUS, "boot_id": "77aa0011", "last_seq": 1, "trace_dropped": 0}
        self.assertEqual(board.update(LIGHT, rebooted, 30.0), [("rebooted", "5e1f0a3c->77aa0011")])
        self.assertEqual(rows(board, 30.0)["light"]["last_seq"], 1)

    def test_silent_but_online_board_turns_stale(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, STATUS, 0.0)
        self.assertEqual(rows(board, STALE_S + 1)["light"]["health"], "status_stale")

    def test_matter_only_board_is_not_shown_as_silent(self) -> None:
        board = EspStatusBoard(EXPECTED, matter_roles=("lux",))
        self.assertEqual(rows(board, 0.0)["lux"]["health"], "matter_only")
        board.observe(LUX, "lux", 0.0, 500.0)  # if it ever does publish lux, judge the values
        self.assertEqual(rows(board, 1.0)["lux"]["health"], "ok")

    def test_unresolved_source_counter_reaches_the_light_row(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, {**STATUS, "source_unresolved": 2}, 0.0)
        self.assertEqual(rows(board, 0.0)["light"]["source_unresolved"], 2)

    def test_tracked_boards_are_bounded(self) -> None:
        board = EspStatusBoard()
        for i in range(40):
            board.observe(f"esp32s3-{i:06x}", "lux", 0.0, 1.0)
        self.assertEqual(len(board.view(0.0)), 3 + MAX_DEVICES - 1)

    def test_trace_dropped_note_does_not_close_an_export_outage(self) -> None:
        def note(utc, state):
            return {"kind": "input_status", "utc": utc,
                    "data": {"source": "esp:d", "state": state, "detail": ""}}

        breaks = journal_breaks([note("2026-10-10T00:00:00Z", "offline"),
                                 note("2026-10-10T00:00:05Z", "trace_dropped"),
                                 note("2026-10-10T00:00:30Z", "online")])
        self.assertEqual(len(breaks), 1)
        self.assertEqual(breaks[0].end_s - breaks[0].start_s, 30.0)


class EndDeviceHealthTests(unittest.TestCase):
    """Faults of what is wired to a board, seen only through what the board sends."""

    def test_unusable_sensor_messages_raise_a_fault_once_and_clear(self) -> None:
        board = EspStatusBoard(EXPECTED)
        self.assertEqual(board.observe(LUX, "lux", 0.0, 500.0, seq=1), [])
        self.assertEqual(board.observe(LUX, "lux", 0.2, None, seq=2, problem="sensor_null"),
                         [("sensor_fault", "lux: sensor_null")])
        self.assertEqual(board.observe(LUX, "lux", 0.4, None, seq=3, problem="sensor_null"), [])
        row = rows(board, 0.5)["lux"]
        self.assertEqual((row["health"], row["problems"], row["value"]),
                         ("sensor_fault", {"sensor_null": 2}, 500.0))
        self.assertEqual(board.observe(LUX, "lux", 0.6, 510.0, seq=4), [("sensor_ok", "lux")])
        self.assertEqual(rows(board, 0.7)["lux"]["health"], "ok")

    def test_board_reported_sensor_failure_is_a_fault(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.observe(PRESSURE, "pressure", 0.0, 10.0)
        self.assertIn(("sensor_fault", "device reports sensor_ok=false"),
                      board.update(PRESSURE, {"online": True, "sensor_ok": False}, 0.0))
        self.assertEqual(rows(board, 0.1)["pressure"]["health"], "sensor_fault")

    def test_sensor_seq_gaps_are_counted_and_a_reboot_restarts_them(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(PRESSURE, {"online": True, "boot_id": "aaaa0001"}, 0.0)
        for i, seq in enumerate((1, 2, 5, 6)):
            board.observe(PRESSURE, "pressure", i * 0.2, 0.0, seq=seq)
        row = rows(board, 1.0)["pressure"]
        self.assertEqual((row["seq_missing"], row["seq_loss_pct"]), (2, 33.3))
        notes = board.update(PRESSURE, {"online": True, "boot_id": "bbbb0002"}, 2.0)
        self.assertIn(("rebooted", "aaaa0001->bbbb0002"), notes)
        board.observe(PRESSURE, "pressure", 2.2, 0.0, seq=1)
        row = rows(board, 2.5)["pressure"]
        self.assertEqual((row["seq_missing"], row["reboots_10min"]), (2, 1))

    def test_sensor_boot_id_restarts_seq_without_a_gap(self) -> None:
        board = EspStatusBoard(EXPECTED)
        for i, seq in enumerate((7, 8, 9)):
            board.observe(LUX, "lux", i * 0.2, 20.0, seq=seq, boot_id="aaaa0001")
        board.observe(LUX, "lux", 1.0, 20.0, seq=1, boot_id="bbbb0002")   # before its status
        board.observe(LUX, "lux", 1.2, 20.0, seq=2, boot_id="bbbb0002")
        self.assertNotIn("seq_missing", rows(board, 1.3)["lux"])

    def test_pressure_pinned_at_full_scale_is_noted(self) -> None:
        board = EspStatusBoard(EXPECTED)
        notes = []
        for i in range(0, 32):
            notes += board.observe(PRESSURE, "pressure", float(i), 4095.0)
        self.assertEqual([n[0] for n in notes], ["sensor_saturated"])
        self.assertGreaterEqual(rows(board, 31.0)["pressure"]["saturated_s"], 30)

    def lux_series(self, board, start, values, step=0.2):
        for i, value in enumerate(values):
            board.observe(LUX, "lux", start + i * step, value)

    def test_light_change_followed_by_lux_passes_the_cross_check(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.on_trace("LOCAL", False, 0.0)
        self.lux_series(board, 0.0, [500.0] * 10)            # 0.0 .. 1.8
        board.on_trace("LOCAL", True, 2.0)                  # switch -> light ON
        self.lux_series(board, 2.0, [900.0, 1500.0, 1600.0])
        self.assertEqual(board.poll(3.0), [])                # window still open
        result = board.poll(4.1)
        self.assertEqual(result[0][:2], (LIGHT, "light_check"))
        view = rows(board, 4.2)["light"]["light_check"]
        self.assertEqual((view["to"], view["ok"], view["delta"]), ("ON", True, 1100.0))
        self.assertEqual(board.evidence(4.2)["button"], 2.2)
        self.assertEqual(board.evidence(4.2)["light_lux"], 0.1)

    def test_light_change_without_lux_change_fails_the_cross_check(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.on_trace("CASE", True, 0.0)
        self.lux_series(board, 0.0, [1000.0] * 10)
        board.on_trace("CASE", False, 2.0)                  # light OFF, lux does not drop
        self.lux_series(board, 2.0, [1001.0, 999.0, 1000.0])
        self.assertEqual(board.poll(4.1)[0][1], "light_check_failed")
        self.assertFalse(rows(board, 4.2)["light"]["light_check"]["ok"])
        self.assertIsNone(board.evidence(4.2)["button"])    # CASE is not the switch

    def test_delayed_trace_replay_does_not_fake_a_current_light_lux_failure(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.on_trace("CASE", True, 0.0)
        self.lux_series(board, 88.0, [1000.0] * 10)
        board.on_trace("CASE", False, 90.0, replay=True)
        board.on_trace("CASE", True, 90.1, replay=True)
        self.lux_series(board, 90.2, [1000.0] * 10)
        self.assertEqual(board.poll(93.0), [])
        self.assertNotIn("light_check", rows(board, 93.0)["light"])
        self.assertIsNone(board.evidence(93.0)["light_lux"])

    def test_pressure_press_is_remembered_as_evidence(self) -> None:
        board = EspStatusBoard(EXPECTED)
        for i, value in enumerate([0.0, 50.0, 1800.0]):
            board.observe(PRESSURE, "pressure", float(i), value)
        self.assertEqual(board.evidence(3.0)["pressure"], 1.0)

    def test_retained_status_at_start_is_not_the_baseline(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, {"online": True, "boot_id": "3b870d17", "button_presses": 10}, 0.0)  # retained
        board.update(LIGHT, {"online": True, "button_presses": 11}, 5.0)   # press happened before start
        board.update(LIGHT, {"online": True, "button_presses": 11}, 15.0)
        board.update(LIGHT, {"online": True, "button_presses": 11}, 25.0)
        self.assertNotIn("button_without_trace", rows(board, 25.0)["light"])

    def test_switch_press_without_a_trace_is_counted(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, {"online": True, "boot_id": "b1553f9e", "button_presses": 4}, -10.0)  # retained
        board.update(LIGHT, {"online": True, "button_presses": 4}, 0.0)
        board.on_trace("LOCAL", True, 1.0)
        board.on_trace("LOCAL", False, 2.0)
        self.assertEqual(board.update(LIGHT, {"online": True, "button_presses": 6}, 10.0), [])
        board.on_trace("LOCAL", True, 11.0)                 # Trace ahead of the 10 s status: fine
        self.assertEqual(board.update(LIGHT, {"online": True, "button_presses": 9}, 20.0), [])
        self.assertNotIn("button_without_trace", rows(board, 20.0)["light"])  # may be in flight
        self.assertEqual(board.update(LIGHT, {"online": True, "button_presses": 9}, 30.0),
                         [("button_without_trace", "2")])                  # still missing: count
        self.assertEqual(rows(board, 30.0)["light"]["button_without_trace"], 2)
        notes = board.update(LIGHT, {"online": True, "boot_id": "c0ffee00", "button_presses": 0}, 40.0)
        self.assertNotIn("button_without_trace", rows(board, 40.0)["light"])  # new boot, new baseline
        self.assertIn(("rebooted", "b1553f9e->c0ffee00"), notes)

    def test_status_overtaking_a_trace_is_not_a_missing_press(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, {"online": True, "boot_id": "b1553f9e", "button_presses": 0}, -10.0)
        board.update(LIGHT, {"online": True, "button_presses": 0}, 0.0)
        board.update(LIGHT, {"online": True, "button_presses": 1}, 10.0)   # Trace not here yet
        board.on_trace("LOCAL", True, 10.05)                               # ...arrives just after
        self.assertEqual(board.update(LIGHT, {"online": True, "button_presses": 1}, 20.0), [])
        self.assertNotIn("button_without_trace", rows(board, 20.0)["light"])

    def test_light_reboot_forgets_the_light_state(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.update(LIGHT, {"online": True, "boot_id": "b1553f9e"}, 0.0)
        board.on_trace("LOCAL", False, 1.0)
        board.on_trace("LOCAL", True, 2.0)                                 # light ON
        board.update(LIGHT, {"online": True, "boot_id": "c0ffee00", "output_on": False}, 10.0)
        self.assertNotIn("output_mismatch", rows(board, 10.0)["light"])   # restarts OFF (E10)

    def test_fabric_ids_are_checked_against_the_configured_controllers(self) -> None:
        board = EspStatusBoard(EXPECTED, fabric_contexts=("3a9f0c21b7d45e10", "7C14D2E09A6B3F58"))
        board.update(LIGHT, {"online": True, "fabric_ids": ["3A9F0C21B7D45E10", "nothex"]}, 0.0)
        self.assertNotIn("fabric_ids", rows(board, 0.0)["light"])           # malformed list dropped
        board.update(LIGHT, {"online": True, "fabric_ids": ["3a9f0c21b7d45e10"]}, 1.0)
        row = rows(board, 1.0)["light"]
        self.assertEqual((row["fabric_ids"], row["fabric_missing"]),
                         (["3A9F0C21B7D45E10"], ["7C14D2E09A6B3F58"]))
        board.update(LIGHT, {"online": True, "fabric_ids": ["3A9F0C21B7D45E10", "7C14D2E09A6B3F58"]}, 2.0)
        self.assertNotIn("fabric_missing", rows(board, 2.0)["light"])

    def test_gpio_output_disagreeing_with_onoff_is_flagged(self) -> None:
        board = EspStatusBoard(EXPECTED)
        board.on_trace("LOCAL", False, 0.0)
        board.on_trace("LOCAL", True, 1.0)
        board.update(LIGHT, {"online": True, "output_on": False}, 5.0)
        self.assertTrue(rows(board, 5.0)["light"]["output_mismatch"])
        board.update(LIGHT, {"online": True, "output_on": True}, 15.0)
        self.assertNotIn("output_mismatch", rows(board, 15.0)["light"])


class HubSequenceTests(unittest.TestCase):
    def test_snapshot_counts_seq_gaps_and_shows_the_mock_esp(self) -> None:
        scratch = ROOT / "tmp"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=scratch) as tmp:
            clock, recorder, hub, room = simulate.build(str(Path(tmp) / "s.sqlite3"),
                                                        ai=False, llm=False)
            try:
                other = MockLight(clock, on=False, device_id="esp32s3-0f0f0f")
                payloads = [other.apply("LOCAL", c) for c in ("ON", "OFF", "ON", "OFF")]
                for payload in payloads[:2] + payloads[3:]:  # seq 3 never arrives
                    hub.on_trace(payload)
                    clock.advance(1.0)
                snap = hub.snapshot()
            finally:
                recorder.close()
        self.assertEqual(snap["sequence"].get("gap"), 1)
        esp = {row["role"]: row for row in snap["devices"]["esp"]}
        self.assertEqual(sorted(esp), ["light", "lux", "pressure"])
        self.assertEqual((esp["light"]["online"], esp["light"]["fw_version"],
                          esp["light"]["trace_dropped"]), (True, "mock", 0))
        self.assertNotIn("rssi", esp["light"])  # a mock has no radio
        self.assertEqual({row["health"] for row in esp.values()}, {"ok"})


if __name__ == "__main__":
    unittest.main()
