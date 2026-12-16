#!/usr/bin/env python3
"""Fail-closed CLI risk gate bridging ``abutron_risk_core`` to MT5 EA snapshots.

Supports both ``demo`` (default) and explicitly unlocked ``live`` evaluation.
Live evaluation requires ALL four gates simultaneously — never an environment variable:
  1. Explicit ``--allow-live`` CLI flag.
  2. Signed manifest with ``scope.environment == "live"``,
     ``scope.tier in ("live_standard", "live_cent")``, and pinned ``connection_ids``.
  3. ``--live-allow-file`` existing on disk and containing the exact snapshot ``connection_id``.
  4. No kill file present (``--kill-file`` or sibling ``ROS_KILL`` / ``JM_ROS_KILL``).

Counts ALL magics' open positions, converts non-USD accounts fail-closed (no ``1.0``
fallback), and enforces floor-free stop-/volatility-capped sizing.
Exit codes: ``0`` = ALLOW, ``2`` = DENY.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from abutron_risk_core import (  # noqa: E402
    ERROR_CODE,
    AccountRiskState,
    FxConversionError,
    OpenPositionRisk,
    OrderIntent,
    SafetyLimitSubCode,
    SignedRiskPolicyManifest,
    compute_safe_lot_size,
    evaluate_order_intent,
    fail_closed_usd_per_ccy,
)
from scripts.fx_scoreboard import parse_mt5_account_file  # noqa: E402


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


def _parse_account_header(path: Path) -> tuple[str, datetime | None, dict[str, str], dict[str, dict[str, float]]]:
    lines = [ln for ln in path.read_text(encoding="utf-8", errors="replace").replace("\r", "").split("\n") if ln]
    if len(lines) < 5:
        raise ValueError(f"Account snapshot {path} has fewer than 5 lines")
    cid = lines[1].strip()
    snapshot_at = _parse_iso_utc(lines[2])
    kv: dict[str, str] = {}
    specs: dict[str, dict[str, float]] = {}
    for line in lines[4:]:
        row = line.split("\t")
        if len(row) == 2:
            kv[row[0].strip()] = row[1].strip()
        elif row[0] == "SPEC" and len(row) >= 11:
            try:
                specs[row[1].strip().upper()] = {
                    "contract_size": float(row[5]),
                    "volume_min": float(row[8]),
                    "volume_step": float(row[9]),
                    "volume_max": float(row[10]),
                }
            except ValueError:
                continue
    return cid, snapshot_at, kv, specs


def _load_fx_quote(fx_quotes_path: Path | None, pair: str) -> tuple[float | None, float | None, datetime | None]:
    if fx_quotes_path is None or not fx_quotes_path.exists():
        return None, None, None
    try:
        quote_at = datetime.fromtimestamp(fx_quotes_path.stat().st_mtime, tz=timezone.utc)
        for line in fx_quotes_path.read_text(encoding="utf-8", errors="replace").splitlines():
            row = line.split("\t")
            if len(row) >= 5 and row[0].strip().upper() == pair.upper():
                bid, ask = float(row[3]), float(row[4])
                return bid, ask, quote_at
    except (OSError, ValueError):
        return None, None, None
    return None, None, None


def _allow_file_contains(allow_file: Path | None, cid: str) -> bool:
    if allow_file is None or not allow_file.is_file() or not cid:
        return False
    try:
        entries = {
            line.split("#", 1)[0].strip()
            for line in allow_file.read_text(encoding="utf-8", errors="replace").splitlines()
        }
    except OSError:
        return False
    entries.discard("")
    return cid in entries


def _active_kill_file(account_file: Path, explicit_kill_files: list[Path] | None) -> Path | None:
    candidates = list(explicit_kill_files or [])
    candidates.extend([account_file.parent / "ROS_KILL", account_file.parent / "JM_ROS_KILL"])
    for path in candidates:
        if path.exists():
            return path
    return None


def _deny_payload(
    sub_code: SafetyLimitSubCode,
    reason: str,
    *,
    evaluated_at: datetime,
    environment: str = "demo",
    live_routing_locked: bool = True,
) -> dict[str, Any]:
    return {
        "schema": "abutron.fx_risk_gate.v1",
        "allowed": False,
        "decision": "DENY",
        "error_code": ERROR_CODE,
        "sub_code": sub_code.value,
        "reason": reason,
        "environment": environment,
        "recommended_volume_lots": 0.0,
        "external_order_sent": False,
        "live_routing_locked": live_routing_locked,
        "evaluated_at": evaluated_at.isoformat(),
    }


def evaluate_snapshot_gate(
    *,
    signed_manifest: SignedRiskPolicyManifest,
    trusted_public_keys: dict[str, bytes],
    account_file: Path,
    candidate: dict[str, Any],
    fx_quotes_path: Path | None = None,
    min_policy_seq: int = 0,
    allow_live: bool = False,
    live_allow_file: Path | None = None,
    kill_files: list[Path] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    evaluated_at = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
    scope = signed_manifest.manifest.scope
    cand_env = str(candidate.get("environment", "demo")).strip().lower()
    if cand_env not in ("demo", "live"):
        return _deny_payload(
            SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            f"Unsupported candidate environment {cand_env!r}",
            evaluated_at=evaluated_at,
            live_routing_locked=not allow_live,
        )
    wants_live = scope.environment == "live" or cand_env == "live"
    effective_env: Literal["demo", "live"] = "live" if wants_live else "demo"
    live_locked = not (allow_live and wants_live)

    # Check kill files first (applies to both demo and live).
    hit_kill = _active_kill_file(account_file, kill_files)
    if hit_kill is not None:
        return _deny_payload(
            SafetyLimitSubCode.ERR_KILL_SWITCH_ACTIVE,
            f"Kill switch file present: {hit_kill.name}",
            evaluated_at=evaluated_at,
            environment=effective_env,
            live_routing_locked=live_locked,
        )

    cid, snapshot_at, kv, parsed_specs = _parse_account_header(account_file)

    # Explicit 4-key live gate: flag + live manifest scope/tier/pinned CID + allow file + matching env.
    if wants_live:
        if not allow_live:
            return _deny_payload(
                SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED,
                "Live evaluation requires explicit --allow-live flag",
                evaluated_at=evaluated_at,
                environment="live",
                live_routing_locked=True,
            )
        if cand_env != "live" or scope.environment != "live":
            return _deny_payload(
                SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH,
                f"Live environment mismatch: candidate={cand_env!r}, manifest={scope.environment!r}",
                evaluated_at=evaluated_at,
                environment="live",
                live_routing_locked=False,
            )
        if scope.tier not in ("live_standard", "live_cent") or not scope.connection_ids or cid not in scope.connection_ids:
            return _deny_payload(
                SafetyLimitSubCode.ERR_POLICY_SCOPE_MISMATCH,
                "Live manifest must specify live_standard/live_cent tier and explicitly pin this account's connection_id",
                evaluated_at=evaluated_at,
                environment="live",
                live_routing_locked=False,
            )
        if not _allow_file_contains(live_allow_file, cid):
            return _deny_payload(
                SafetyLimitSubCode.ERR_LIVE_ROUTING_LOCKED,
                "Live allow file is missing or does not contain this account's connection_id",
                evaluated_at=evaluated_at,
                environment="live",
                live_routing_locked=True,
            )

    _, currency, _, open_positions = parse_mt5_account_file(account_file)
    if snapshot_at is None:
        return _deny_payload(
            SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
            "Account snapshot timestamp is missing/unparseable",
            evaluated_at=evaluated_at,
            environment=effective_env,
            live_routing_locked=live_locked,
        )

    # FX conversion strictly fail-closed (no 1.0 fallback for non-USD accounts).
    fx_at: datetime | None = None
    if currency == "USD":
        usd_per_ccy = 1.0
    elif currency == "USC":
        usd_per_ccy = 0.01
        fx_at = snapshot_at
    else:
        pair = f"{currency}USD" if currency in ("EUR", "GBP", "AUD", "NZD") else f"USD{currency}"
        bid, ask, fx_at = _load_fx_quote(fx_quotes_path, pair)
        age = (evaluated_at - fx_at).total_seconds() if fx_at is not None else None
        try:
            usd_per_ccy = fail_closed_usd_per_ccy(
                currency,
                bid=bid,
                ask=ask,
                quote_age_seconds=age,
                max_age_seconds=float(signed_manifest.manifest.volatility_scaling.stale_feed_max_seconds),
            )
        except FxConversionError as exc:
            return _deny_payload(
                exc.sub_code,
                exc.message,
                evaluated_at=evaluated_at,
                environment=effective_env,
                live_routing_locked=live_locked,
            )

    try:
        equity_ccy = float(kv["EQUITY"])
        day_start_ccy = float(kv.get("DAY_START_EQUITY", kv["EQUITY"]))
        hwm_ccy = float(kv.get("HIGH_WATER_MARK", kv["EQUITY"]))
    except (KeyError, ValueError) as exc:
        return _deny_payload(
            SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
            f"Missing/invalid equity header field: {exc}",
            evaluated_at=evaluated_at,
            environment=effective_env,
            live_routing_locked=live_locked,
        )
    if not all(math.isfinite(v) and v > 0 for v in (equity_ccy, day_start_ccy, hwm_ccy)):
        return _deny_payload(
            SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
            "Equity, day_start_equity, and HWM must be positive and finite",
            evaluated_at=evaluated_at,
            environment=effective_env,
            live_routing_locked=live_locked,
        )

    equity_usd = equity_ccy * usd_per_ccy
    day_start_usd = day_start_ccy * usd_per_ccy
    hwm_usd = hwm_ccy * usd_per_ccy
    symbol_specs: dict[str, dict[str, float]] = {k: dict(v) for k, v in parsed_specs.items()}
    for k, v in (candidate.get("symbol_specs") or {}).items():
        uk = k.upper()
        symbol_specs[uk] = {**symbol_specs.get(uk, {}), **v}

    # Include EVERY open position across ALL magics (no ignore-magic blind spots).
    open_risk_models: list[OpenPositionRisk] = []
    existing_open_risk_usd = 0.0
    for pos in open_positions:
        sym = str(pos["sym"]).upper()
        spec = symbol_specs.get(sym)
        sl = float(pos.get("sl") or 0.0)
        entry = float(pos.get("price") or 0.0)
        vol = float(pos.get("vol") or 0.0)
        if sl <= 0 or spec is None or spec.get("tick_size", 0) <= 0 or spec.get("tick_value_loss_usd", 0) <= 0:
            return _deny_payload(
                SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
                f"Open position {pos.get('pos')} ({sym}, magic={pos.get('magic')}) lacks verified SL or USD tick spec",
                evaluated_at=evaluated_at,
                environment=effective_env,
                live_routing_locked=live_locked,
            )
        stop_risk_usd = (abs(entry - sl) / spec["tick_size"]) * spec["tick_value_loss_usd"] * vol
        notional_per_lot = float(spec.get("notional_per_lot_usd") or 0.0)
        pos_vol = spec.get("p90_daily_vol")
        if notional_per_lot <= 0 or not pos_vol:
            return _deny_payload(
                SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
                f"Open position {sym} lacks notional_per_lot_usd or p90_daily_vol",
                evaluated_at=evaluated_at,
                environment=effective_env,
                live_routing_locked=live_locked,
            )
        existing_open_risk_usd += stop_risk_usd
        open_risk_models.append(
            OpenPositionRisk(
                symbol=sym,
                side=str(pos["side"]),  # type: ignore[arg-type]
                volume_lots=vol,
                notional_usd=notional_per_lot * vol,
                stop_risk_usd=stop_risk_usd,
                p90_daily_vol=float(pos_vol),
                magic=int(pos["magic"]),
            )
        )

    sym_req = str(candidate["symbol"]).upper()
    req_spec = candidate.get("order_spec") or symbol_specs.get(sym_req)
    if not req_spec:
        return _deny_payload(
            SafetyLimitSubCode.ERR_MISSING_REQUIRED_INPUT,
            f"Missing order_spec for {sym_req}",
            evaluated_at=evaluated_at,
            environment=effective_env,
            live_routing_locked=live_locked,
        )

    limits = signed_manifest.manifest.account_limits
    remaining_open_risk = (equity_usd * limits.max_aggregate_open_risk_pct / 100.0) - existing_open_risk_usd
    sizing = compute_safe_lot_size(
        equity_usd=equity_usd,
        entry_price=float(candidate["entry_price"]),
        stop_price=float(candidate["stop_price"]),
        tick_size=float(req_spec["tick_size"]),
        tick_value_loss_usd=float(req_spec["tick_value_loss_usd"]),
        volume_min=float(req_spec["volume_min"]),
        volume_step=float(req_spec["volume_step"]),
        volume_max=float(req_spec["volume_max"]),
        limits=limits,
        remaining_open_risk_usd=remaining_open_risk,
        notional_per_lot_usd=float(req_spec["notional_per_lot_usd"]),
        p90_daily_vol=float(candidate["p90_daily_vol"]) if candidate.get("p90_daily_vol") is not None else None,
        max_notional_x_p90_vol_pct=signed_manifest.manifest.volatility_scaling.max_notional_x_p90_vol_pct,
    )
    if not sizing.allowed:
        req_eq = (
            round(sizing.buffered_order_risk_usd / (limits.max_risk_per_trade_pct / 100.0), 2)
            if sizing.buffered_order_risk_usd > 0 and limits.max_risk_per_trade_pct > 0
            else None
        )
        return {
            **_deny_payload(
                sizing.sub_code or SafetyLimitSubCode.ERR_INVALID_ORDER_INTENT,
                sizing.reason,
                evaluated_at=evaluated_at,
                environment=effective_env,
                live_routing_locked=live_locked,
            ),
            "required_equity_usd_for_min_lot": req_eq,
            "sizing": sizing.model_dump(mode="json"),
        }

    vol = sizing.volume_lots
    stop_dist = abs(float(candidate["entry_price"]) - float(candidate["stop_price"]))
    raw_stop_risk_usd = (stop_dist / float(req_spec["tick_size"])) * float(req_spec["tick_value_loss_usd"]) * vol
    intent = OrderIntent(
        client_order_id=str(candidate["client_order_id"]),
        connection_id=str(candidate.get("connection_id") or cid),
        broker=str(candidate["broker"]),
        environment=effective_env,
        symbol=str(candidate["symbol"]),
        side=str(candidate["side"]).lower(),  # type: ignore[arg-type]
        volume_lots=vol,
        volume_min_lots=float(req_spec["volume_min"]),
        notional_usd=float(req_spec["notional_per_lot_usd"]) * vol,
        stop_loss_risk_usd=raw_stop_risk_usd,
        stop_distance=stop_dist,
        spread=float(candidate["spread"]) if candidate.get("spread") is not None else None,
        p90_daily_vol=float(candidate["p90_daily_vol"]) if candidate.get("p90_daily_vol") is not None else None,
        quote_at=_parse_iso_utc(candidate.get("quote_at")),
        vol_at=_parse_iso_utc(candidate.get("vol_at")),
    )
    state = AccountRiskState(
        connection_id=cid,
        broker=str(candidate["broker"]),
        environment=effective_env,
        account_currency=currency,
        equity_usd=equity_usd,
        day_start_equity_usd=day_start_usd,
        high_water_mark_usd=hwm_usd,
        net_cash_flows_today_usd=float(candidate.get("net_cash_flows_today_usd") or 0.0),
        snapshot_at=snapshot_at,
        account_currency_fx_at=fx_at,
        open_positions=open_risk_models,
        daily_orders_count=int(candidate.get("daily_orders_count") or 0),
        kill_switch_active=bool(candidate.get("kill_switch_active", False)),
        market_open=bool(candidate.get("market_open", True)),
        news_blackout_active=candidate.get("news_blackout_active"),
        news_reason=candidate.get("news_reason"),
    )
    verdict = evaluate_order_intent(
        signed_manifest,
        intent,
        state,
        trusted_public_keys,
        now=evaluated_at,
        min_policy_seq=min_policy_seq,
        allow_live=allow_live and wants_live,
    )
    return {
        "schema": "abutron.fx_risk_gate.v1",
        "allowed": verdict.allowed,
        "decision": verdict.decision,
        "error_code": verdict.error_code,
        "sub_code": verdict.sub_code.value if verdict.sub_code else None,
        "reason": verdict.reason,
        "environment": effective_env,
        "recommended_volume_lots": vol if verdict.allowed else 0.0,
        "sizing": sizing.model_dump(mode="json"),
        "verdict": verdict.model_dump(mode="json"),
        "external_order_sent": False,
        "live_routing_locked": live_locked,
        "evaluated_at": evaluated_at.isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail-closed FX risk gate CLI (exit 0=ALLOW, 2=DENY).")
    parser.add_argument("--manifest", type=Path, required=True, help="SignedRiskPolicyManifest JSON file")
    parser.add_argument("--public-key", type=Path, required=True, help="Trusted Ed25519 public key PEM")
    parser.add_argument("--key-id", type=str, required=True, help="Trusted key_id matching manifest.key_id")
    parser.add_argument("--account-file", type=Path, required=True, help="ABXIC_TRADE_ACCOUNT_V1.txt snapshot")
    parser.add_argument("--candidate", type=Path, required=True, help="Candidate order JSON file")
    parser.add_argument("--fx-quotes", type=Path, default=None, help="Optional FX quotes TSV for non-USD accounts")
    parser.add_argument("--min-policy-seq", type=int, default=0, help="Anti-rollback minimum accepted policy_seq")
    parser.add_argument("--allow-live", action="store_true", help="Explicitly unlock live evaluation (still requires live manifest + allow file + no kill file)")
    parser.add_argument("--live-allow-file", type=Path, default=None, help="Per-broker .allow file containing approved live connection_ids")
    parser.add_argument("--kill-file", type=Path, action="append", default=[], help="Additional kill-switch file path(s) to check")
    parser.add_argument(
        "--mode",
        choices=("enforce", "shadow"),
        default="enforce",
        help="'enforce' exits 2 on DENY; 'shadow' logs WOULD_ALLOW/WOULD_DENY and exits 0 without blocking",
    )
    args = parser.parse_args(argv)

    signed = SignedRiskPolicyManifest.model_validate_json(args.manifest.read_text(encoding="utf-8"))
    candidate = json.loads(args.candidate.read_text(encoding="utf-8"))
    pub_pem = args.public_key.read_bytes()
    result = evaluate_snapshot_gate(
        signed_manifest=signed,
        trusted_public_keys={args.key_id: pub_pem},
        account_file=args.account_file,
        candidate=candidate,
        fx_quotes_path=args.fx_quotes,
        min_policy_seq=args.min_policy_seq,
        allow_live=args.allow_live,
        live_allow_file=args.live_allow_file,
        kill_files=args.kill_file,
    )
    would_block = not result["allowed"]
    result["mode"] = args.mode
    result["enforced"] = args.mode == "enforce"
    result["would_block"] = would_block
    if args.mode == "shadow":
        result["decision"] = "WOULD_DENY" if would_block else "WOULD_ALLOW"
    print(json.dumps(result, indent=2, sort_keys=True))
    if args.mode == "shadow":
        return 0
    return 0 if result["allowed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
