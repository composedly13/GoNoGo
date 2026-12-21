"""Run the local N5 MLP through its explicitly experimental Nordic UART route."""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import struct
import time

ROOT = Path(__file__).resolve().parents[1]
from protocol import decode_payload, encode
from serial_probe import Client, open_port

MODEL = ROOT.parents[1] / "model/artifacts/pc_handoff68_n5_draft_v2/mlp8.json"
FEATURES = ROOT.parents[1] / "model/data/handoff68_n5_draft_v2/features_v1.csv"
GOLDEN_ROWS = {0: 52, 45: 57, 321: 58, 777: 0}


def load_vectors():
    vectors = [("all_zero", bytes(68), 19), ("all_127", bytes([127]) * 68, 0)]
    with FEATURES.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    for index, expected in GOLDEN_ROWS.items():
        row = rows[index]
        vector = bytes(int(row[f"f{i:02d}"]) for i in range(68))
        vectors.append((f"synthetic_row_{index}", vector, expected))
    return vectors


def experimental_request(client, payload):
    port = client.port
    ident = client.next_id
    client.next_id = (ident + 1) & 0xFFFF
    port.write(encode(1, ident, payload))
    started = time.monotonic()
    while time.monotonic() - started < 0.150:
        chunk = port.read(min(244, max(1, port.in_waiting)))
        now = time.monotonic()
        for frame in client.decoder.feed(chunk, now * 1000):
            if frame["req_id"] != ident:
                continue
            if frame["type"] not in (0x81, 0xEE):
                continue
            rtt_ms = (now - started) * 1000
            if frame["type"] == 0xEE:
                raise RuntimeError(f"Nordic returned ERROR: {decode_payload(frame)}")
            return frame, rtt_ms
    raise TimeoutError("Nordic did not answer within 150 ms")


def run(port_name):
    with open_port(port_name) as port:
        port.reset_input_buffer()
        client = Client(port)

        status = client.request(2)["decoded"]
        info = client.request(3)["decoded"]
        if info["fw_build"] != 0x00000301:
            raise AssertionError(f"unexpected firmware build: {info['fw_build']:#x}")
        if status["models"] != 0 or info["neuton_model_id"] or info["axon_model_id"]:
            raise AssertionError("experimental route must not claim a contract Neuton/Axon model")

        results = []
        for name, features, expected_p in load_vectors():
            payload = bytes([0xFD, 0, 68]) + features
            frame, rtt_ms = experimental_request(client, payload)
            body = frame["payload"]
            if frame["type"] != 0x81 or len(body) != 10:
                raise AssertionError("invalid experimental INFER_RESP frame")
            status_code, count, engine, p_q, c_q, reserved, infer_us = struct.unpack(
                "<BBBBBBI", body
            )
            if status_code != 0 or count != 1 or engine != 3 or reserved != 0:
                raise AssertionError("unexpected experimental inference result header")
            if c_q != abs(2 * p_q - 255) or abs(p_q - expected_p) > 2:
                raise AssertionError(
                    f"{name}: p_q={p_q}, expected {expected_p}±2, confidence={c_q}"
                )
            if not (0 < infer_us <= 20_000):
                raise AssertionError(f"unexpected Nordic inference time: {infer_us} us")
            results.append({"name": name, "expected_p_q": expected_p, "p_q": p_q,
                            "confidence_q": c_q, "infer_us": infer_us,
                            "rtt_ms_pc_host": round(rtt_ms, 3)})

        final_status = client.request(2)["decoded"]
        if final_status["infer_count"] != len(results):
            raise AssertionError("STATUS infer_count does not match successful model runs")

        model_hash = hashlib.sha256(MODEL.read_bytes()).hexdigest()
        return {"scope": "local experimental C MLP on nRF54 CPU; not contract engine 1/2",
                "port": port_name, "fw_build": info["fw_build"],
                "jlink_serial": "1051870911", "model": "handoff68 N5 draft v2 MLP 68-8-1",
                "model_sha256": model_hash, "feature_spec": "experimental 0xFD",
                "engine_code": 3, "contract_spec_1_still_unavailable": True,
                "status_models_bitmap": status["models"], "results": results,
                "status_infer_count": final_status["infer_count"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = run(args.port)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
