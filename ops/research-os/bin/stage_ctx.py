#!/usr/bin/env python3
"""Research OS context stager. Runs as root (ExecStartPre=+) and is strictly READ-ONLY on trading data.

Writes sanitised files for the unprivileged scanner into /run/abutron-research-os/ctx:
  specs-fp.json / specs-ic.json  instrument specs (contract, tick, volume limits) per canonical symbol
  runners.json                   per demo runner: masked last-4 label, equity, MACROSS candidate decisions (48h),
                                 latest decision per symbol, closed deals. No login, server name, password or token.
SQLite is opened mode=ro; every file is only read. Never raises: a missing source just leaves that part out.
"""
import glob
import json
import os
import sqlite3
import sys
import time

OUT = os.environ.get("ROS_CTX_DIR", "/run/abutron-research-os/ctx")
FP_RUNNERS = {"FP0512": "/var/lib/abutron-v9-production-fp-0512", "FP1622": "/var/lib/abutron-v9-production-fp-1622",
              "FP1636": "/var/lib/abutron-v9-production-fp-1636", "FP2582": "/var/lib/abutron-v9-production-fp-2582"}
IC_RUNNERS = {"IC9310": "/var/lib/abutron-ic-demo-9310", "IC9839": "/var/lib/abutron-ic-demo-9839"}
IC_TERMS = "/var/lib/private/abutron-client-mt5-%s/terminal/MQL5/Files/ABXIC_TRADE_ACCOUNT_V1.txt"
CANON = {"DE40": "GER40", "USTEC": "US100"}
WINDOW_S = 48 * 3600


def canon(sym):
    s = str(sym or "")
    if s.endswith(".r"):
        s = s[:-2]
    return CANON.get(s, s)


def jload(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def parse_ts(s):
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return None


def decisions(path, now):
    out, latest, counts = [], {}, {}
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 6_000_000))
            lines = fh.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return out, latest, counts
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        dec = r.get("decision")
        if not dec or r.get("strategy") != "MACROSS_M1":
            continue
        ts = parse_ts(r.get("now_utc"))
        if ts is None or now - ts > WINDOW_S:
            continue
        sym = canon(r.get("symbol"))
        if now - ts <= 86400:
            counts[dec] = counts.get(dec, 0) + 1
        latest[sym] = {"ts": int(ts), "decision": dec, "signal": r.get("signal"), "h1_bias": r.get("h1_bias")}
        if str(dec).startswith("CANDIDATE_"):
            sp = r.get("stop_plan") or {}
            side = r.get("signal") or dec.split("_", 1)[1]
            out.append({"ts": int(ts), "symbol": sym, "side": side, "decision": dec,
                        "price": sp.get("price", r.get("price")), "stop": sp.get("stop", r.get("stop_loss")),
                        "tp": sp.get("take_profit", r.get("take_profit")),
                        "pending": not str(r.get("entry_trigger") or "CROSS").startswith("CROSS")})
    return out, latest, counts


def fp_closed(root, now):
    """(closed with realized pnl, opened = candidates that got a broker fill) from the runner's engine.db, read-only."""
    out, opened = [], []
    db = os.path.join(root, "engine.db")
    try:
        c = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=5)
        rows = c.execute("select candidate_id, created_at, symbol, direction, stop_risk_usd from candidates "
                         "where agent_votes like '%\"strategy\": \"MACROSS_M1\"%' order by created_at").fetchall()
        for cid, ca, sym, side, risk in rows:
            ts = parse_ts(ca)
            if ts is None or now - ts > 7 * 86400:
                continue
            pnl = 0.0
            n = 0
            if c.execute("select 1 from order_receipts where candidate_id=? and fill_price is not null and fill_price != 0 limit 1", (cid,)).fetchone():
                opened.append({"ts": int(ts), "symbol": canon(sym), "side": side})
            for tk, ptk in c.execute("select native_ticket, native_position_ticket from order_receipts where candidate_id=?", (cid,)).fetchall():
                for t in {x for x in (tk, ptk) if x}:
                    for (p,) in c.execute("select realized_pnl from ledger where native_ticket=? and realized_pnl is not null and realized_pnl != 0", (t,)):
                        pnl += float(p)
                        n += 1
            if n:
                out.append({"ts": int(ts), "symbol": canon(sym), "side": side, "pnl_usd": round(pnl, 2),
                            "risk_usd": float(risk) if risk else None})
        c.close()
    except (sqlite3.Error, OSError, ValueError):
        pass
    return out, opened


