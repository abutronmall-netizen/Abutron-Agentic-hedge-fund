"""Shadow scorer: replays logged plans over real subsequent bars. Read-only, no orders.

``python -m app.research_os.shadow --state-dir DIR`` appends outcomes for plans that
resolved (TP / SL / EXPIRED) and rewrites ``track-record.json`` (derived, rebuildable).
Rules mirror the existing FP shadow books: stop is checked first if both levels fall in
one M5 bar (conservative); the spread is added on the ask side for SELL.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time

from ..data.broker_files import Bar, utc_iso
from .ledger import M5, _paths, append_jsonl, ensure_dirs, read_bars, read_jsonl, read_ledger

EXPIRY_S = 48 * 3600
MIN_RESOLVED_FOR_STATS = 30


def walk(bars: list[Bar], side: str, entry: float, stop: float, target: float, spread: float,
         start_ts: int, expire_ts: int, r_target: float, fill_required: bool = False) -> dict:
    """Replay ``bars`` (closed M5, ascending). Returns result OPEN | TP | SL | EXPIRED."""
    dist = abs(entry - stop)
    if dist <= 0:
        return {"result": "INVALID", "r": None}
    n = 0
    mfe = mae = 0.0
    last_close = None
    filled = not fill_required  # pending (stop/limit) entries only count once price traded through the entry
    for b in bars:
        if b.open_utc < start_ts:
            continue
        if not filled:
            if b.low <= entry <= b.high:
                filled = True  # the fill bar itself is not scored (order of touches unknown)
            elif b.open_utc + M5 >= expire_ts:
                return {"result": "NO_FILL", "r": None, "resolved_ts": expire_ts, "bars": n}
            continue
        n += 1
        last_close = b.close
        if side == "BUY":
            sl, tp = b.low <= stop, b.high >= target
            fav, adv = (b.high - entry) / dist, (entry - b.low) / dist
        else:
            sl, tp = b.high + spread >= stop, b.low + spread <= target
            fav, adv = (entry - (b.low + spread)) / dist, ((b.high + spread) - entry) / dist
        if sl:
            return {"result": "SL", "r": -1.0, "resolved_ts": b.open_utc + M5, "bars": n, "ambiguous": bool(tp),
                    "mfe_r": round(max(mfe, 0), 2), "mae_r": round(max(mae, adv, 1.0), 2)}
        if tp:
            return {"result": "TP", "r": float(r_target), "resolved_ts": b.open_utc + M5, "bars": n, "ambiguous": False,
                    "mfe_r": round(max(mfe, fav), 2), "mae_r": round(max(mae, 0), 2)}
        mfe, mae = max(mfe, fav), max(mae, adv)
        if b.open_utc + M5 >= expire_ts:
            break
    if last_close is not None and bars and bars[-1].open_utc + M5 >= expire_ts:
        mtm = (last_close - entry) / dist if side == "BUY" else (entry - (last_close + spread)) / dist
        return {"result": "EXPIRED", "r": round(mtm, 3), "resolved_ts": expire_ts, "bars": n, "ambiguous": False,
                "mfe_r": round(mfe, 2), "mae_r": round(mae, 2)}
    return {"result": "OPEN", "r": None, "bars": n, "filled": filled}


def score_ledger(state_dir: str, now_ts: float | None = None) -> list[dict]:
    now_ts = time.time() if now_ts is None else now_ts
    paths = _paths(state_dir)
    done = {o["plan_id"] for o in read_jsonl(paths["outcomes"])}
    new = []
    cache: dict[tuple[str, str], list[Bar]] = {}
    for rec in read_ledger(state_dir):
        if not (rec.get("episode_new") and rec.get("status") == "PLAN") or rec["plan_id"] in done:
            continue
        key = (rec["broker"], rec["symbol"])
        if key not in cache:
            cache[key] = read_bars(state_dir, *key)
        start = -(-rec["scan_ts"] // M5) * M5  # first full M5 bar after the plan was logged
        res = walk(cache[key], rec["direction"], rec["entry"], rec["stop"], rec["target"],
                   float(rec.get("spread") or 0.0), start, rec["scan_ts"] + EXPIRY_S, float(rec.get("r_multiple") or 3.0))
        if res["result"] == "OPEN" and now_ts - rec["scan_ts"] > EXPIRY_S + 6 * 3600:
            res = {"result": "NO_DATA", "r": None}  # archive never covered the window
        if res["result"] == "OPEN":
            continue
        new.append({"plan_id": rec["plan_id"], "episode_id": rec["episode_id"], "broker": rec["broker"],
                    "symbol": rec["symbol"], "direction": rec["direction"], "entry": rec["entry"],
                    "stop": rec["stop"], "target": rec["target"], "scan_at": rec["scan_at"],
                    "confidence": rec.get("confidence"),
                    "scored_at": utc_iso(now_ts), **{k: v for k, v in res.items() if k != "resolved_ts"},
                    "resolved_at": utc_iso(res["resolved_ts"]) if res.get("resolved_ts") else None})
    append_jsonl(paths["outcomes"], new)
    return new


def build_track_record(state_dir: str, now_ts: float | None = None) -> dict:
    now_ts = time.time() if now_ts is None else now_ts
    ledger = read_ledger(state_dir)
    outcomes = read_jsonl(_paths(state_dir)["outcomes"])
    scans = sorted({r["scan_ts"] for r in ledger})
    brokers: dict[str, dict] = {}
    episodes = [r for r in ledger if r.get("episode_new") and r.get("status") == "PLAN"]
    by_plan = {o["plan_id"]: o for o in outcomes}
    span_days = (scans[-1] - scans[0]) / 86400 if len(scans) > 1 else 0.0
    for br in sorted({r["broker"] for r in ledger}):
        eps = [r for r in episodes if r["broker"] == br]
        outs = [by_plan[e["plan_id"]] for e in eps if e["plan_id"] in by_plan and by_plan[e["plan_id"]]["result"] in ("TP", "SL", "EXPIRED")]
        wins = [o for o in outs if (o["r"] or 0) > 0]
        losses = [o for o in outs if (o["r"] or 0) <= 0]
        sum_r = round(sum(o["r"] for o in outs), 2)
        gross_w, gross_l = sum(o["r"] for o in wins), -sum(o["r"] for o in losses)
        rate = len(eps) / span_days if span_days >= 0.25 else None
        need = max(0, MIN_RESOLVED_FOR_STATS - len(outs))
        brokers[br] = {
            "plans_logged": sum(1 for r in ledger if r["broker"] == br),
            "actionable_episodes": len(eps), "resolved": len(outs), "open": len(eps) - len(outs),
            "tp": sum(1 for o in outs if o["result"] == "TP"), "sl": sum(1 for o in outs if o["result"] == "SL"),
            "expired": sum(1 for o in outs if o["result"] == "EXPIRED"),
            "win_rate": round(len(wins) / len(outs), 3) if outs else None,
            "avg_r": round(sum_r / len(outs), 3) if outs else None, "sum_r": sum_r,
            "profit_factor": round(gross_w / gross_l, 2) if gross_l > 0 else None,
            "enough_data": len(outs) >= MIN_RESOLVED_FOR_STATS,
            "est_days_to_enough": (round(need / rate, 1) if (rate and need) else (0 if not need else None)),
            "per_symbol": {},
        }
        for o in outs:
            ps = brokers[br]["per_symbol"].setdefault(o["symbol"], {"n": 0, "sum_r": 0.0})
            ps["n"] += 1
            ps["sum_r"] = round(ps["sum_r"] + o["r"], 2)
    return {
        "schema": "abutron.research_os.track.v1", "generated_at": utc_iso(now_ts),
        "since": utc_iso(scans[0]) if scans else None, "scans": len(scans), "span_days": round(span_days, 2),
        "min_resolved_for_stats": MIN_RESOLVED_FOR_STATS, "scoring": "real archived M5 bars after each plan; SL first if both in one bar; 3R target; 48h expiry marked to market",
        "brokers": brokers,
        "recent": [{k: o[k] for k in ("broker", "symbol", "direction", "result", "r", "scan_at", "resolved_at") if k in o} for o in outcomes[-12:]],
    }


def _atomic(path: str, payload: dict) -> None:
    fd, tmp = tempfile.mkstemp(prefix=".track-", dir=os.path.dirname(os.path.abspath(path)))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=1)
        fh.write("\n")
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state-dir", required=True)
    args = ap.parse_args(argv)
    ensure_dirs(args.state_dir)
    new = score_ledger(args.state_dir)
    track = build_track_record(args.state_dir)
    _atomic(_paths(args.state_dir)["track"], track)
    print(json.dumps({"new_outcomes": len(new), "scans": track["scans"], "brokers": {b: {"resolved": v["resolved"], "open": v["open"]} for b, v in track["brokers"].items()}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
