"""Research OS plans versus what the demo MACROSS runners decided and traded. Read-only.

Inputs are the sanitised ``runners.json`` (staged by stage_ctx.py), the plan ledger and the
archived real bars. Nothing here talks to a broker or a trading database.
"""
from __future__ import annotations

import json
import os
from collections import defaultdict

from .ledger import M5, _paths, read_bars, read_jsonl, read_ledger
from .shadow import EXPIRY_S, walk

MATCH_WINDOW_S = 1800
COVERAGE_WINDOW_S = 3600


def load_runners(ctx_dir: str) -> list[dict]:
    try:
        with open(os.path.join(ctx_dir, "runners.json"), encoding="utf-8") as fh:
            return json.load(fh).get("runners", [])
    except (OSError, ValueError):
        return []


def public_labels(runners: list[dict]) -> dict[str, str]:
    """FP0512 -> 'FP demo A' ... letters by order; hides every account number."""
    out, seen = {}, defaultdict(int)
    for r in runners:
        pre = "FP" if r["broker"] == "fp_markets" else "IC"
        out[r["label"]] = f"{pre} demo {chr(65 + seen[pre])}"
        seen[pre] += 1
    return out


def _view(rec: dict | None) -> str:
    if not rec or rec.get("status") not in ("PLAN", "WATCH") or rec.get("direction") not in ("BUY", "SELL"):
        return "NEUTRAL"
    return rec["direction"]


