#!/usr/bin/env python3
"""Read-only live/demo FX account scoreboard and bleed-finder.

Parses MT5 EA account snapshots (``ABXIC_TRADE_ACCOUNT_V1.txt`` TSV format used by
``abutron-fx-system``) joined with runner ``orders.jsonl`` (``REQUEST``/``ACK``),
plus optional ``--trades-json`` for generic trade records. Never imports broker SDKs,
opens network connections, modifies files, or sends orders.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import math
import sys
from pathlib import Path
from typing import Any

# Support direct execution (`python backend/scripts/fx_scoreboard.py`) and pytest imports.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from abutron_risk_core.instruments import UnknownInstrumentError, decompose_symbol  # noqa: E402

UTC = dt.timezone.utc
SESSIONS = (("ASIA", 0, 7), ("LONDON", 7, 12), ("NY", 12, 17), ("LATE_NY", 17, 22), ("ROLLOVER", 22, 24))
DEFAULT_VPP = {"XAUUSD": 100.0, "GOLD": 100.0, "XAGUSD": 5000.0, "DE40": 1.0, "GER40": 1.0, "BTCUSD": 1.0, "ETHUSD": 1.0}


def session_utc(epoch_s: int) -> str:
    hour = (int(epoch_s) % 86400) / 3600.0
    for name, start, end in SESSIONS:
        if start <= hour < end:
            return name
    return "UNKNOWN"


def parse_magic_map(raw: str | None) -> dict[int, str]:
    mapping: dict[int, str] = {}
    if not raw:
        return mapping
    for part in raw.split(","):
        item = part.strip()
        if not item or "=" not in item:
            continue
        k, v = item.split("=", 1)
        if k.strip().isdigit() and v.strip():
            mapping[int(k.strip())] = v.strip()
    return mapping


def _parse_iso_epoch(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        cleaned = raw.strip().replace("Z", "+00:00")
        parsed = dt.datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return int(parsed.timestamp())
    except ValueError:
        return None


def _safe_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        try:
            fval = float(text)
            return int(fval) if math.isfinite(fval) and fval.is_integer() else None
        except ValueError:
            return None


def _safe_float(raw: Any) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def parse_mt5_account_file_with_quality(path: Path) -> tuple[int, str, list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    """Parse ``ABXIC_TRADE_ACCOUNT_V1.txt`` with row-level malformed-data counters."""
    lines = [line for line in path.read_text(encoding="utf-8", errors="replace").replace("\r", "").split("\n") if line]
    if len(lines) < 5:
        raise ValueError(f"Account file {path} has fewer than 5 lines")
    raw_offset = _safe_int(lines[3])
    broker_offset_s = int(round(raw_offset / 1800.0)) * 1800 if raw_offset is not None else 0
    rows = [line.split("\t") for line in lines[4:]]
    kv = {row[0]: row[1] for row in rows if len(row) == 2}
    runner_magic = _safe_int(kv.get("MAGIC")) or 0
    currency = (kv.get("CURRENCY") or "USD").strip().upper()
    deals: list[dict[str, Any]] = []
    positions: list[dict[str, Any]] = []
    quality = {"skipped_deal_rows": 0, "skipped_pos_rows": 0, "inout_reversal_deals": 0}
    for row in rows:
        if row[0] == "DEAL" and len(row) == 15:
            ticket = _safe_int(row[1])
            ts = _safe_int(row[2])
            dtype = _safe_int(row[4])
            entry = _safe_int(row[5])
            vol = _safe_float(row[6])
            price = _safe_float(row[7])
            profit = _safe_float(row[8])
            comm = _safe_float(row[9])
            swap = _safe_float(row[10])
            fee = _safe_float(row[11])
            magic = _safe_int(row[12])
            order = _safe_int(row[14])
            if None in (ticket, ts, dtype, entry, vol, price, profit, comm, swap, fee, magic, order):
                quality["skipped_deal_rows"] += 1
                continue
            if entry == 2:
                quality["inout_reversal_deals"] += 1
            deals.append({
                "ticket": ticket,
                "t": ts - broker_offset_s,
                "sym": row[3].strip(),
                "type": dtype,
                "entry": entry,
                "vol": vol,
                "price": price,
                "profit": profit,
                "comm": comm,
                "swap": swap,
                "fee": fee,
                "magic": magic,
                "pos": str(row[13]),
                "order": order,
            })
        elif row[0] == "POS" and len(row) == 12:
            ticket = _safe_int(row[1])
            vol = _safe_float(row[4])
            price = _safe_float(row[5])
            sl = _safe_float(row[6])
            tp = _safe_float(row[7])
            profit = _safe_float(row[8])
            magic = _safe_int(row[9])
            ts = _safe_int(row[10])
            if None in (ticket, vol, price, sl, tp, profit, magic, ts):
                quality["skipped_pos_rows"] += 1
                continue
            positions.append({
                "ticket": ticket,
                "sym": row[2].strip(),
                "side": "buy" if row[3] == "0" else "sell",
                "vol": vol,
                "price": price,
                "sl": sl,
                "tp": tp,
                "profit": profit,
                "magic": magic,
                "t": ts - broker_offset_s,
                "pos": str(row[11]),
            })
    return runner_magic, currency, deals, positions, quality


def parse_mt5_account_file(path: Path) -> tuple[int, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse ``ABXIC_TRADE_ACCOUNT_V1.txt`` -> ``(runner_magic, currency, deals, open_positions)``."""
    runner_magic, currency, deals, positions, _ = parse_mt5_account_file_with_quality(path)
    return runner_magic, currency, deals, positions


