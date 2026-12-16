#!/usr/bin/env python3
"""Offline Ed25519 key generator and manifest signer for ``demo`` and ``live`` FX gates.

Generates signing keys (``0600`` private key file; never printed to stdout) and signs
fail-closed ``RiskPolicyManifest`` payloads for ``demo``, ``live_standard``, or ``live_cent``.
Live manifests strictly require ``live_standard`` or ``live_cent`` tier and explicit pinned
``--connection-id`` values (no wildcard live manifests).
"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from abutron_risk_core import (  # noqa: E402
    RiskPolicyManifest,
    RiskPolicyScope,
    generate_ed25519_keypair,
    sign_manifest,
    tier_account_limits,
    tier_volatility_config,
)


def _write_private_key(path: Path, pem_bytes: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(pem_bytes)


def cmd_keygen(args: argparse.Namespace) -> int:
    priv_pem, pub_pem, key_id = generate_ed25519_keypair()
    _write_private_key(args.private_out, priv_pem)
    args.public_out.parent.mkdir(parents=True, exist_ok=True)
    args.public_out.write_bytes(pub_pem)
    print(f"key_id={key_id} public_key={args.public_out}")
    return 0


def cmd_sign(args: argparse.Namespace) -> int:
    cids = sorted({c.strip() for c in args.connection_id if c.strip()})
    if args.environment == "live":
        if args.tier not in ("live_standard", "live_cent"):
            raise SystemExit("Live manifests require --tier live_standard or live_cent")
        if not cids:
            raise SystemExit("Live manifests require at least one explicit --connection-id")

    limits = tier_account_limits(args.tier)
    if args.max_risk_per_trade_pct is not None:
        if args.max_risk_per_trade_pct > limits.max_risk_per_trade_pct:
            raise SystemExit(
                f"Cannot loosen max_risk_per_trade_pct above {args.tier} ceiling ({limits.max_risk_per_trade_pct}%)"
            )
        limits = limits.model_copy(update={"max_risk_per_trade_pct": args.max_risk_per_trade_pct})
    if args.max_daily_loss_pct is not None:
        if args.max_daily_loss_pct > limits.max_daily_loss_pct:
            raise SystemExit(
                f"Cannot loosen max_daily_loss_pct above {args.tier} ceiling ({limits.max_daily_loss_pct}%)"
            )
        limits = limits.model_copy(update={"max_daily_loss_pct": args.max_daily_loss_pct})

    now = datetime.now(timezone.utc)
    manifest = RiskPolicyManifest(
        policy_version=f"{args.workspace}-{args.tier}-v{args.policy_seq}",
        policy_seq=args.policy_seq,
        issued_at=now,
        expires_at=now + timedelta(hours=args.ttl_hours),
        scope=RiskPolicyScope(
            workspace=args.workspace,
            tier=args.tier,
            environment=args.environment,
            broker_allowlist=args.broker,
            connection_ids=cids,
        ),
        account_limits=limits,
        volatility_scaling=tier_volatility_config(args.tier),
    )
    signed = sign_manifest(manifest, args.private_key.read_bytes())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(signed.model_dump_json(indent=2), encoding="utf-8")
    print(f"signed={args.out} key_id={signed.key_id} policy_version={manifest.policy_version} env={args.environment}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline Ed25519 manifest signer for Abutron FX gates.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_key = sub.add_parser("keygen", help="Generate a new Ed25519 signing keypair")
    p_key.add_argument("--private-out", type=Path, required=True)
    p_key.add_argument("--public-out", type=Path, required=True)
    p_key.set_defaults(func=cmd_keygen)

    p_sign = sub.add_parser("sign", help="Sign a demo or live RiskPolicyManifest")
    p_sign.add_argument("--private-key", type=Path, required=True)
    p_sign.add_argument("--workspace", type=str, required=True)
    p_sign.add_argument("--tier", choices=("demo", "live_standard", "live_cent"), required=True)
    p_sign.add_argument("--environment", choices=("demo", "live"), required=True)
    p_sign.add_argument("--broker", action="append", required=True, help="Allowed broker slug (repeatable)")
    p_sign.add_argument("--connection-id", action="append", default=[], help="Pinned connection ID (required for live)")
    p_sign.add_argument("--policy-seq", type=int, required=True)
    p_sign.add_argument("--ttl-hours", type=int, default=24)
    p_sign.add_argument("--max-risk-per-trade-pct", type=float, default=None, help="Optional stricter override")
    p_sign.add_argument("--max-daily-loss-pct", type=float, default=None, help="Optional stricter override")
    p_sign.add_argument("--out", type=Path, required=True)
    p_sign.set_defaults(func=cmd_sign)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
