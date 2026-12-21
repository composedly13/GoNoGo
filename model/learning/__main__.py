import argparse
import json
from pathlib import Path
import sys

from .experiment import replay, train_experiment


def main():
    parser = argparse.ArgumentParser(description="Experimental PC risk models; no Nordic upload")
    commands = parser.add_subparsers(dest="command", required=True)
    train = commands.add_parser("train")
    train.add_argument("--data", type=Path, required=True)
    train.add_argument("--out", type=Path, required=True)
    train.add_argument("--seed", type=int, default=20261008)
    train.add_argument("--epochs", type=int, default=200)
    play = commands.add_parser("replay")
    play.add_argument("--model", type=Path, required=True)
    play.add_argument("--data", type=Path, required=True)
    play.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "train":
            result = train_experiment(args.data, args.out, args.seed, args.epochs)
            summary = {"output": str(args.out), "scope": result["scope"],
                       "selected_model": result["selected_model"],
                       "test": {k: v["test"] for k, v in result["methods"].items()}}
        else:
            summary = {"output": str(args.out), "execution": "PC", "rows": replay(args.model, args.data, args.out)}
        print(json.dumps(summary, ensure_ascii=True, sort_keys=True, allow_nan=False))
        return 0
    except (ValueError, OSError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