def load_orders_jsonl(path: Path | None) -> tuple[dict[str, dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return ``(requests, req_by_deal, req_by_order, ack_by_id)`` from ``orders.jsonl``."""
    requests, req_by_deal, req_by_order, ack_by_id, _ = load_orders_jsonl_with_quality(path)
    return requests, req_by_deal, req_by_order, ack_by_id


def load_orders_jsonl_with_quality(
    path: Path | None,
) -> tuple[dict[str, dict[str, Any]], dict[int, dict[str, Any]], dict[int, dict[str, Any]], dict[str, dict[str, Any]], int]:
    requests: dict[str, dict[str, Any]] = {}
    acks: list[dict[str, Any]] = []
    skipped_lines = 0
    if path is None or not path.exists():
        return requests, {}, {}, {}, 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            skipped_lines += 1
            continue
        if not isinstance(event, dict):
            skipped_lines += 1
            continue
        kind = event.get("kind")
        if kind == "REQUEST" and event.get("request_id"):
            requests[str(event["request_id"])] = event
        elif kind == "ACK" and event.get("status") == "FILLED":
            acks.append(event)
    req_by_deal: dict[int, dict[str, Any]] = {}
    req_by_order: dict[int, dict[str, Any]] = {}
    ack_by_id: dict[str, dict[str, Any]] = {}
    for ack in acks:
        req = requests.get(str(ack.get("request_id"))) or {}
        deal_id = _safe_int(ack.get("deal"))
        order_id = _safe_int(ack.get("order"))
        if deal_id:
            req_by_deal[deal_id] = req
            ack_by_id[str(deal_id)] = ack
        if order_id:
            req_by_order[order_id] = req
            ack_by_id[str(order_id)] = ack
    return requests, req_by_deal, req_by_order, ack_by_id, skipped_lines


def _requested_price(req: dict[str, Any] | None) -> float | None:
    if not req:
        return None
    for key in ("price", "requested_price", "ros_plan_entry"):
        raw = req.get(key)
        if raw is not None:
            try:
                val = float(raw)
                if math.isfinite(val) and val > 0:
                    return val
            except (TypeError, ValueError):
                continue
    return None


def _strategy_label(magic: int, runner_magic: int, req: dict[str, Any] | None, magic_map: dict[int, str]) -> str:
    if magic in magic_map:
        return magic_map[magic]
    if magic == runner_magic or req is not None:
        if req is None:
            return "RUNNER_UNMATCHED"
        if req.get("rc_strategy_id"):
            return str(req["rc_strategy_id"])
        if req.get("source") == "research_os":
            return "research_os_main"
        return "MACROSS_M1"
    if magic == 0:
        return "MANUAL_MAGIC0"
    return f"MAGIC_{magic}"


def build_trades(
    *,
    runner_magic: int,
    deals: list[dict[str, Any]],
    open_positions: list[dict[str, Any]],
    orders_path: Path | None = None,
    magic_map: dict[int, str] | None = None,
    usd_per_ccy: float = 1.0,
) -> list[dict[str, Any]]:
    """Reconstruct closed & open trades with net USD, R-multiple, and slippage metrics."""
    labels = magic_map or {}
    _, req_by_deal, req_by_order, ack_by_id = load_orders_jsonl(orders_path)
    grouped: dict[str, list[dict[str, Any]]] = collections.OrderedDict()
    for deal in sorted(deals, key=lambda d: (d["t"], d["ticket"])):
        if deal["type"] not in (0, 1):
            continue
        grouped.setdefault(deal["pos"], []).append(deal)

    open_ids = {pos["pos"] for pos in open_positions}
    trades: list[dict[str, Any]] = []
    for pid, rows in grouped.items():
        ins = [d for d in rows if d["entry"] == 0]
        outs = [d for d in rows if d["entry"] in (1, 2, 3)]
        if not ins and outs and pid in ack_by_id:
            ack = ack_by_id[pid]
            first_out = outs[0]
            ts_ack = _parse_iso_epoch(ack.get("ts_utc")) or first_out["t"]
            ins = [{
                "ticket": int(ack.get("deal") or 0),
                "t": ts_ack,
                "sym": first_out["sym"],
                "type": 1 - first_out["type"],
                "entry": 0,
                "vol": sum(d["vol"] for d in outs),
                "price": float(ack.get("price") or 0.0),
                "profit": 0.0,
                "comm": 0.0,
                "swap": 0.0,
                "fee": 0.0,
                "magic": first_out["magic"],
                "pos": pid,
                "order": int(ack.get("order") or 0),
            }]
            rows = ins + rows
        if not ins:
            continue

        vin = sum(d["vol"] for d in ins)
        vout = sum(d["vol"] for d in outs)
        if vin <= 0:
            continue
        side_sign = 1 if ins[0]["type"] == 0 else -1
        entry = sum(d["price"] * d["vol"] for d in ins) / vin
        req = None
        for d in ins:
            req = req_by_deal.get(d["ticket"]) or req_by_order.get(d["order"]) or req

        magic = ins[0]["magic"]
        strategy = _strategy_label(magic, runner_magic, req, labels)
        gross_ccy = sum(d["profit"] for d in rows)
        costs_ccy = sum(d["comm"] + d["swap"] + d["fee"] for d in rows)
        net_usd = (gross_ccy + costs_ccy) * usd_per_ccy
        gross_usd = gross_ccy * usd_per_ccy
        costs_usd = costs_ccy * usd_per_ccy

        sl = float(req["stop_loss"]) if req and req.get("stop_loss") else None
        tp = float(req["take_profit"]) if req and req.get("take_profit") else None
        req_price = _requested_price(req)
        # Positive slippage = WORSE fill than requested (paid more on buy, sold lower on sell).
        entry_slippage = (entry - req_price) * side_sign if req_price is not None and entry > 0 else None
        entry_slippage_r = (entry_slippage / abs(entry - sl)) if (entry_slippage is not None and sl is not None and abs(entry - sl) > 0) else None

        closed = vout >= vin - 1e-9 and pid not in open_ids
        trade: dict[str, Any] = {
            "pos": pid,
            "magic": magic,
            "strategy": strategy,
            "symbol": ins[0]["sym"],
            "side": "buy" if side_sign == 1 else "sell",
            "session": session_utc(ins[0]["t"]),
            "t_entry": ins[0]["t"],
            "volume": round(vin, 6),
            "entry": round(entry, 6),
            "requested_entry": round(req_price, 6) if req_price is not None else None,
            "entry_slippage": round(entry_slippage, 6) if entry_slippage is not None else None,
            "entry_slippage_r": round(entry_slippage_r, 4) if entry_slippage_r is not None else None,
            "stop_loss": sl,
            "take_profit": tp,
            "closed": closed,
            "gross_usd": round(gross_usd, 4),
            "costs_usd": round(costs_usd, 4),
            "net_usd": round(net_usd, 4),
            "r_multiple": None,
            "sl_slippage": None,
            "sl_slippage_r": None,
            "exit_kind": None,
        }
        if closed and vout > 0:
            exit_price = sum(d["price"] * d["vol"] for d in outs) / vout
            move = (exit_price - entry) * side_sign
            gross_out_usd = sum(d["profit"] for d in outs) * usd_per_ccy
            vpp = (
                gross_out_usd / (vin * move)
                if abs(move) > 2e-5 * abs(entry) and gross_out_usd != 0
                else DEFAULT_VPP.get(trade["symbol"].upper(), 1.0)
            )
            trade["exit"] = round(exit_price, 6)
            trade["t_exit"] = outs[-1]["t"]
            if sl is not None and abs(entry - sl) > 0:
                dist = abs(entry - sl)
                risk_usd = dist * vin * abs(vpp)
                trade["r_multiple"] = round(net_usd / risk_usd, 4) if risk_usd > 0 else None
                if abs(exit_price - sl) <= 0.35 * dist and (exit_price - entry) * side_sign < 0:
                    trade["exit_kind"] = "SL"
                    sl_slip = (sl - exit_price) * side_sign
                    trade["sl_slippage"] = round(sl_slip, 6)
                    trade["sl_slippage_r"] = round(sl_slip / dist, 4)
                elif tp is not None and abs(exit_price - tp) <= 0.20 * dist:
                    trade["exit_kind"] = "TP"
                else:
                    trade["exit_kind"] = "OTHER"
        trades.append(trade)
    return trades


def summarize_group(trades: list[dict[str, Any]], *, min_trades_for_verdict: int = 15) -> dict[str, Any]:
    closed = sorted((t for t in trades if t.get("closed")), key=lambda x: x.get("t_exit", x.get("t_entry", 0)))
    n = len(closed)
    net_list = [float(t["net_usd"]) for t in closed]
    gross_wins = sum(x for x in net_list if x > 0)
    gross_losses = -sum(x for x in net_list if x < 0)
    costs_usd = sum(float(t.get("costs_usd", 0.0)) for t in closed)

    r_vals = [float(t["r_multiple"]) for t in closed if t.get("r_multiple") is not None]
    r_pos = sum(r for r in r_vals if r > 0)
    r_neg = -sum(r for r in r_vals if r < 0)

    eq_usd = peak_usd = dd_usd = 0.0
    for val in net_list:
        eq_usd += val
        peak_usd = max(peak_usd, eq_usd)
        dd_usd = max(dd_usd, peak_usd - eq_usd)

    eq_r = peak_r = dd_r = 0.0
    for r in r_vals:
        eq_r += r
        peak_r = max(peak_r, eq_r)
        dd_r = max(dd_r, peak_r - eq_r)

    entry_slips_r = [float(t["entry_slippage_r"]) for t in closed if t.get("entry_slippage_r") is not None]
    sl_slips_r = [float(t["sl_slippage_r"]) for t in closed if t.get("sl_slippage_r") is not None]

    total_usd = sum(net_list)
    avg_r = (sum(r_vals) / len(r_vals)) if r_vals else None
    pf_usd = (gross_wins / gross_losses) if gross_losses > 0 else (None if not net_list else float("inf"))
    pf_r = (r_pos / r_neg) if r_neg > 0 else (None if not r_vals else float("inf"))

    if n < min_trades_for_verdict:
        verdict = "LOW_SAMPLE"
    elif (avg_r is not None and avg_r < 0) or total_usd < 0:
        verdict = "BLEED"
    else:
        verdict = "PROFITABLE"

    return {
        "trades": n,
        "wins": sum(1 for x in net_list if x > 0),
        "win_rate": round(sum(1 for x in net_list if x > 0) / n, 4) if n else None,
        "net_usd": round(total_usd, 2),
        "costs_usd": round(costs_usd, 2),
        "cost_drag_pct_of_gross_wins": round(abs(costs_usd) / gross_wins * 100.0, 2) if gross_wins > 0 else None,
        "pf_usd": round(pf_usd, 3) if pf_usd is not None and math.isfinite(pf_usd) else ("inf" if pf_usd == float("inf") else None),
        "max_dd_usd": round(dd_usd, 2),
        "graded_r": len(r_vals),
        "total_r": round(sum(r_vals), 3) if r_vals else None,
        "avg_r": round(avg_r, 4) if avg_r is not None else None,
        "pf_r": round(pf_r, 3) if pf_r is not None and math.isfinite(pf_r) else ("inf" if pf_r == float("inf") else None),
        "max_dd_r": round(dd_r, 3) if r_vals else None,
        "avg_entry_slippage_r": round(sum(entry_slips_r) / len(entry_slips_r), 4) if entry_slips_r else None,
        "avg_sl_slippage_r": round(sum(sl_slips_r) / len(sl_slips_r), 4) if sl_slips_r else None,
        "verdict": verdict,
    }


def analyze_open_exposure(open_positions: list[dict[str, Any]], magic_map: dict[int, str] | None = None) -> dict[str, Any]:
    """Summarize open multi-magic overlap, missing stop-losses, and signed bucket counts."""
    labels = magic_map or {}
    missing_sl: list[dict[str, Any]] = []
    by_magic: dict[str, int] = collections.Counter()
    gross_legs: dict[str, float] = collections.defaultdict(float)
    net_legs: dict[str, float] = collections.defaultdict(float)
    unknown_symbols: list[str] = []

    for pos in open_positions:
        magic = int(pos.get("magic", 0))
        by_magic[labels.get(magic, f"MAGIC_{magic}")] += 1
        sl = float(pos.get("sl") or 0.0)
        if sl <= 0:
            missing_sl.append({"pos": pos.get("pos"), "symbol": pos.get("sym"), "side": pos.get("side"), "magic": magic, "vol": pos.get("vol")})
        try:
            legs = decompose_symbol(str(pos.get("sym", "")), str(pos.get("side", "buy")))
            vol = float(pos.get("vol", 0.0))
            for bucket, sign in legs:
                gross_legs[bucket] += abs(vol * sign)
                net_legs[bucket] += vol * sign
        except UnknownInstrumentError:
            unknown_symbols.append(str(pos.get("sym", "")))

    return {
        "open_count": len(open_positions),
        "positions_by_magic": dict(sorted(by_magic.items())),
        "missing_stop_loss_count": len(missing_sl),
        "missing_stop_loss_positions": missing_sl,
        "lot_exposure_by_bucket": {
            bucket: {"gross_lots": round(gross_legs[bucket], 4), "net_lots": round(net_legs[bucket], 4)}
            for bucket in sorted(gross_legs)
        },
        "unknown_symbols": sorted(set(unknown_symbols)),
    }


def build_report(
    trades: list[dict[str, Any]],
    open_positions: list[dict[str, Any]],
    *,
    currency: str = "USD",
    magic_map: dict[int, str] | None = None,
    min_trades_for_verdict: int = 15,
    data_quality: dict[str, int] | None = None,
) -> dict[str, Any]:
    def _group_by(field: str) -> dict[str, dict[str, Any]]:
        buckets: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        for trade in trades:
            buckets[str(trade.get(field) or "UNKNOWN")].append(trade)
        return {
            key: summarize_group(rows, min_trades_for_verdict=min_trades_for_verdict)
            for key, rows in sorted(buckets.items(), key=lambda kv: sum(t["net_usd"] for t in kv[1] if t.get("closed")))
        }

    return {
        "schema": "abutron.fx_scoreboard.v1",
        "read_only": True,
        "external_order_sent": False,
        "source_currency": currency,
        "min_trades_for_verdict": min_trades_for_verdict,
        "data_quality": data_quality or {
            "skipped_deal_rows": 0,
            "skipped_pos_rows": 0,
            "skipped_order_lines": 0,
            "inout_reversal_deals": 0,
        },
        "overall": summarize_group(trades, min_trades_for_verdict=min_trades_for_verdict),
        "by_strategy": _group_by("strategy"),
        "by_symbol": _group_by("symbol"),
        "by_session_utc": _group_by("session"),
        "open_exposure": analyze_open_exposure(open_positions, magic_map=magic_map),
    }


def render_markdown(report: dict[str, Any]) -> str:
    ov = report["overall"]
    dq = report.get("data_quality") or {}
    dq_line = ""
    if any(dq.get(k, 0) > 0 for k in ("skipped_deal_rows", "skipped_pos_rows", "skipped_order_lines", "inout_reversal_deals")):
        dq_line = (
            f"- **Data quality warnings:** skipped_deals={dq.get('skipped_deal_rows', 0)}, "
            f"skipped_positions={dq.get('skipped_pos_rows', 0)}, skipped_orders={dq.get('skipped_order_lines', 0)}, "
            f"inout_reversals={dq.get('inout_reversal_deals', 0)}"
        )
    lines = [
        "# Abutron FX Scoreboard (Read-Only)",
        "",
        f"- **Closed trades:** {ov['trades']} (graded in R: {ov['graded_r']}) · **Win rate:** {ov['win_rate']} · **Net USD:** {ov['net_usd']:+.2f} · **Costs USD:** {ov['costs_usd']:+.2f} · **Max DD USD:** {ov['max_dd_usd']:.2f}",
        f"- **Expectancy (avg R):** {ov['avg_r']} · **PF (USD / R):** {ov['pf_usd']} / {ov['pf_r']} · **Avg entry slip (R):** {ov['avg_entry_slippage_r']} · **Avg SL slip (R):** {ov['avg_sl_slippage_r']}",
        f"- **Open positions:** {report['open_exposure']['open_count']} · **Missing SL:** {report['open_exposure']['missing_stop_loss_count']}",
        *([dq_line] if dq_line else []),
        "",
    ]
    for title, key in (("By Strategy / Magic", "by_strategy"), ("By Symbol", "by_symbol"), ("By Session (UTC)", "by_session_utc")):
        lines.append(f"## {title}")
        lines.append("| Key | Trades | Win % | Net USD | Costs USD | Avg R | PF (R) | Max DD R | Entry Slip R | Verdict |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for label, row in report[key].items():
            wr = f"{row['win_rate'] * 100:.1f}%" if row["win_rate"] is not None else "-"
            lines.append(
                f"| `{label}` | {row['trades']} | {wr} | {row['net_usd']:+.2f} | {row['costs_usd']:+.2f} | "
                f"{row['avg_r'] if row['avg_r'] is not None else '-'} | {row['pf_r'] if row['pf_r'] is not None else '-'} | "
                f"{row['max_dd_r'] if row['max_dd_r'] is not None else '-'} | "
                f"{row['avg_entry_slippage_r'] if row['avg_entry_slippage_r'] is not None else '-'} | **{row['verdict']}** |"
            )
        lines.append("")
    buckets = report["open_exposure"]["lot_exposure_by_bucket"]
    if buckets:
        lines.append("## Open Lot Exposure by Risk Bucket")
        lines.append("| Bucket | Gross Lots | Net Lots |")
        lines.append("|---|---:|---:|")
        for bucket, vals in buckets.items():
            lines.append(f"| `{bucket}` | {vals['gross_lots']:.4f} | {vals['net_lots']:+.4f} |")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only FX account scoreboard and bleed-finder.")
    parser.add_argument("--account-file", type=Path, required=True, help="Path to ABXIC_TRADE_ACCOUNT_V1.txt TSV snapshot")
    parser.add_argument("--orders-jsonl", type=Path, default=None, help="Optional runner orders.jsonl for strategy/SL/slippage join")
    parser.add_argument("--magic-map", type=str, default="", help="Optional comma-separated magic=LABEL pairs")
    parser.add_argument("--usd-per-ccy", type=float, default=1.0, help="Account-currency to USD factor (e.g. 0.01 for USC cent accounts)")
    parser.add_argument("--min-trades", type=int, default=15, help="Minimum closed trades before labeling BLEED/PROFITABLE")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to write machine-readable JSON report")
    args = parser.parse_args(argv)

    if not math.isfinite(args.usd_per_ccy) or args.usd_per_ccy <= 0:
        raise SystemExit("--usd-per-ccy must be a positive finite number")

    magic_map = parse_magic_map(args.magic_map)
    runner_magic, currency, deals, open_positions, quality = parse_mt5_account_file_with_quality(args.account_file)
    _, _, _, _, skipped_orders = load_orders_jsonl_with_quality(args.orders_jsonl)
    quality["skipped_order_lines"] = skipped_orders
    trades = build_trades(
        runner_magic=runner_magic,
        deals=deals,
        open_positions=open_positions,
        orders_path=args.orders_jsonl,
        magic_map=magic_map,
        usd_per_ccy=args.usd_per_ccy,
    )
    report = build_report(
        trades,
        open_positions,
        currency=currency,
        magic_map=magic_map,
        min_trades_for_verdict=args.min_trades,
        data_quality=quality,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
