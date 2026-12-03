"""Offline JSON evaluation; do not load real child data without consent."""

import argparse
import json
from pathlib import Path

from services.matching_evaluation import evaluate_groups


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure reviewed candidate ranking recall")
    parser.add_argument("dataset", type=Path, help="JSON file of labeled case groups")
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    groups = json.loads(args.dataset.read_text(encoding="utf-8"))
    if not isinstance(groups, list):
        parser.error("Dataset root must be a list")
    print(json.dumps(evaluate_groups(groups, k=args.k), indent=2))


if __name__ == "__main__":
    main()
