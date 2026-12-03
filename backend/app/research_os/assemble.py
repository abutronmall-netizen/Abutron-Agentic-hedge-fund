"""Assemble the complete Research OS report: plans, data health, ledger, track record, comparison.

Research only: ``execution_enabled`` is False and ``orders_sent`` is 0 in every output. The
private report keeps masked last-4 runner labels; the public view carries neither account
numbers, server names nor equity, only generic labels ("FP demo A").
"""
from __future__ import annotations

import time

from ..data.broker_files import BrokerSnapshot, utc_iso
from ..data.symbol_map import FP_MARKETS, IC_MARKETS
from .compare import aggregate_by_broker, build_comparison, load_runners
from .ledger import archive_bars, archive_span, record_scan
from .plans import Spec, build_plan, load_specs
from .scanner import ORDERS_SENT, build_report, public_view
from .shadow import build_track_record

BROKER_KEY = {FP_MARKETS: "fp", IC_MARKETS: "ic"}
RISK_PCT = 0.5


def data_health(scan: dict) -> dict:
    """Per-symbol feed health. Stale or missing data is reported, never hidden."""
    rows = []
    counts = {"OK": 0, "STALE": 0, "MISSING": 0}
    for s in scan.get("symbols", []):
        f = s["freshness"]
        missing_tfs = [tf for tf, n in f["bars"].items() if n == 0]
        stale_tfs = [tf for tf in f["bars"] if f["bars"][tf] and tf not in f["fresh_timeframes"]]
        if f["quote_age_s"] is None or len(missing_tfs) == len(f["bars"]):
            st = "MISSING"
        elif not f["quote_fresh"] or stale_tfs or missing_tfs:
            st = "STALE"
        else:
            st = "OK"
        counts[st] += 1
        rows.append({"symbol": s["symbol"], "status": st, "quote_age_s": f["quote_age_s"],
                     "stale_timeframes": stale_tfs, "missing_timeframes": missing_tfs,
                     "bars": f["bars"], "last_bar_utc": f["last_bar_utc"]})
    return {"feed_status": scan.get("status"), "feed_age_s": scan.get("feed_age_s"),
            "counts": counts, "symbols": rows,
            "note": "STALE usually means the market is closed (indices/FX weekend) or the feed EA is paused; it is flagged, not filled in."}


def _specs_for(broker: str, ctx_dir: str, fp_specs: dict[str, Spec]) -> dict[str, Spec]:
    own = load_specs(ctx_dir, BROKER_KEY[broker])
    if broker == FP_MARKETS:
        return own
    merged = {sym: sp.as_proxy() for sym, sp in fp_specs.items()}  # IC symbols without an exported spec: FP spec, flagged
    merged.update(own)  # exported IC spec always wins
    return merged


def build_full_report(snaps: dict[str, BrokerSnapshot], scans: list[dict], ctx_dir: str, state_dir: str | None,
                      pending: list[str], now_utc: float | None = None) -> dict:
    now = time.time() if now_utc is None else now_utc
    runners = load_runners(ctx_dir)
    fp_specs = load_specs(ctx_dir, "fp")
    for scan in scans:
        broker = scan["broker"]
        snap = snaps.get(broker)
        if snap is None or not scan.get("symbols"):
            scan["health"] = {"feed_status": scan.get("status"), "counts": {"OK": 0, "STALE": 0, "MISSING": 0}, "symbols": []}
            continue
        specs = _specs_for(broker, ctx_dir, fp_specs)
        accounts = [{"label": r["label"], "equity": r["equity"]} for r in runners if r["broker"] == broker and r.get("equity")]
        for s in scan["symbols"]:
            s["plan"] = build_plan(s, snap, specs.get(s["symbol"]), accounts, now)
        scan["health"] = data_health(scan)
        scan["spec_sources"] = sorted({s["plan"]["spec_source"] for s in scan["symbols"]})
    report = build_report(scans, now_utc=now, pending_brokers=pending)
    report["risk_per_plan_pct"] = RISK_PCT
    report["ledger"] = None
    if state_dir:
        written = {}
        for scan in scans:
            snap = snaps.get(scan["broker"])
            if snap is None or not scan.get("symbols"):
                continue
            added = archive_bars(state_dir, snap, scan["broker"])
            recs = record_scan(state_dir, now, scan["broker"], [s["plan"] for s in scan["symbols"]])
            written[scan["broker"]] = {"plans_appended": len(recs), "bars_archived": sum(added.values())}
        report["ledger"] = {"appended": written, "archive": {b: archive_span(state_dir, b) for b in written}}
        report["track_record"] = build_track_record(state_dir, now)
        report["comparison"] = build_comparison(state_dir, ctx_dir)
    return report


