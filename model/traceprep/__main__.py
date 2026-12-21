"""Generate local synthetic datasets without model or hardware dependencies."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from .bundle import validate_bundle, write_bundle
from .generate import demo_examples, generate_episodes
from .labels import LabelPolicy


def reference_hashes():
    workspace = Path(__file__).resolve().parents[2]
    paths = [workspace / "demo-sync-v1.1.md"]
    paths.extend(sorted(workspace.glob("*v1.1*2026-10-08.md")))
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in paths if path.is_file()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("generate", "examples"):
        sub = commands.add_parser(name)
        sub.add_argument("--out", type=Path, required=True, help="New output folder; never overwritten")
        sub.add_argument("--horizon-ms", type=int, default=6000, help="Provisional future outcome horizon")
        sub.add_argument("--max-gap-ms", type=int, default=2500, help="Provisional reversal gap limit")
        if name == "generate":
            sub.add_argument("--seed", type=int, default=20261008)
            sub.add_argument("--per-family", type=int, default=100, help="Groups per family, multiple of 10")
    validate = commands.add_parser("validate")
    validate.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "validate":
            result = validate_bundle(args.path)
        else:
            policy = LabelPolicy(args.horizon_ms, args.max_gap_ms)
            config = {"mode": args.command, "reference_documents_sha256": reference_hashes()}
            if args.command == "generate":
                episodes = generate_episodes(args.seed, args.per_family)
                config.update(seed=args.seed, per_family=args.per_family)
            else:
                episodes = demo_examples()
            manifest = write_bundle(args.out, episodes, policy, config)
            result = {"output": str(args.out), "origin": "synthetic", "counts": manifest["counts"]}
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
        return 0
    except (ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
