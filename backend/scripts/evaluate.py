from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.services.evaluation import run_offline_evaluation


async def main() -> int:
    parser = argparse.ArgumentParser(description="Run the offline Abutron research evaluation suite")
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    report = await run_offline_evaluation()
    rendered = json.dumps(report, indent=2)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