def compare_runner(state_dir: str, runner: dict, ledger: list[dict], outcomes_by_ep: dict[str, dict]) -> dict:
    broker = runner["broker"]
    plans_by_sym: dict[str, list[dict]] = defaultdict(list)
    for r in ledger:
        if r["broker"] == broker:
            plans_by_sym[r["symbol"]].append(r)
    for v in plans_by_sym.values():
        v.sort(key=lambda r: r["scan_ts"])
    # one runner "episode" = first CANDIDATE row per (symbol, side, stop)
    seen, eps = set(), []
    for d in sorted(runner.get("decisions", []), key=lambda x: x["ts"]):
        key = (d["symbol"], d["side"], round(float(d.get("stop") or 0), 3))
        if key not in seen and d.get("stop") and d.get("price") and d.get("tp"):
            seen.add(key)
            eps.append(d)
    agree = conflict = neutral = no_plan = 0
    rows = []
    run_r: list[float] = []
    run_open = 0
    run_nofill = 0
    ros_eps: dict[str, float] = {}
    bars_cache: dict[str, list] = {}
    for d in eps:
        cands = [p for p in plans_by_sym.get(d["symbol"], []) if p["scan_ts"] <= d["ts"] and d["ts"] - p["scan_ts"] <= MATCH_WINDOW_S]
        rec = cands[-1] if cands else None
        if rec is None:
            no_plan += 1
            verdict = "NO_RESEARCH_PLAN"
        else:
            v = _view(rec)
            verdict = "AGREE" if v == d["side"] else ("CONFLICT" if v in ("BUY", "SELL") else "RESEARCH_NEUTRAL")
            agree += verdict == "AGREE"
            conflict += verdict == "CONFLICT"
            neutral += verdict == "RESEARCH_NEUTRAL"
        bars = bars_cache.setdefault(d["symbol"], read_bars(state_dir, broker, d["symbol"]))
        spread = float(rec.get("spread") or 0.0) if rec else 0.0
        res = walk(bars, d["side"], float(d["price"]), float(d["stop"]), float(d["tp"]), spread,
                   -(-d["ts"] // M5) * M5, d["ts"] + EXPIRY_S, 3.0, bool(d.get("pending"))) if bars else {"result": "OPEN", "r": None}
        if res["result"] in ("TP", "SL", "EXPIRED") and res.get("r") is not None:
            run_r.append(res["r"])
        elif res["result"] == "NO_FILL":
            run_nofill += 1
        else:
            run_open += 1
        ros = outcomes_by_ep.get(rec["episode_id"]) if rec and rec.get("episode_id") else None
        if ros and verdict == "AGREE" and rec["episode_id"] not in ros_eps and ros.get("r") is not None:
            ros_eps[rec["episode_id"]] = ros["r"]
        rows.append({"ts": d["ts"], "symbol": d["symbol"], "runner_side": d["side"], "research": verdict,
                     "runner_result": res["result"], "runner_r": res.get("r")})
    with_plan = agree + conflict + neutral
    # Research OS actionable episodes in the runner's decision window: did this runner also decide that way?
    covered = total_ros = 0
    t0 = min((d["ts"] for d in runner.get("decisions", [])), default=None)
    by_sym_dec: dict[str, list[dict]] = defaultdict(list)
    for d in runner.get("decisions", []):
        by_sym_dec[d["symbol"]].append(d)
    for r in ledger:
        if r["broker"] == broker and r.get("episode_new") and r.get("status") == "PLAN":
            total_ros += 1
            if any(x["side"] == r["direction"] and abs(x["ts"] - r["scan_ts"]) <= COVERAGE_WINDOW_S for x in by_sym_dec.get(r["symbol"], [])):
                covered += 1
    closed = runner.get("closed", [])
    closed_r = [c["pnl_usd"] / c["risk_usd"] for c in closed if c.get("risk_usd")]
    return {
        "label": runner["label"], "broker": broker,
        "runner_signals": len(eps), "with_research_plan": with_plan, "agree": agree, "conflict": conflict,
        "research_neutral": neutral, "no_research_plan": no_plan,
        "agreement_pct": round(100 * agree / with_plan, 1) if with_plan else None,
        "conflict_pct": round(100 * conflict / with_plan, 1) if with_plan else None,
        "runner_shadow_r": {"resolved": len(run_r), "open": run_open, "no_fill": run_nofill, "sum_r": round(sum(run_r), 2),
                            "avg_r": round(sum(run_r) / len(run_r), 3) if run_r else None},
        "research_r_on_agreed": {"resolved": len(ros_eps), "sum_r": round(sum(ros_eps.values()), 2)},
        "research_actionable_episodes": total_ros, "research_episodes_also_taken_by_runner": covered,
        "actual_closed": {"opened_7d": len(runner.get("opened", [])), "trades": len(closed), "pnl_usd": round(sum(c["pnl_usd"] for c in closed), 2),
                          "r_sum": round(sum(closed_r), 2) if closed_r else None, "r_trades": len(closed_r),
                          "source": runner.get("closed_source")},
        "decisions_24h": runner.get("counts_24h", {}),
        "latest": runner.get("latest", {}), "recent": rows[-8:],
    }


def build_comparison(state_dir: str, ctx_dir: str) -> dict:
    runners = load_runners(ctx_dir)
    ledger = read_ledger(state_dir)
    outcomes_by_ep = {o["episode_id"]: o for o in read_jsonl(_paths(state_dir)["outcomes"]) if o.get("episode_id")}
    per = [compare_runner(state_dir, r, ledger, outcomes_by_ep) for r in runners]
    return {"runners": per, "labels": public_labels(runners), "match_window_s": MATCH_WINDOW_S,
            "note": "agreement = runner signal and Research OS plan point the same way (a Research OS NEUTRAL counts as no agreement). "
                    "Runner R replays the runner's own stop/target over archived real M5 bars from the first Research OS scan."}


def aggregate_by_broker(per: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for b in sorted({p["broker"] for p in per}):
        rs = [p for p in per if p["broker"] == b]
        wp = sum(p["with_research_plan"] for p in rs)
        ag = sum(p["agree"] for p in rs)
        out[b] = {
            "runners": len(rs), "runner_signals": sum(p["runner_signals"] for p in rs),
            "with_research_plan": wp, "agree": ag, "conflict": sum(p["conflict"] for p in rs),
            "research_neutral": sum(p["research_neutral"] for p in rs),
            "agreement_pct": round(100 * ag / wp, 1) if wp else None,
            "runner_shadow_r": {"resolved": sum(p["runner_shadow_r"]["resolved"] for p in rs),
                                "sum_r": round(sum(p["runner_shadow_r"]["sum_r"] for p in rs), 2)},
            "actual_closed_trades": sum(p["actual_closed"]["trades"] for p in rs),
            "actual_pnl_usd": round(sum(p["actual_closed"]["pnl_usd"] for p in rs), 2),
        }
    return out
