"""Persistent, append-only decision ledger and the real-bar archive.

Everything lives under one state directory (``/var/lib/abutron-research-os`` on the
server, owned by the ``researchos`` user). Plan records are only ever appended; this
module never rewrites or deletes a ledger line. The archive stores closed M5 bars
taken from the broker exports so the shadow scorer can replay real subsequent bars.
Pure local files: no network, no database, no order path.
"""
from __future__ import annotations

import csv
import glob
import json
import os
import time
from datetime import datetime, timezone

from ..data.broker_files import Bar, BrokerSnapshot, utc_iso

M5 = 300
EPISODE_STOP_TOLERANCE_ATR_H1 = 0.5


def _paths(state_dir: str) -> dict[str, str]:
    return {
        "ledger": os.path.join(state_dir, "ledger"),
        "bars": os.path.join(state_dir, "bars"),
        "episodes": os.path.join(state_dir, "episodes.json"),
        "outcomes": os.path.join(state_dir, "outcomes.jsonl"),
        "track": os.path.join(state_dir, "track-record.json"),
    }


def ensure_dirs(state_dir: str) -> None:
    p = _paths(state_dir)
    os.makedirs(p["ledger"], exist_ok=True)
    os.makedirs(p["bars"], exist_ok=True)


def append_jsonl(path: str, records: list[dict]) -> None:
    if not records:
        return
    data = "".join(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n" for r in records)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
    try:
        os.write(fd, data.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def read_jsonl(path: str) -> list[dict]:
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue  # a torn last line never blocks the rest
    except OSError:
        pass
    return out


def read_ledger(state_dir: str) -> list[dict]:
    out: list[dict] = []
    for f in sorted(glob.glob(os.path.join(_paths(state_dir)["ledger"], "plans-*.jsonl"))):
        out.extend(read_jsonl(f))
    return out


def _load_episodes(state_dir: str) -> dict:
    try:
        with open(_paths(state_dir)["episodes"], encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _save_episodes(state_dir: str, eps: dict) -> None:
    path = _paths(state_dir)["episodes"]
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(eps, fh, sort_keys=True)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def record_scan(state_dir: str, scan_ts: float, broker_key: str, plans: list[dict]) -> list[dict]:
    """Append one record per symbol plan; assign episode ids. Returns the records written."""
    ensure_dirs(state_dir)
    eps = _load_episodes(state_dir)
    recs = []
    for p in plans:
        key = f"{broker_key}|{p['symbol']}"
        cur = eps.get(key)
        new_ep = False
        ep_id = None
        if p.get("status") == "PLAN":
            tol = EPISODE_STOP_TOLERANCE_ATR_H1 * float(p.get("atr_h1") or 0)
            same = cur and cur["direction"] == p["direction"] and abs(cur["stop"] - p["stop"]) <= tol
            if same:
                ep_id = cur["episode_id"]
            else:
                ep_id = f"{broker_key}-{p['symbol']}-{int(scan_ts)}"
                new_ep = True
                eps[key] = {"episode_id": ep_id, "direction": p["direction"], "stop": p["stop"]}
        else:
            eps.pop(key, None)  # an episode ends when the plan is no longer actionable
        recs.append({
            "plan_id": f"{int(scan_ts)}|{broker_key}|{p['symbol']}",
            "scan_ts": int(scan_ts), "scan_at": utc_iso(scan_ts),
            "broker": broker_key, "symbol": p["symbol"], "status": p.get("status"),
            "direction": p.get("direction"), "confidence": p.get("confidence"),
            "entry": p.get("entry"), "stop": p.get("stop"), "target": p.get("target"),
            "r_multiple": p.get("r_multiple"), "spread": p.get("spread"),
            "atr_h1": p.get("atr_h1"), "stop_distance": p.get("stop_distance"),
            "trend": p.get("trend"), "reasons": p.get("reasons"), "spec_source": p.get("spec_source"),
            "episode_id": ep_id, "episode_new": new_ep,
        })
    day = datetime.fromtimestamp(scan_ts, timezone.utc).strftime("%Y%m%d")
    append_jsonl(os.path.join(_paths(state_dir)["ledger"], f"plans-{day}.jsonl"), recs)
    _save_episodes(state_dir, eps)
    return recs


# ---- closed-bar archive -------------------------------------------------

def _bar_file(state_dir: str, broker_key: str, symbol: str) -> str:
    d = os.path.join(_paths(state_dir)["bars"], broker_key)
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, f"{symbol}-M5.csv")


def _last_ts(path: str) -> int:
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 256))
            tail = fh.read().decode("utf-8", "ignore").strip().splitlines()
        return int(tail[-1].split(",")[0]) if tail else 0
    except (OSError, ValueError, IndexError):
        return 0


def archive_bars(state_dir: str, snap: BrokerSnapshot, broker_key: str) -> dict[str, int]:
    """Append closed M5 bars newer than the archive tail. Returns {symbol: bars added}."""
    added: dict[str, int] = {}
    for sym, per_tf in snap.bars.items():
        bars = per_tf.get("M5") or []
        path = _bar_file(state_dir, broker_key, sym)
        last = _last_ts(path)
        fresh = [b for b in bars if b.open_utc > last and b.open_utc + M5 <= snap.written_utc]
        if not fresh:
            added[sym] = 0
            continue
        data = "".join(f"{b.open_utc},{b.open},{b.high},{b.low},{b.close}\n" for b in sorted(fresh, key=lambda x: x.open_utc))
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
        try:
            os.write(fd, data.encode("utf-8"))
        finally:
            os.close(fd)
        added[sym] = len(fresh)
    return added


def read_bars(state_dir: str, broker_key: str, symbol: str, since_ts: int = 0) -> list[Bar]:
    out = []
    try:
        with open(_bar_file(state_dir, broker_key, symbol), newline="", encoding="utf-8") as fh:
            for row in csv.reader(fh):
                if len(row) == 5 and int(row[0]) >= since_ts:
                    out.append(Bar(int(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[4])))
    except (OSError, ValueError):
        pass
    return out


def archive_span(state_dir: str, broker_key: str) -> dict:
    first = last = None
    n = 0
    for f in glob.glob(os.path.join(_paths(state_dir)["bars"], broker_key, "*-M5.csv")):
        n += 1
        bars = read_bars(state_dir, broker_key, os.path.basename(f)[:-7])
        if bars:
            first = bars[0].open_utc if first is None else min(first, bars[0].open_utc)
            last = bars[-1].open_utc if last is None else max(last, bars[-1].open_utc)
    return {"symbols": n, "first_bar_utc": utc_iso(first) if first else None, "last_bar_utc": utc_iso(last) if last else None}


def now() -> float:
    return time.time()
