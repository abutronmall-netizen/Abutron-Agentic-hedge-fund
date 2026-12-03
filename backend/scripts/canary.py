from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.agents.openai_compatible import OpenAICompatibleProvider
from app.config import settings
from app.data.public import PublicDataProvider
from app.services.canary import run_canary


async def main() -> int:
    parser = argparse.ArgumentParser(description="Run an explicit live public-data and hosted-model canary; never sends trades")
    parser.add_argument("--live", action="store_true", help="Required acknowledgement that external SEC/Stooq/FRED/model calls will be made")
    parser.add_argument("--tickers", default="NVDA,MSFT,AVGO", help="Comma-separated issuer canary set")
    parser.add_argument("--max-cost-usd", type=float, default=1.0)
    parser.add_argument("--output", type=Path, required=True, help="JSON result path; includes per-issuer evidence and failures")
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required; use evaluate.py for offline/adversarial evaluation")
    if settings.data_provider != "public" or settings.agent_provider != "openai":
        parser.error("Live canary requires DATA_PROVIDER=public and AGENT_PROVIDER=openai; deterministic results cannot pass as a model canary")
    if "example.invalid" in settings.public_data_user_agent:
        parser.error("Set an identifiable PUBLIC_DATA_USER_AGENT")
    if args.max_cost_usd <= 0:
        parser.error("--max-cost-usd must be positive")
    tickers = list(dict.fromkeys(item.strip().upper() for item in args.tickers.split(",") if item.strip()))
    if not 1 <= len(tickers) <= 10:
        parser.error("Canary accepts between 1 and 10 distinct issuers")
    report = await run_canary(PublicDataProvider(), OpenAICompatibleProvider(), tickers, simulated=False, max_cost_usd=args.max_cost_usd)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps({"passed": report["passed"], "mode": report["mode"], "totals": report["totals"], "output": str(args.output)}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