def ic_account(root):
    """(cid, specs, closed deals) from the IC order EA's account file; identity never copied."""
    feed = glob.glob(os.path.join(root, "feed", "*.json"))
    cid = os.path.basename(feed[0])[:-5] if feed else None
    specs, deals, opened = {}, [], []
    if not cid:
        return specs, deals, opened
    try:
        with open(IC_TERMS % cid, "rb") as fh:
            text = fh.read().decode("utf-8", "ignore").replace("\0", "")
    except OSError:
        return specs, deals, opened
    for line in text.splitlines():
        p = line.split("\t")
        try:
            if p[0] == "SPEC" and len(p) >= 16:
                specs[canon(p[1])] = {"digits": int(p[2]), "tick_size": float(p[4]), "tick_value_loss": float(p[5]),
                                      "volume_min": float(p[7]), "volume_max": float(p[8]), "volume_step": float(p[9]),
                                      "contract_size": float(p[15])}
            elif p[0] == "DEAL" and len(p) >= 12 and p[4] in ("0", "1") and p[5] == "0":
                opened.append({"ts": int(p[2]), "symbol": canon(p[3]), "side": "BUY" if p[4] == "0" else "SELL"})
            elif p[0] == "DEAL" and len(p) >= 12 and p[4] in ("0", "1") and p[5] == "1":
                pnl = float(p[8]) + float(p[9]) + float(p[10]) + float(p[11])
                deals.append({"ts": int(p[2]), "symbol": canon(p[3]), "side": "SELL" if p[4] == "0" else "BUY",
                              "pnl_usd": round(pnl, 2), "risk_usd": None})  # closing deal of a BUY is a sell
        except (ValueError, IndexError):
            continue
    return specs, deals, opened


def write(name, obj):
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh)
    try:
        import pwd
        u = pwd.getpwnam("researchos")
        os.chown(tmp, u.pw_uid, u.pw_gid)
    except (KeyError, PermissionError):
        pass
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


def main():
    now = time.time()
    runners = []
    fp_specs = {}
    for label, root in FP_RUNNERS.items():
        cost = jload(os.path.join(root, "native-cost-report.json")) or {}
        status = jload(os.path.join(root, "status.json")) or {}
        if str(cost.get("environment", "DEMO")).upper() != "DEMO":
            continue  # never stage anything from a non-demo terminal
        equity = cost.get("account_equity_usd") or status.get("owner_equity_usd")
        if not fp_specs:
            for sym, d in (cost.get("instruments") or {}).items():
                try:
                    fp_specs[canon(sym)] = {"digits": int(d["digits"]), "tick_size": float(d["tick_size"]),
                                            "tick_value_loss": float(d["tick_value_loss"]), "volume_min": float(d["volume_min"]),
                                            "volume_max": float(d["volume_max"]), "volume_step": float(d["volume_step"]),
                                            "contract_size": float(d["contract_size"])}
                except (KeyError, TypeError, ValueError):
                    continue
        dec, latest, counts = decisions(os.path.join(root, "macross-decisions.jsonl"), now)
        closed, opened = fp_closed(root, now)
        runners.append({"label": label, "broker": "fp_markets", "equity": equity, "decisions": dec, "latest": latest,
                        "counts_24h": counts, "closed": closed, "opened": opened, "closed_source": "engine ledger (realized pnl / stop risk)"})
    ic_specs = {}
    for label, root in IC_RUNNERS.items():
        status = jload(os.path.join(root, "status.json")) or {}
        specs, deals, opened = ic_account(root)
        for k, v in specs.items():
            ic_specs.setdefault(k, v)
        dec, latest, counts = decisions(os.path.join(root, "macross-decisions.jsonl"), now)
        runners.append({"label": label, "broker": "ic_markets", "equity": status.get("equity"), "decisions": dec, "latest": latest,
                        "counts_24h": counts, "closed": deals, "opened": opened, "closed_source": "broker deal history (pnl net of costs)"})
    write("specs-fp.json", {"instruments": fp_specs})
    write("specs-ic.json", {"instruments": ic_specs})
    write("runners.json", {"generated_at": int(now), "runners": runners})
    print("ctx: fp_specs=%d ic_specs=%d runners=%d" % (len(fp_specs), len(ic_specs), len(runners)))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # never fail the scan stage
        print("ctx stage error:", type(exc).__name__)
    sys.exit(0)
