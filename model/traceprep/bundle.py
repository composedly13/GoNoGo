"""Deterministic artifacts, integrity checks, and semantic regeneration."""
from collections import Counter
from dataclasses import asdict
import csv
import hashlib
import io
import json
from pathlib import Path

from . import __version__
from .labels import POLICY_NAME, LabelPolicy, make_sample
from .schema import EVENT_FIELDS, SCHEMA, SPLITS, validate_episode

BUNDLE_SCHEMA = "gonogo-trace-bundle-v1"
ARTIFACTS = {"episodes.jsonl", "events.csv", "labels.csv", "REPORT.md",
             "train.jsonl", "validation.jsonl", "test.jsonl"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _jsonl(rows):
    return "".join(_json(row) + "\n" for row in rows).encode("utf-8")


def _csv(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8-sig")


def _validate_episodes(episodes):
    if not isinstance(episodes, list) or not episodes:
        raise ValueError("dataset requires nonempty episodes")
    ids, groups = set(), {}
    for episode in episodes:
        errors = validate_episode(episode)
        if errors:
            raise ValueError("; ".join(errors))
        identity, group, split = episode["episode_id"], episode["group_id"], episode["split"]
        if identity in ids:
            raise ValueError("duplicate episode_id")
        ids.add(identity)
        if group in groups and groups[group] != split:
            raise ValueError("group crosses dataset splits")
        groups[group] = split


def _report(counts, policy):
    lines = ["# Nordic 데이터 준비 결과", "",
             "**전부 가상으로 생성한 개발용 데이터입니다. 실제 센서·Matter 기록이나 AI 성능 결과가 아닙니다.**", "",
             f"- 관측 세션(episode): {counts['episodes']:,}개",
             f"- 분할 단위(group): {counts['groups']:,}개",
             f"- 명령 이벤트 / 과거 기록 sample: {counts['events']:,}개",
             "- 같은 group의 대응 사례와 겹치는 과거 기록은 같은 split에 있습니다.",
             "- 원본의 상태·순서·시간·출처 형식 검사 통과. input은 과거 Source/Command/State/Timing만 포함합니다.", "",
             "| 구분 | 세션 | sample | 반복 있음(1) | 반복 없음(0) | 판단 불가(null) |",
             "|---|---:|---:|---:|---:|---:|"]
    for split in SPLITS:
        row = counts["splits"][split]
        lines.append(f"| {split} | {row['episodes']} | {row['samples']} | {row['positive']} | {row['negative']} | {row['unknown']} |")
    lines += ["", "## 임시 정답 기준", "",
              f"`{POLICY_NAME}`: 기준 이벤트부터 앞으로 {policy.horizon_ms}ms 안에 서로 다른 두 CASE 출처가",
              f"X→Y→X로 상태를 바꾸는 3개 변화를 관측하면 1입니다. 변화 간 간격은 {policy.max_gap_ms}ms 이하입니다.",
              "이는 실험용 기준이며 팀이 확정한 위험도 정의가 아닙니다. sample 수는 서로 독립적인 실험 횟수가 아닙니다.",
              "재전송으로 상태가 안 바뀌면 변화 횟수에 넣지 않습니다. LOCAL은 자동 반복 후보를 끊습니다.",
              "미래 관측이 부족하거나 정지 개입으로 반복 여부를 확인할 수 없으면 null로 남깁니다.",
              "null을 0으로 채워 학습하지 마세요. 이후 학습에서는 value가 0/1인 sample만 사용합니다.",
              "label은 미래 관측 결과이며 Go/No-Go/Hold 정답이나 confidence 값이 아닙니다.", "",
              "## 상황별 세션 수", "", "| 상황 | 세션 |", "|---|---:|"]
    lines += [f"| {family} | {count} |" for family, count in sorted(counts["families"].items())]
    lines += ["", "## 사용 범위", "",
              "raw JSONL과 CSV는 기록 준비용 내부 형식입니다. 최종 USB 프레임과 입력 68개를 정의하지 않습니다.",
              "학습 입력은 split JSONL의 input만 사용하며 target은 정답입니다. ID·scenario·split을 특징으로 쓰지 않습니다.",
              "CASE 출처 번호는 생성한 가상 ID이며 실제 인증 신원 추출을 검증한 것이 아닙니다.",
              "동일 prefix에 다른 미래를 붙인 대응 사례는 관측만으로 미래가 확정되지 않음을 보여 줍니다.",
              "고정된 10가지 생성 방식에는 편향이 있습니다. 최종 성능은 별도의 실제 수집 세션으로 평가해야 합니다.",
              "모델 학습·신뢰도 보정·Nordic 탑재·라파 연결은 아직 수행하지 않았습니다.", ""]
    return "\n".join(lines).encode("utf-8")


def _derive(episodes, policy):
    _validate_episodes(episodes)
    samples = {split: [] for split in SPLITS}
    event_rows, label_rows = [], []
    counts = {"episodes": len(episodes), "groups": len({e['group_id'] for e in episodes}),
              "events": sum(len(e["events"]) for e in episodes),
              "families": dict(sorted(Counter(e["scenario_family"] for e in episodes).items())),
              "splits": {}, "unknown_reasons": {}}
    reasons = Counter()
    for episode in episodes:
        split = episode["split"]
        for i, event in enumerate(episode["events"]):
            sample = make_sample(episode, i, policy)
            samples[split].append(sample)
            meta = {key: episode[key] for key in ("episode_id", "group_id", "split", "origin", "scenario_family")}
            event_rows.append({**meta, **event})
            label_rows.append({**meta, "anchor_seq": i + 1, "anchor_ms": event["mono_ms"],
                               "value": sample["target"]["value"], "reason": sample["target"]["reason"]})
            if sample["target"]["value"] is None:
                reasons[sample["target"]["reason"]] += 1
    for split in SPLITS:
        values = Counter(s["target"]["value"] for s in samples[split])
        counts["splits"][split] = {"episodes": sum(e["split"] == split for e in episodes),
                                    "samples": len(samples[split]), "positive": values[1],
                                    "negative": values[0], "unknown": values[None]}
    counts["unknown_reasons"] = dict(sorted(reasons.items()))
    meta_fields = ["episode_id", "group_id", "split", "origin", "scenario_family"]
    artifacts = {"episodes.jsonl": _jsonl(episodes),
                 "events.csv": _csv(meta_fields + list(EVENT_FIELDS), event_rows),
                 "labels.csv": _csv(meta_fields + ["anchor_seq", "anchor_ms", "value", "reason"], label_rows),
                 "REPORT.md": _report(counts, policy)}
    artifacts.update({f"{split}.jsonl": _jsonl(samples[split]) for split in SPLITS})
    return artifacts, counts


def write_bundle(out, episodes, policy, config):
    out = Path(out)
    if out.exists():
        raise FileExistsError(f"output exists; choose a new folder: {out}")
    artifacts, counts = _derive(episodes, policy)
    sources = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
               for path in sorted(Path(__file__).parent.glob("*.py"))}
    manifest = {"bundle_schema": BUNDLE_SCHEMA, "trace_schema": SCHEMA, "tool_version": __version__,
                "origin": "synthetic", "config": config,
                "label_policy": {"name": POLICY_NAME, "provisional": True, **asdict(policy)},
                "counts": counts, "tool_sources_sha256": sources,
                "artifacts": {name: hashlib.sha256(data).hexdigest() for name, data in sorted(artifacts.items())}}
    manifest_bytes = (_json(manifest) + "\n").encode("utf-8")
    out.mkdir(parents=True, exist_ok=False)
    for name, data in artifacts.items():
        (out / name).write_bytes(data)
    # The final file acts as a completion marker; partial output fails validation.
    (out / "manifest.json").write_bytes(manifest_bytes)
    return manifest


def validate_bundle(path):
    path = Path(path)
    manifest = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    if (not isinstance(manifest, dict) or manifest.get("bundle_schema") != BUNDLE_SCHEMA or
            manifest.get("trace_schema") != SCHEMA or manifest.get("origin") != "synthetic"):
        raise ValueError("unsupported manifest schema/origin")
    hashes = manifest.get("artifacts")
    if not isinstance(hashes, dict) or set(hashes) != ARTIFACTS:
        raise ValueError("manifest must contain the complete fixed artifact set")
    actual = {}
    for name, expected_hash in hashes.items():
        actual[name] = (path / name).read_bytes()
        if hashlib.sha256(actual[name]).hexdigest() != expected_hash:
            raise ValueError(f"artifact hash mismatch: {name}")
    label_config = manifest.get("label_policy", {})
    if (not isinstance(label_config, dict) or set(label_config) != {"name", "provisional", "horizon_ms", "max_gap_ms"}
            or label_config["name"] != POLICY_NAME or label_config["provisional"] is not True):
        raise ValueError("unsupported label policy")
    policy = LabelPolicy(label_config["horizon_ms"], label_config["max_gap_ms"])
    episodes = [json.loads(line) for line in actual["episodes.jsonl"].decode("utf-8").splitlines()]
    derived, counts = _derive(episodes, policy)
    for name in ARTIFACTS:
        if actual[name] != derived[name]:
            raise ValueError(f"derived artifact differs from raw trace: {name}")
    if counts != manifest.get("counts"):
        raise ValueError("manifest counts disagree with trace")
    return {"valid": True, "origin": "synthetic", "counts": counts,
            "scope": "integrity and local data semantics; not real-world model performance"}
