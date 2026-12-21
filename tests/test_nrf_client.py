"""R5 offline tests: feature_spec=1 builder, frame codec, nRF client with a mock.

The mock nRF returns fixture numbers, not model outputs.
"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from interaction_factory import Timeline  # noqa: E402
from model.clients import (  # noqa: E402
    AiSource,
    FrameDecoder,
    FrameType,
    NrfInferenceClient,
    encode_frame,
)
from model.clients.frame import (  # noqa: E402
    decode_error,
    decode_infer_response,
    decode_status,
    encode_infer_request,
)
from model.features import N, build_features_v1, quantize  # noqa: E402
from rpi5.mocks.clock import VirtualClock  # noqa: E402
from rpi5.mocks.nrf_device import MockNrfBehavior, MockNrfTransport  # noqa: E402

EXAMPLES = json.loads(
    (ROOT / "docs" / "handoff" / "examples" / "nrf54-frames.json").read_text(encoding="utf-8")
)
FRAMES = {f["name"]: bytes.fromhex(f["hex"]) for f in EXAMPLES["frames"]}


class FeatureSpecV1Tests(unittest.TestCase):
    def test_quantize_uses_contract_rounding(self) -> None:
        self.assertEqual(quantize(0.0), 0)
        self.assertEqual(quantize(0.5), 64)  # 63.5 + 0.5, not banker's rounding
        self.assertEqual(quantize(1.0), 127)
        self.assertEqual(quantize(2.0), 127)
        self.assertEqual(quantize(-1.0), 0)

    def test_scene_b_golden_vector(self) -> None:
        t = Timeline()
        t.local(0.0)  # light starts ON in the factory
        t.a(1.5)
        t.b(3.0)
        v = build_features_v1(t.records)
        self.assertEqual(len(v), N)
        self.assertEqual(v[:40], bytes(40))  # five zero-padded slots
        self.assertEqual(list(v[40:48]), [127, 0, 0, 0, 0, 127, 127, 0])
        self.assertEqual(list(v[48:56]), [0, 127, 0, 0, 127, 0, 127, 28])
        self.assertEqual(list(v[56:64]), [0, 127, 0, 0, 0, 127, 127, 28])
        self.assertEqual(list(v[64:68]), [18, 64, 32, 24])

    def test_no_local_in_window_sets_since_last_local_to_one(self) -> None:
        t = Timeline()
        t.a(0.0, "OFF")
        t.b(1.0, "ON")
        self.assertEqual(build_features_v1(t.records)[66], 127)

    def test_window_keeps_last_eight_and_rate_counts_all_within_30s(self) -> None:
        t = Timeline()
        for i in range(12):
            (t.a if i % 2 else t.b)(i * 1.0, "ON" if i % 2 else "OFF")
        v = build_features_v1(t.records)
        self.assertEqual(v[0 * 8 + 1], 127)  # slot 0 is a real CASE record now
        self.assertEqual(v[67], quantize(12 / 16))
        self.assertEqual(v[64], quantize(7 / 7))
        self.assertEqual(v[8 + 3], 0)  # alternating sources: never same as prev

    def test_toggle_direction_and_mixed_scope(self) -> None:
        t = Timeline()
        t.a(0.0, "TOGGLE")  # ON -> OFF
        v = build_features_v1(t.records)
        self.assertEqual(list(v[60:62]), [0, 127])
        with self.assertRaises(ValueError):
            build_features_v1([t.records[0], Timeline(boot="00000009").b(1.0)])


class FrameCodecTests(unittest.TestCase):
    def test_encoder_reproduces_contract_examples(self) -> None:
        self.assertEqual(encode_frame(FrameType.PING, 1), FRAMES["PING"])
        req = encode_infer_request(bytes([127, 0, 64, 100]), feature_spec=0xFE, model_select=1)
        self.assertEqual(encode_frame(FrameType.INFER_REQ, 42, req), FRAMES["INFER_REQ test spec"])

    def test_decoder_reads_contract_examples(self) -> None:
        dec = FrameDecoder()
        frames = dec.feed(b"\x00\x13" + FRAMES["STATUS"] + FRAMES["INFER_RESP"] + FRAMES["ERROR"])
        self.assertEqual([f.type for f in frames], [0x82, 0x81, 0xEE])
        status = decode_status(frames[0].payload)
        self.assertEqual((status.n_features, status.uptime_s, status.infer_count), (68, 3600, 1200))
        resp = decode_infer_response(frames[1].payload)
        self.assertEqual((resp.records[0].p_q, resp.records[0].c_q, resp.records[0].infer_us), (217, 179, 412))
        self.assertEqual(decode_error(frames[2].payload).code, 2)
        self.assertEqual(dec.skipped_bytes, 2)

    def test_crc_error_resyncs_on_next_sof_and_split_reads(self) -> None:
        bad = bytearray(FRAMES["PING"])
        bad[-1] ^= 0xFF
        dec = FrameDecoder()
        good = FRAMES["STATUS"]
        frames = dec.feed(bytes(bad) + good[:5])
        frames += dec.feed(good[5:])
        self.assertEqual([f.type for f in frames], [0x82])
        self.assertEqual(dec.crc_errors, 1)


def client_with(behavior: MockNrfBehavior | None = None, **kw):
    clock = VirtualClock(100.0)
    transport = MockNrfTransport(clock, behavior)
    client = NrfInferenceClient(transport, clock=clock, **kw)
    return clock, transport, client


FEATURES = bytes(68)


class NrfClientTests(unittest.TestCase):
    def test_handshake_then_inference_is_labelled_nrf(self) -> None:
        _, transport, client = client_with(MockNrfBehavior(p_q_for=lambda f: 217, latency_s=0.012))
        self.assertTrue(client.handshake())
        result = client.infer(FEATURES)
        self.assertEqual(result.ai_source, AiSource.NRF)
        self.assertEqual(result.engine, "nrf_neuton")
        self.assertEqual((result.p_q, result.c_q), (217, 179))
        self.assertAlmostEqual(result.rtt_ms, 12.0, places=3)
        self.assertEqual(result.model_id, "0x0000F00D")
        self.assertEqual(transport.infer_count, 1)

    def test_not_ready_without_handshake_and_no_fabricated_values(self) -> None:
        _, transport, client = client_with()
        result = client.infer(FEATURES)
        self.assertEqual(result.ai_source, AiSource.UNAVAILABLE)
        self.assertIsNone(result.p_q)
        self.assertEqual(transport.infer_count, 0)

    def test_feature_spec_mismatch_disables_ai_path(self) -> None:
        _, _, client = client_with(MockNrfBehavior(feature_spec=2))
        self.assertFalse(client.handshake())
        self.assertEqual(client.last_failure, "feature_spec_mismatch")

    def test_timeout_then_late_reply_is_dropped(self) -> None:
        behavior = MockNrfBehavior(p_q_for=lambda f: 200)
        clock, _, client = client_with(behavior)
        client.handshake()
        behavior.latency_s = 0.300
        slow = client.infer(FEATURES)
        self.assertEqual((slow.ai_source, slow.failure), (AiSource.UNAVAILABLE, "timeout"))
        self.assertAlmostEqual(clock() - 100.0, 0.040 + 0.150 + 0.0, delta=0.05)
        clock.advance(0.2)  # the late reply for the timed-out request is now waiting
        behavior.latency_s = 0.010
        behavior.p_q_for = lambda f: 30
        fresh = client.infer(FEATURES)
        self.assertEqual(fresh.ai_source, AiSource.NRF)
        self.assertEqual(fresh.p_q, 30)  # the late 200 was for an older req_id
        self.assertGreaterEqual(client.dropped_frames, 1)

    def test_crc_corrupted_reply_times_out(self) -> None:
        behavior = MockNrfBehavior()
        _, _, client = client_with(behavior)
        client.handshake()
        behavior.corrupt_next = 1
        self.assertEqual(client.infer(FEATURES).failure, "timeout")

    def test_error_frame_and_unplugged_device(self) -> None:
        behavior = MockNrfBehavior()
        _, _, client = client_with(behavior)
        client.handshake()
        behavior.error_code_next = 7
        self.assertEqual(client.infer(FEATURES).failure, "nrf_error_7")
        behavior.offline = True
        result = client.infer(FEATURES)
        self.assertEqual(result.failure, "io_error")
        self.assertFalse(client.ready)

    def test_three_missed_pings_mark_not_ready(self) -> None:
        behavior = MockNrfBehavior()
        _, _, client = client_with(behavior)
        client.handshake()
        behavior.drop_next = 3
        for _ in range(3):
            self.assertIsNone(client.ping())
        self.assertFalse(client.ready)

    def test_configured_fallback_is_labelled_fallback(self) -> None:
        class Fixed:
            model_id = "test-fallback"

            def estimate_p_q(self, features: bytes) -> int:
                return 10

        _, _, client = client_with(fallback=Fixed())
        result = client.infer(FEATURES)
        self.assertEqual((result.ai_source, result.engine, result.c_q), (AiSource.FALLBACK, "pi_fallback", 235))

    def test_req_id_wraps(self) -> None:
        _, _, client = client_with()
        client._next_req = 0xFFFF
        self.assertEqual(client._req_id(), 0xFFFF)
        self.assertEqual(client._req_id(), 0)


@unittest.skipUnless(os.name == "posix" and hasattr(os, "openpty"), "needs a POSIX pty")
class PosixSerialTests(unittest.TestCase):
    def test_round_trip_through_a_pty(self) -> None:
        from model.clients.serial_posix import PosixSerialTransport

        master, slave = os.openpty()
        path = os.ttyname(slave)
        with PosixSerialTransport(path) as port:
            port.write(FRAMES["PING"])
            self.assertEqual(os.read(master, 64), FRAMES["PING"])
            os.write(master, FRAMES["STATUS"])
            got = b""
            while len(got) < len(FRAMES["STATUS"]):
                got += port.read(1.0)
            self.assertEqual(got, FRAMES["STATUS"])
            self.assertEqual(port.read(0.01), b"")
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    unittest.main()
