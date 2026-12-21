"""Offline repeat labels: the contract 6.2a/6.2b expected-label table as tests.

All records are synthetic contract examples, not measurements or a dataset.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from train.labels import Break, LabelRecord, label_sample  # noqa: E402

T0 = 1000.0  # Pi clock seconds at device mono 5000 ms


def rec(seq: int, t: float, cls: str, token: str, direction: str, *, changed: bool = True,
        ok: bool = True, boot: str = "b1", target: str = "ep1/OnOff",
        device: str = "esp-1") -> LabelRecord:
    return LabelRecord(f"i{seq}", device, boot, target, seq, int(5000 + t * 1000), T0 + t, cls,
                       token, direction, changed, ok)


def A(seq, t, direction="ON", **kw):
    return rec(seq, t, "CASE", "case:A", direction, **kw)


def B(seq, t, direction="OFF", **kw):
    return rec(seq, t, "CASE", "case:B", direction, **kw)


def LOCAL(seq, t, direction="OFF"):
    return rec(seq, t, "LOCAL", "local:button0", direction)


def label(records, breaks=(), *, until=60.0, lookback=None):
    sample = records[0]
    start = sample.received_s if lookback is None else T0 + lookback
    return label_sample(sample, records, list(breaks), lookback_start_s=start,
                        observed_until_s=T0 + until)


class ContractExampleTests(unittest.TestCase):
    """Rows of the 6.2a expected-label table, in order."""

    def test_two_alternations_before_any_intervention_is_1(self) -> None:
        self.assertEqual(label([A(1, 0), B(2, 1.5), A(3, 3.0)]).value, 1)

    def test_confirmed_1_is_kept_when_a_pause_follows(self) -> None:
        pause = Break(T0 + 4.0, T0 + 64.0, "a_pause")
        self.assertEqual(label([A(1, 0), B(2, 1.5), A(3, 3.0)], [pause], until=5).value, 1)

    def test_fully_observed_quiet_future_is_0(self) -> None:
        result = label([A(1, 0), A(2, 4.0, changed=False)])
        self.assertEqual((result.value, result.reason), (0, "no_repeat_observed"))
        self.assertEqual(label([A(1, 0)]).value, 0)

    def test_collection_end_missing_record_or_reboot_before_confirmation_is_null(self) -> None:
        self.assertEqual(label([A(1, 0), B(2, 1.5)], until=3.0).reason, "observation_end")
        self.assertEqual(label([A(1, 0), B(2, 1.5), A(4, 3.0)]).reason, "missing_record")
        reboot = Break(T0 + 3.0, T0 + 3.0, "reboot", "esp-1")
        self.assertEqual(label([A(1, 0), B(2, 1.5)], [reboot]).reason, "reboot")

    def test_pause_after_one_alternation_is_null(self) -> None:
        pause = Break(T0 + 3.0, T0 + 63.0, "a_pause")
        result = label([A(1, 0), B(2, 1.5)], [pause])
        self.assertEqual((result.value, result.reason), (None, "a_pause"))

    def test_local_or_group_before_confirmation_is_null(self) -> None:
        self.assertEqual(label([A(1, 0), LOCAL(2, 2.0)]).reason, "local_or_group_in_future")
        group = rec(2, 2.0, "GROUP", "group:0001", "OFF")
        self.assertEqual(label([A(1, 0), group]).value, None)

    def test_unchanged_case_updates_the_comparator_but_does_not_count(self) -> None:
        x_on = rec(1, 0, "CASE", "case:X", "ON")
        y_on = rec(2, 1.0, "CASE", "case:Y", "ON", changed=False)
        y_off = rec(3, 2.0, "CASE", "case:Y", "OFF")
        x_on2 = rec(4, 3.0, "CASE", "case:X", "ON")
        self.assertEqual(label([x_on, y_on, y_off, x_on2]).value, 0)

    def test_local_reference_starts_a_fresh_comparison(self) -> None:
        self.assertEqual(label([LOCAL(1, 0), A(2, 1.5), B(3, 3.0), A(4, 4.5)]).value, 1)

    def test_group_reference_or_sample_during_pause_is_null(self) -> None:
        group = rec(1, 0, "GROUP", "group:0001", "ON")
        self.assertEqual(label([group, B(2, 1.0), A(3, 2.0)]).reason, "group_reference")
        pause = Break(T0 - 10.0, T0 + 50.0, "a_pause")
        self.assertEqual(label([A(1, 0), B(2, 1.5), A(3, 3.0)], [pause]).reason, "history_a_pause")


class BoundaryTests(unittest.TestCase):
    def test_intervention_inside_the_feature_lookback_is_null(self) -> None:
        marker = Break(T0 - 2.0, T0 - 2.0, "manual_a_release")
        result = label([A(1, 0)], [marker], lookback=-5.0)
        self.assertEqual(result.reason, "history_manual_a_release")
        self.assertEqual(label([A(1, 0)], [marker], lookback=-1.0).value, 0)

    def test_records_beyond_15_seconds_do_not_count(self) -> None:
        self.assertEqual(label([A(1, 0), B(2, 1.5), A(3, 15.5)]).value, 0)

    def test_break_at_the_same_instant_as_the_confirming_record_wins(self) -> None:
        pause = Break(T0 + 3.0, T0 + 63.0, "a_pause")
        self.assertIsNone(label([A(1, 0), B(2, 1.5), A(3, 3.0)], [pause]).value)

    def test_other_device_outage_is_ignored_but_global_one_is_not(self) -> None:
        other = Break(T0 + 2.0, T0 + 5.0, "input_outage", "esp-2")
        self.assertEqual(label([A(1, 0)], [other]).value, 0)
        mqtt = Break(T0 + 2.0, T0 + 5.0, "input_outage")
        self.assertEqual(label([A(1, 0)], [mqtt]).reason, "input_outage")

    def test_failed_command_before_confirmation_is_null(self) -> None:
        self.assertEqual(label([A(1, 0), B(2, 1.5, ok=False)]).reason, "failed_command_in_future")

    def test_other_targets_fill_the_sequence_but_do_not_count(self) -> None:
        other = B(2, 1.0, target="ep2/OnOff")
        self.assertEqual(label([A(1, 0), other, B(3, 1.5), A(4, 3.0)]).value, 1)
        self.assertEqual(label([A(1, 0), other]).value, 0)


if __name__ == "__main__":
    unittest.main()