def _pub_plan(plan: dict, labels: dict[str, str]) -> dict:
    keep = ("direction", "status", "confidence", "entry", "entry_zone", "stop", "target", "r_multiple",
            "stop_distance", "reasons", "spec_source", "spread", "risk_per_lot_usd")
    out = {k: plan[k] for k in keep if k in plan}
    out["sizing"] = [{"account": labels.get(z["label"], "demo"), "lots": z.get("lots"), "risk_usd": z.get("risk_usd"),
                      "flags": z.get("flags", []), **({"min_lot_risk_pct": z["min_lot_risk_pct"]} if "min_lot_risk_pct" in z else {})}
                     for z in plan.get("sizing", [])]
    return out


def public_view_full(report: dict) -> dict:
    out = public_view(report)
    out["execution_enabled"] = False
    out["risk_per_plan_pct"] = report.get("risk_per_plan_pct", RISK_PCT)
    comp = report.get("comparison") or {}
    labels = comp.get("labels", {})
    by_broker = {s["broker"]: s for s in report["brokers"]}
    runner_latest: dict[str, dict] = {}
    # runner latest decisions (public label) per broker/symbol
    for r in comp.get("runners", []):
        for sym, lt in (r.get("latest") or {}).items():
            runner_latest.setdefault((r["broker"], sym), []).append(
                {"runner": labels.get(r["label"], "demo"), "signal": lt.get("signal"), "decision": lt.get("decision"), "ts": lt.get("ts")})
    for m in out["markets"]:
        scan = by_broker.get(m["broker"], {})
        m["health"] = {k: scan.get("health", {}).get(k) for k in ("feed_status", "feed_age_s", "counts", "symbols", "note")}
        m["spec_sources"] = scan.get("spec_sources", [])
        plans = {s["symbol"]: s for s in scan.get("symbols", [])}
        for s in m["symbols"]:
            full = plans.get(s["symbol"], {})
            if "plan" in full:
                s["plan"] = _pub_plan(full["plan"], labels)
            s["runners"] = runner_latest.get((m["broker"], s["symbol"]), [])
    tr = report.get("track_record")
    if tr:
        out["track_record"] = {k: tr[k] for k in ("generated_at", "since", "scans", "span_days", "min_resolved_for_stats", "scoring", "recent")}
        out["track_record"]["brokers"] = {b: {k: v for k, v in d.items()} for b, d in tr["brokers"].items()}
    if comp:
        out["comparison"] = {
            "note": comp["note"], "by_broker": aggregate_by_broker(comp["runners"]),
            "runners": [{"runner": labels.get(r["label"], "demo"), **{k: r[k] for k in (
                "broker", "runner_signals", "with_research_plan", "agree", "conflict", "research_neutral", "no_research_plan",
                "agreement_pct", "runner_shadow_r", "research_r_on_agreed", "research_actionable_episodes",
                "research_episodes_also_taken_by_runner", "actual_closed", "decisions_24h")},
                        "recent": r["recent"]} for r in comp["runners"]],
        }
    if report.get("ledger"):
        out["ledger"] = report["ledger"]
    return out
