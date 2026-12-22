"""Train the short-window SVM and the long-window predictive model.

OpenShift Pipelines runs this every 12 hours:

    python -m acs_agent.train_predictive --logs /logs/train.jsonl --out /out/model.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from acs_agent.campaign import train_models


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--logs", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    artifact = train_models(load_jsonl(Path(args.logs)))
    destination = Path(args.out)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(artifact), encoding="utf-8")


if __name__ == "__main__":
    main()
