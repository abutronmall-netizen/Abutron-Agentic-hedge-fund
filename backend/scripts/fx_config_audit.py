#!/usr/bin/env python3
"""Deterministic systemd + env drop-in config-drift auditor and preflight gate.

Resolves exact ASCII lexicographic drop-in precedence (matching systemd's ``*.service.d/*.conf``
rules, including ``ExecStart=`` resets and ``EnvironmentFile=`` ordering), reports the effective
winner and winning file for every risk-sensitive key, and exits non-zero when unsafe overrides
are detected. Never prints secret values or full client IDs.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

SEVERITY_RANK = {"MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}

_SECRET_KEY_RE = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|PRIVATE|WEBHOOK|API[_-]?KEY|DSN|CREDENTIAL|COOKIE|AUTH|SIGNATURE|SIGNING[_-]?KEY)",
    re.IGNORECASE,
)
_HEX_CID_RE = re.compile(r"\b([0-9a-f]{8})[0-9a-f]{16,56}\b", re.IGNORECASE)
_SPRAWL_NAME_RE = re.compile(r"(z{4,}|~{2,})")
_BOOL_TRUE = frozenset({"1", "true", "yes", "on"})
_BOOL_FALSE = frozenset({"0", "false", "no", "off"})

# Values checked as raw strings (redacted if key looks secret).
_REDACT_VALUE_KEYS = re.compile(r"(^ACCT_.*_SOURCES$|CID|CLIENT_ID|LOGIN|ACCOUNT_ID)", re.IGNORECASE)


def redact_text(text: str) -> str:
    return _HEX_CID_RE.sub(lambda m: f"{m.group(1)}…", text)


def redact_value(key: str, value: str) -> str:
    if _SECRET_KEY_RE.search(key):
        return "<redacted>" if value else "<empty>"
    if _REDACT_VALUE_KEYS.search(key):
        if not value.strip():
            return "<empty>"
        return "<set>" if key.upper().startswith("ACCT_") else redact_text(value)
    return redact_text(value)


def parse_env_file(path: Path) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
            val = val[1:-1]
        if key:
            pairs.append((key, val))
    return pairs


def _parse_inline_environment(raw: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    # Minimal systemd Environment="K=V" K2=V2 parser.
    for match in re.finditer(r'(?:"([^"]+)"|\'([^\']+)\'|(\S+))', raw):
        token = match.group(1) or match.group(2) or match.group(3) or ""
        if "=" in token:
            k, v = token.split("=", 1)
            pairs.append((k.strip(), v.strip()))
    return pairs


def _parse_unit_directives(path: Path) -> list[tuple[str, str]]:
    directives: list[tuple[str, str]] = []
    in_service = False
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            in_service = line == "[Service]"
            continue
        if not in_service or "=" not in line:
            continue
        key, val = line.split("=", 1)
        directives.append((key.strip(), val.strip()))
    return directives


def _resolve_env_path(raw_path: str, *, env_root: Path | None, base_dir: Path) -> Path:
    optional = raw_path.startswith("-")
    cleaned = raw_path[1:] if optional else raw_path
    p = Path(cleaned)
    if p.exists():
        return p
    if env_root is not None:
        candidate = env_root / p.name
        if candidate.exists():
            return candidate
        rel = env_root / cleaned.lstrip("/")
        if rel.exists():
            return rel
    candidate_local = base_dir / p.name
    if candidate_local.exists():
        return candidate_local
    return p


def _as_float(val: str) -> float | None:
    try:
        return float(val.strip())
    except ValueError:
        return None


def _is_true(val: str) -> bool:
    return val.strip().lower() in _BOOL_TRUE


def _is_false(val: str) -> bool:
    return val.strip().lower() in _BOOL_FALSE


def resolve_unit(unit_path: Path, *, env_root: Path | None = None) -> dict[str, Any]:
    dropin_dir = unit_path.parent / f"{unit_path.name}.d"
    dropins = sorted(dropin_dir.glob("*.conf"), key=lambda p: p.name) if dropin_dir.is_dir() else []

    sources = [unit_path, *dropins]
    env_state: dict[str, dict[str, Any]] = {}
    env_history: dict[str, list[tuple[str, str]]] = {}
    exec_starts: list[tuple[str, str]] = []
    base_exec_start: str | None = None
    exec_replaced_by: str | None = None
    missing_env_files: list[str] = []

    for src in sources:
        is_dropin = src != unit_path
        src_label = src.name if not is_dropin else f"{dropin_dir.name}/{src.name}"
        for key, val in _parse_unit_directives(src):
            if key == "ExecStart":
                if val == "":
                    exec_starts.clear()
                    if is_dropin:
                        exec_replaced_by = src_label
                else:
                    exec_starts.append((src_label, val))
                    if not is_dropin and base_exec_start is None:
                        base_exec_start = val
                    elif is_dropin and base_exec_start is not None:
                        exec_replaced_by = src_label
            elif key == "Environment":
                for ek, ev in _parse_inline_environment(val):
                    env_history.setdefault(ek, []).append((src_label, ev))
                    env_state[ek] = {"value": ev, "source": src_label}
            elif key == "EnvironmentFile":
                optional = val.startswith("-")
                resolved = _resolve_env_path(val, env_root=env_root, base_dir=unit_path.parent)
                if not resolved.exists():
                    if not optional:
                        missing_env_files.append(redact_text(val))
                    continue
                env_label = f"{src_label}->{resolved.name}"
                for ek, ev in parse_env_file(resolved):
                    env_history.setdefault(ek, []).append((env_label, ev))
                    env_state[ek] = {"value": ev, "source": env_label}

    return {
        "unit": unit_path.name,
        "dropins": [p.name for p in dropins],
        "base_exec_start": redact_text(base_exec_start or ""),
        "effective_exec_start": redact_text(exec_starts[-1][1]) if exec_starts else "",
        "exec_replaced_by": exec_replaced_by,
        "missing_env_files": missing_env_files,
        "env": env_state,
        "env_history": env_history,
    }


def _finding(severity: str, rule: str, unit: str, key: str, value: str, source: str, message: str) -> dict[str, Any]:
    return {
        "severity": severity,
        "rule": rule,
        "unit": unit,
        "key": key,
        "value": redact_value(key, value),
        "source": redact_text(source),
        "message": redact_text(message),
    }


def audit_resolved_unit(resolved: dict[str, Any]) -> list[dict[str, Any]]:
    unit = resolved["unit"]
    env = resolved["env"]
    history = resolved["env_history"]
    dropins = resolved["dropins"]
    findings: list[dict[str, Any]] = []

    def get_val(k: str) -> tuple[str, str] | None:
        item = env.get(k)
        return (item["value"], item["source"]) if item is not None else None

    # Mode / ExecStart silent escalation
    mode_entry = get_val("ROS_MODE")
    prior_log_only = any(
        k.endswith("_MODE") and v.strip().upper() == "LOG_ONLY"
        for k, hist in history.items()
        for _, v in hist
    )
    if resolved["exec_replaced_by"]:
        if mode_entry and mode_entry[0].strip().upper() == "LIVE_GATED" and prior_log_only:
            findings.append(_finding(
                "CRITICAL", "MODE_ESCALATED_BY_DROPIN", unit, "ROS_MODE", mode_entry[0], mode_entry[1],
                f"Drop-in {resolved['exec_replaced_by']} replaced ExecStart and escalated LOG_ONLY -> LIVE_GATED",
            ))
        else:
            findings.append(_finding(
                "HIGH", "EXECSTART_OVERRIDDEN", unit, "ExecStart", resolved["effective_exec_start"], resolved["exec_replaced_by"],
                "Drop-in overrides ExecStart; verify runtime matches base unit description",
            ))

    # Lot ladder overrides (stop-distance-blind sizing)
    for key in ("ROS_LOT_LADDER", "ABUTRON_LOT_LADDER", "TG_EDDI_LADDER"):
        entry = get_val(key)
        if entry and _is_true(entry[0]):
            findings.append(_finding(
                "CRITICAL", "LOT_LADDER_ENABLED", unit, key, entry[0], entry[1],
                "Equity-band lot ladder ignores stop distance and symbol volatility",
            ))

    # Min-lot floor overrides
    for key in ("MIN_LOT_FLOOR", "ROS_MINLOT_FLOOR", "ABUTRON_MINLOT_FLOOR", "ABUTRON_IC_GOLD_MINLOT_FALLBACK"):
        entry = get_val(key)
        if entry and _is_true(entry[0]):
            findings.append(_finding(
                "CRITICAL", "MINLOT_FLOOR_ENABLED", unit, key, entry[0], entry[1],
                "Min-lot floor override forces trades above risk caps",
            ))

    # Aggregate cap disabled / guard disabled
    agg_off = get_val("ABUTRON_NO_OWNER_AGG_CAP")
    if agg_off and _is_true(agg_off[0]):
        findings.append(_finding(
            "CRITICAL", "AGGREGATE_CAP_DISABLED", unit, "ABUTRON_NO_OWNER_AGG_CAP", agg_off[0], agg_off[1],
            "Owner-level aggregate open-risk cap is disabled",
        ))
    ultima_guard = get_val("ULTIMA_GUARD")
    if ultima_guard and _is_false(ultima_guard[0]):
        findings.append(_finding(
            "CRITICAL", "GUARD_DISABLED", unit, "ULTIMA_GUARD", ultima_guard[0], ultima_guard[1],
            "Account safety guard is disabled (ULTIMA_GUARD=0)",
        ))

    # Open-risk / owner-guard caps
    for key in ("ROS_LADDER_OPEN_RISK_MAX_PCT", "ROS_ACCOUNT_OPEN_RISK_MAX_PCT", "ABUTRON_IC_OWNER_RISK_GUARD_PCT", "CN_OWNER_RISK_MAX_PCT"):
        entry = get_val(key)
        num = _as_float(entry[0]) if entry else None
        if entry and num is not None:
            if num > 20.0:
                findings.append(_finding(
                    "CRITICAL", "OPEN_RISK_CAP_EXCESSIVE", unit, key, entry[0], entry[1],
                    f"Open-risk cap {num:g}% exceeds 20% hard ceiling",
                ))
            elif num > 10.0:
                findings.append(_finding(
                    "HIGH", "OPEN_RISK_CAP_EXCESSIVE", unit, key, entry[0], entry[1],
                    f"Open-risk cap {num:g}% exceeds 10% conservative ceiling",
                ))

    # Floor max risk (supports fractional 0.15 and percentage 10.0/100.0)
    for key, val_item in sorted(env.items()):
        if key.startswith("FLOOR_MAX_RISK_PCT"):
            num = _as_float(val_item["value"])
            if num is not None and num > 0.05:
                findings.append(_finding(
                    "CRITICAL", "FLOOR_MAX_RISK_EXCESSIVE", unit, key, val_item["value"], val_item["source"],
                    f"Min-lot floor risk cap {num * 100:g}% per trade exceeds 5%",
                ))
            elif num is not None and num > 0.02:
                findings.append(_finding(
                    "HIGH", "FLOOR_MAX_RISK_EXCESSIVE", unit, key, val_item["value"], val_item["source"],
                    f"Min-lot floor risk cap {num * 100:g}% per trade exceeds 2%",
                ))
        elif key in ("ROS_MINLOT_FLOOR_MAX_RISK_PCT", "ABUTRON_IC_GOLD_MAX_RISK_PCT", "ABUTRON_SIZER_MINLOT_MAX_PCT"):
            num = _as_float(val_item["value"])
            if num is not None and num > 5.0:
                findings.append(_finding(
                    "CRITICAL", "FLOOR_MAX_RISK_EXCESSIVE", unit, key, val_item["value"], val_item["source"],
                    f"Min-lot risk ceiling {num:g}% per trade exceeds 5%",
                ))
            elif num is not None and num > 2.0:
                findings.append(_finding(
                    "HIGH", "FLOOR_MAX_RISK_EXCESSIVE", unit, key, val_item["value"], val_item["source"],
                    f"Min-lot risk ceiling {num:g}% per trade exceeds 2%",
                ))
        elif key.startswith("ACCT_") and key.endswith("_SOURCES") and not val_item["value"].strip():
            findings.append(_finding(
                "CRITICAL", "EMPTY_SOURCE_ALLOWLIST", unit, key, val_item["value"], val_item["source"],
                "Empty ACCT_*_SOURCES allow-list fails open to all signal channels",
            ))

    # Per-trade & daily loss caps above Option (a) ceilings (2%)
    for key, factor in (
        ("ROS_RISK_PCT", 1.0),
        ("ABUTRON_SIZER_RISK_PCT", 1.0),
        ("ABUTRON_EQ_DAILY_LOSS_CAP_PCT", 1.0),
        ("RISK_PCT", 100.0),
        ("SMC_RISK_PCT", 100.0),
    ):
        entry = get_val(key)
        num = _as_float(entry[0]) if entry else None
        if entry and num is not None and num * factor > 2.0:
            findings.append(_finding(
                "HIGH", "RISK_CAP_ABOVE_POLICY", unit, key, entry[0], entry[1],
                f"Configured risk {num * factor:g}% exceeds 2.0% policy ceiling",
            ))

    # Stripped filters & wiped prior guards
    for key in ("ABUTRON_ROS_NO_FILTERS",):
        entry = get_val(key)
        if entry and _is_true(entry[0]):
            findings.append(_finding(
                "HIGH", "FILTERS_DISABLED", unit, key, entry[0], entry[1],
                "Research OS safety filters are globally disabled",
            ))
    for key in ("ABUTRON_NEWS_FILTER", "ABUTRON_IC_GOLD_TREND_HARD"):
        entry = get_val(key)
        if entry and _is_false(entry[0]):
            had_true = any(_is_true(v) for _, v in history.get(key, []))
            suffix = " (overrides an earlier =1 setting)" if had_true else ""
            findings.append(_finding(
                "HIGH", "FILTERS_DISABLED", unit, key, entry[0], entry[1],
                f"{key} is turned off{suffix}",
            ))
    h1_entry = get_val("ABUTRON_MACROSS_H1_AGREE_SYMBOLS")
    if h1_entry and not h1_entry[0].strip() and any(v.strip() for _, v in history.get("ABUTRON_MACROSS_H1_AGREE_SYMBOLS", [])):
        findings.append(_finding(
            "HIGH", "FILTERS_DISABLED", unit, "ABUTRON_MACROSS_H1_AGREE_SYMBOLS", h1_entry[0], h1_entry[1],
            "Later drop-in cleared a previously configured H1 trend-agreement symbol list",
        ))

    # Blind cross-bot magic exclusions
    for key in ("ABUTRON_IC_IGNORE_MAGICS", "CN_IGNORE_RISK_MAGICS"):
        entry = get_val(key)
        if entry and entry[0].strip():
            findings.append(_finding(
                "HIGH", "BLIND_IGNORE_MAGICS", unit, key, entry[0], entry[1],
                "Ignoring competing magics blinds open-risk checks to stacked account exposure",
            ))

    # Autolearn silently lowering confidence floor
    autolearn = get_val("ABUTRON_ROS_AUTOLEARN")
    min_conf_hist = history.get("ABUTRON_ROS_MIN_CONF", [])
    if autolearn and _is_true(autolearn[0]) and len(min_conf_hist) >= 2:
        nums = [n for _, v in min_conf_hist if (n := _as_float(v)) is not None]
        if nums and nums[-1] < max(nums):
            findings.append(_finding(
                "HIGH", "AUTOLEARN_LOWERED_CONF", unit, "ABUTRON_ROS_MIN_CONF", min_conf_hist[-1][1], min_conf_hist[-1][0],
                f"Autolearn lowered confidence threshold from {max(nums):g} to {nums[-1]:g}",
            ))

    # Instant market entry without zone filter
    now_entry = get_val("NOW_ENTRY")
    zone_filter = get_val("TG_EDDI_ZONE_FILTER")
    if now_entry and _is_true(now_entry[0]) and zone_filter and _is_false(zone_filter[0]):
        findings.append(_finding(
            "HIGH", "MARKET_NO_ZONE_FILTER", unit, "TG_EDDI_ZONE_FILTER", zone_filter[0], zone_filter[1],
            "NOW_ENTRY=1 executes instant market entries with zone filter disabled",
        ))

    # Hygiene / medium findings
    if len(dropins) >= 5 or any(_SPRAWL_NAME_RE.search(name) for name in dropins):
        findings.append(_finding(
            "MEDIUM", "DROPIN_SPRAWL", unit, "dropins", str(len(dropins)), f"{unit}.d/",
            "Excessive or zzz/tilde-ordered drop-ins obscure effective runtime config",
        ))
    be_after = get_val("BE_AFTER_TP1")
    if be_after and _is_false(be_after[0]):
        findings.append(_finding(
            "MEDIUM", "NO_BREAKEVEN_AFTER_TP1", unit, "BE_AFTER_TP1", be_after[0], be_after[1],
            "Remaining legs do not move SL to breakeven after TP1 hits",
        ))
    margin_use = get_val("MARGIN_USE")
    margin_num = _as_float(margin_use[0]) if margin_use else None
    if margin_use and margin_num is not None and margin_num > 0.50:
        findings.append(_finding(
            "MEDIUM", "HIGH_MARGIN_USE", unit, "MARGIN_USE", margin_use[0], margin_use[1],
            f"MARGIN_USE={margin_num:g} exceeds 50% safety cap",
        ))

    findings.sort(key=lambda f: (-SEVERITY_RANK[f["severity"]], f["rule"], f["key"]))
    return findings


def audit_systemd_tree(systemd_dir: Path, *, env_root: Path | None = None, pattern: str = "*.service") -> dict[str, Any]:
    units = sorted(systemd_dir.glob(pattern))
    resolved_units: list[dict[str, Any]] = []
    all_findings: list[dict[str, Any]] = []
    for unit in units:
        if not unit.is_file():
            continue
        res = resolve_unit(unit, env_root=env_root)
        unit_findings = audit_resolved_unit(res)
        all_findings.extend(unit_findings)
        resolved_units.append({
            "unit": res["unit"],
            "dropin_count": len(res["dropins"]),
            "exec_replaced_by": res["exec_replaced_by"],
            "missing_env_files": res["missing_env_files"],
            "effective_exec_start": res["effective_exec_start"],
        })

    all_findings.sort(key=lambda f: (-SEVERITY_RANK[f["severity"]], f["unit"], f["rule"]))
    counts = {sev: sum(1 for f in all_findings if f["severity"] == sev) for sev in ("CRITICAL", "HIGH", "MEDIUM")}
    return {
        "schema": "abutron.fx_config_audit.v1",
        "read_only": True,
        "units_scanned": len(resolved_units),
        "counts": counts,
        "units": resolved_units,
        "findings": all_findings,
    }


def render_markdown(report: dict[str, Any]) -> str:
    c = report["counts"]
    lines = [
        "# Abutron FX Config Preflight Audit",
        "",
        f"- **Units scanned:** {report['units_scanned']} · **CRITICAL:** {c['CRITICAL']} · **HIGH:** {c['HIGH']} · **MEDIUM:** {c['MEDIUM']}",
        "",
        "| Severity | Unit | Rule | Key | Value | Winning Source | Message |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in report["findings"]:
        lines.append(
            f"| **{f['severity']}** | `{f['unit']}` | `{f['rule']}` | `{f['key']}` | `{f['value']}` | `{f['source']}` | {f['message']} |"
        )
    if not report["findings"]:
        lines.append("| OK | - | - | - | - | - | No unsafe overrides detected |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail-closed systemd + env config-drift auditor.")
    parser.add_argument("--systemd-dir", type=Path, required=True, help="Directory holding *.service files and *.service.d/")
    parser.add_argument("--env-root", type=Path, default=None, help="Optional directory containing referenced *.env files")
    parser.add_argument("--pattern", type=str, default="*.service", help="Glob pattern for unit files (default: *.service)")
    parser.add_argument("--fail-on", choices=("critical", "high", "medium", "none"), default="critical")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON report output path")
    args = parser.parse_args(argv)

    report = audit_systemd_tree(args.systemd_dir, env_root=args.env_root, pattern=args.pattern)
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(render_markdown(report))

    if args.fail_on == "none":
        return 0
    threshold = SEVERITY_RANK[args.fail_on.upper()]
    if any(SEVERITY_RANK[f["severity"]] >= threshold for f in report["findings"]):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
