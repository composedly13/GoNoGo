"""Compare the Axon N5 model on the DK through contract feature_spec=1."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import time

from protocol import Decoder, decode_payload, encode
from serial_probe import Client, open_port

ROOT = Path(__file__).resolve().parents[1]
FEATURES = ROOT.parents[1] / "model/data/handoff68_n5_draft_v2/features_v1.csv"
EXPORT_REPORT = ROOT / "axon_n5/export-report.json"
TFLITE_MODEL = ROOT / "axon_n5/n5_handoff68_int8.tflite"
FIRMWARE = ROOT / "build/nordic_link/zephyr/zephyr.hex"
TEST_SPLIT_GOLDENS = ROOT / "axon_n5/test_split_goldens.jsonl"
GOLDEN_ROWS = (0, 45, 321, 777)
EXPECTED_FW_BUILD = 0x00000402
CONTRACT_AXON_ENGINE = 2
MAX_SCORE_DELTA = 2


def expected_model_id(export_report):
    """First four source-model SHA-256 bytes, interpreted as little-endian u32."""
    digest = bytes.fromhex(export_report["source_model_sha256"])
    if len(digest) != 32:
        raise ValueError("source model SHA-256 must contain 32 bytes")
    return int.from_bytes(digest[:4], "little")


def load_vectors():
    export_report = json.loads(EXPORT_REPORT.read_text(encoding="utf-8"))
    expected = {item["name"]: item["tflite_p_q"]
                for item in export_report["golden_vectors"]}
    vectors = [("all_zero", bytes(68)), ("all_127", bytes([127]) * 68)]
    with FEATURES.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for row_index in GOLDEN_ROWS:
        name = f"synthetic_row_{row_index}"
        row = rows[row_index]
        values = bytes(int(row[f"f{i:02d}"]) for i in range(68))
        vectors.append((name, values))
    if {name for name, _ in vectors} != set(expected):
        raise ValueError("PC TFLite report and probe golden vectors do not match")
    return [(name, values, expected[name]) for name, values in vectors]


def load_test_split_vectors():
    vectors = []
    with TEST_SPLIT_GOLDENS.open(encoding="utf-8") as stream:
        for index, line in enumerate(stream):
            record = json.loads(line)
            values = record.get("q")
            expected = record.get("tflite_p_q")
            if (not isinstance(values, list) or len(values) != 68 or
                    any(type(value) is not int or not 0 <= value <= 127 for value in values) or
                    type(expected) is not int or not 0 <= expected <= 255):
                raise ValueError(f"invalid held-out test vector at line {index + 1}")
            vectors.append((f"heldout_test_{index}", bytes(values), expected))
    if not vectors:
        raise ValueError("held-out test vector file is empty")
    return vectors


def infer(client, payload):
    port = client.port
    ident = client.next_id
    client.next_id = (ident + 1) & 0xFFFF
    port.write(encode(1, ident, payload))
    started = time.monotonic()
    while time.monotonic() - started < 0.150:
        chunk = port.read(min(244, max(1, port.in_waiting)))
        now = time.monotonic()
        for frame in client.decoder.feed(chunk, now * 1000):
            if frame["req_id"] != ident or frame["type"] not in (0x81, 0xEE):
                continue
            if frame["type"] == 0xEE:
                raise RuntimeError(f"Nordic ERROR payload: {frame['payload'].hex()}")
            body = frame["payload"]
            if len(body) != 10:
                raise AssertionError(f"unexpected contract INFER_RESP: {body.hex()}")
            status, count, engine, p_q, c_q, reserved, infer_us = struct.unpack(
                "<BBBBBBI", body
            )
            if (status != 0 or count != 1 or engine != CONTRACT_AXON_ENGINE or
                    reserved != 0 or c_q != abs(2 * p_q - 255)):
                raise AssertionError(f"invalid contract inference response: {body.hex()}")
            return p_q, c_q, infer_us, (now - started) * 1000
    raise TimeoutError("Nordic did not answer within the 150 ms host deadline")


def run(port_name, max_score_delta=MAX_SCORE_DELTA, sweep_test_split=False):
    vectors = load_test_split_vectors() if sweep_test_split else load_vectors()
    with open_port(port_name) as port:
        port.reset_input_buffer()
        client = Client(port)
        status = client.request(2)["decoded"]
        info = client.request(3)["decoded"]
        if info["fw_build"] != EXPECTED_FW_BUILD:
            raise AssertionError(f"wrong firmware build: {info['fw_build']:#x}")
        expected_id = expected_model_id(json.loads(EXPORT_REPORT.read_text(encoding="utf-8")))
        if (status["models"] != 2 or info["neuton_model_id"] != 0 or
                info["axon_model_id"] != expected_id):
            raise AssertionError("STATUS/INFO does not identify the installed contract Axon model")

        results = []
        for name, features, reference_p_q in vectors:
            p_q, c_q, infer_us, rtt_ms = infer(
                client, bytes([1, 0, 68]) + features
            )
            delta = abs(p_q - reference_p_q)
            if not 0 < infer_us < 150_000:
                raise AssertionError(f"invalid Nordic inference time: {infer_us} us")
            results.append({"name": name, "pc_tflite_p_q": reference_p_q,
                            "nordic_p_q": p_q, "abs_delta_p_q": delta,
                            "confidence_q": c_q, "infer_us": infer_us,
                            "rtt_ms_pc_host": round(rtt_ms, 3)})

        final_status = client.request(2)["decoded"]
        if final_status["infer_count"] - status["infer_count"] != len(vectors):
            raise AssertionError(
                f"STATUS inference count delta mismatch: {final_status['infer_count']} - "
                f"{status['infer_count']} vs {len(vectors)}"
            )

    return {
        "scope": "synthetic handoff68 MLP on nRF54LM20B Axon NPU; official contract over PC USB host",
        "jlink_serial": "1051870911",
        "port": port_name,
        "fw_build": EXPECTED_FW_BUILD,
        "feature_spec": 1,
        "engine_code": CONTRACT_AXON_ENGINE,
        "official_contract_spec_1_available": True,
        "axon_model_id": expected_id,
        "model": "handoff68 N5 draft v2, int8 MLP 68-8-1",
        "dataset_split": "synthetic held-out test" if sweep_test_split else "six golden vectors",
        "tested_vector_count": len(results),
        "source_model_sha256": json.loads(EXPORT_REPORT.read_text(encoding="utf-8"))["source_model_sha256"],
        "tflite_sha256": hashlib.sha256(TFLITE_MODEL.read_bytes()).hexdigest(),
        "firmware_sha256": hashlib.sha256(FIRMWARE.read_bytes()).hexdigest(),
        "comparison": "PC TFLite vs Nordic Axon",
        "max_allowed_abs_delta_p_q": max_score_delta,
        "max_observed_abs_delta_p_q": max(item["abs_delta_p_q"] for item in results),
        "score_match_passed": max(item["abs_delta_p_q"] for item in results) <= max_score_delta,
        "initial_status": status,
        "info": info,
        "results": results,
        "final_status": final_status,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-score-delta", type=int, default=MAX_SCORE_DELTA,
                        help="maximum allowed absolute p_q difference from PC TFLite")
    parser.add_argument("--sweep-test-split", action="store_true",
                        help="run all held-out synthetic test vectors instead of six goldens")
    args = parser.parse_args()
    report = run(args.port, args.max_score_delta, args.sweep_test_split)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    summary = {key: report[key] for key in (
        "scope", "dataset_split", "tested_vector_count", "max_allowed_abs_delta_p_q",
        "max_observed_abs_delta_p_q", "score_match_passed", "firmware_sha256",
    )}
    print(json.dumps(summary, indent=2))
    if not report["score_match_passed"]:
        raise SystemExit("Nordic Axon scores exceeded the requested comparison tolerance")
