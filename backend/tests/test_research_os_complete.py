"""Research OS completion: plans, append-only ledger, shadow scorer, runner comparison, public JSON safety."""
import json
import os
import re

from app.data.broker_files import TF_SECONDS, Bar, BrokerSnapshot, Quote
from app.data.symbol_map import FP_MARKETS, IC_MARKETS
from app.research_os import assemble, cli, compare, ledger, plans, scanner, shadow

NOW = 1_800_000_000


def _tf_bars(tf, n=120, start=1000.0, step=1.0):
    sec = TF_SECONDS[tf]
    last = NOW - (NOW % sec) - sec  # last closed bar
    out = []
    for i in range(n):
        p = start + step * i
        # a zig-zag so M15 fractals exist, drifting upward with step
        wob = 2.0 if i % 6 == 3 else 0.0
        out.append(Bar(last - (n - 1 - i) * sec, p, p + abs(step) + 0.5, p - abs(step) - 0.5 - wob, p + step / 2))
    return out


def _snap(step=1.0, broker=FP_MARKETS, syms=("XAUUSD",)):
    bars = {s: {tf: _tf_bars(tf, step=step) for tf in ("M5", "M15", "H1", "H4")} for s in syms}
    last = bars[syms[0]]["M15"][-1].close
    quotes = {s: Quote(NOW - 5, last, last + 0.2) for s in syms}
    return BrokerSnapshot(broker, "DEMO", NOW, 0, quotes, bars)


SPEC = plans.Spec(100.0, 0.01, 1.0, 0.01, 0.01, 100.0, 2, "EXPORT")


def _scan(snap):
    s = scanner.scan_snapshot(snap, now_utc=NOW)
    return s, s["symbols"][0]


def test_buy_plan_has_swing_stop_3r_target_and_sizing():
    snap = _snap(step=1.0)
    scan, sym = _scan(snap)
    assert sym["signal"] == "BUY_BIAS"
    p = plans.build_plan(sym, snap, SPEC, [{"label": "ACC1", "equity": 100000.0}, {"label": "ACC2", "equity": 200.0}], NOW)
    assert p["direction"] == "BUY" and p["status"] in ("PLAN", "WATCH")
    assert p["stop"] < p["entry"] < p["target"]
    assert abs((p["target"] - p["entry"]) - 3 * (p["entry"] - p["stop"])) < 0.05
    assert any(r.startswith("STOP_") for r in p["reasons"])
    big, small = p["sizing"]
    assert big["lots"] > 0 and big["risk_usd"] == 500.0
    assert big["actual_risk_usd"] <= 500.0 + 1e-9
    assert small["lots"] == 0.0 and "BELOW_MIN_LOT" in small["flags"]


def test_sell_plan_mirrors_buy():
    snap = _snap(step=-1.0)
    _, sym = _scan(snap)
    p = plans.build_plan(sym, snap, SPEC, [], NOW)
    assert p["direction"] == "SELL" and p["target"] < p["entry"] < p["stop"]


def test_below_min_lot_is_flagged_not_hidden():
    sz = plans.size_for(plans.Spec(1.0, 0.01, 0.01, 0.1, 0.1, 250.0, 2, "EXPORT"), distance=100.0, equity=200.0)
    assert sz["lots"] == 0.0 and "BELOW_MIN_LOT" in sz["flags"] and sz["min_lot_risk_pct"] > 0.5


def test_proxy_spec_is_flagged():
    sz = plans.size_for(SPEC.as_proxy(), distance=2.0, equity=1000.0)
    assert "SPEC_PROXY_FP" in sz["flags"]


def test_stale_quote_marks_plan_stale_and_health_flags_it():
    snap = _snap(step=1.0)
    snap.quotes["XAUUSD"] = Quote(NOW - 5000, 1.0, 1.2)
    scan, sym = _scan(snap)
    p = plans.build_plan(sym, snap, SPEC, [], NOW)
    assert p["status"] == "STALE" and "QUOTE_STALE" in p["reasons"]
    h = assemble.data_health(scan)
    assert h["symbols"][0]["status"] == "STALE" and h["counts"]["STALE"] == 1


def test_missing_quote_is_no_data():
    snap = _snap()
    snap.quotes.clear()
    scan, sym = _scan(snap)
    assert plans.build_plan(sym, snap, SPEC, [], NOW)["status"] == "NO_DATA"
    assert assemble.data_health(scan)["symbols"][0]["status"] == "MISSING"


def test_ledger_is_append_only_and_episodes_are_stable(tmp_path):
    snap = _snap()
    _, sym = _scan(snap)
    p = plans.build_plan(sym, snap, SPEC, [], NOW)
    p["status"] = "PLAN"
    sd = str(tmp_path)
    r1 = ledger.record_scan(sd, NOW, "fp_markets", [p])
    size1 = os.path.getsize(os.path.join(sd, "ledger", "plans-20270115.jsonl"))
    r2 = ledger.record_scan(sd, NOW + 900, "fp_markets", [p])
    files = os.listdir(os.path.join(sd, "ledger"))
    assert r1[0]["episode_new"] and not r2[0]["episode_new"] and r1[0]["episode_id"] == r2[0]["episode_id"]
    assert sum(len(open(os.path.join(sd, "ledger", f)).read().splitlines()) for f in files) == 2
    assert open(os.path.join(sd, "ledger", files[0])).read().startswith(open(os.path.join(sd, "ledger", files[0])).read()[:size1])
    p2 = dict(p, status="NO_TRADE", direction="NONE")
    ledger.record_scan(sd, NOW + 1800, "fp_markets", [p2])
    r4 = ledger.record_scan(sd, NOW + 2700, "fp_markets", [p])
    assert r4[0]["episode_new"]  # a new episode starts after the plan lapsed


def test_bar_archive_is_idempotent_and_skips_forming_bar(tmp_path):
    snap = _snap()
    a1 = ledger.archive_bars(str(tmp_path), snap, "fp_markets")
    a2 = ledger.archive_bars(str(tmp_path), snap, "fp_markets")
    assert a1["XAUUSD"] > 0 and a2["XAUUSD"] == 0
    bars = ledger.read_bars(str(tmp_path), "fp_markets", "XAUUSD")
    assert all(b.open_utc + 300 <= snap.written_utc for b in bars)


def _b(t, o, h, l, c):
    return Bar(t, o, h, l, c)


def test_walk_tp_sl_ambiguous_and_expiry():
    entry, stop, tgt = 100.0, 99.0, 103.0
    bars = [_b(0, 100, 100.5, 99.5, 100), _b(300, 100, 103.2, 99.8, 103)]
    assert shadow.walk(bars, "BUY", entry, stop, tgt, 0.0, 0, 10_000, 3.0)["result"] == "TP"
    bars = [_b(0, 100, 100.5, 98.9, 99)]
    assert shadow.walk(bars, "BUY", entry, stop, tgt, 0.0, 0, 10_000, 3.0)["r"] == -1.0
    both = [_b(0, 100, 103.5, 98.5, 100)]
    r = shadow.walk(both, "BUY", entry, stop, tgt, 0.0, 0, 10_000, 3.0)
    assert r["result"] == "SL" and r["ambiguous"]
    sell = [_b(0, 100, 100.4, 96.8, 97)]
    assert shadow.walk(sell, "SELL", 100.0, 101.0, 97.0, 0.1, 0, 10_000, 3.0)["result"] == "TP"
    flat = [_b(0, 100, 100.2, 99.8, 100.5)]
    e = shadow.walk(flat, "BUY", entry, stop, tgt, 0.0, 0, 300, 3.0)
    assert e["result"] == "EXPIRED" and abs(e["r"] - 0.5) < 1e-9
    assert shadow.walk(flat, "BUY", entry, stop, tgt, 0.0, 0, 10_000, 3.0)["result"] == "OPEN"


def test_shadow_scores_logged_plan_once_and_builds_track_record(tmp_path):
    sd = str(tmp_path)
    plan = {"symbol": "XAUUSD", "status": "PLAN", "direction": "BUY", "confidence": 0.8, "entry": 100.0, "stop": 99.0,
            "target": 103.0, "r_multiple": 3.0, "spread": 0.0, "atr_h1": 1.0, "trend": {}, "reasons": [], "spec_source": "EXPORT"}
    ledger.record_scan(sd, NOW, "fp_markets", [plan])
    ledger.record_scan(sd, NOW + 900, "fp_markets", [dict(plan)])
    path = os.path.join(sd, "bars", "fp_markets")
    os.makedirs(path)
    first = -(-NOW // 300) * 300
    with open(os.path.join(path, "XAUUSD-M5.csv"), "w") as fh:
        fh.write(f"{first},100,100.5,99.6,100.2\n{first + 300},100.2,103.4,100,103\n")
    assert len(shadow.score_ledger(sd, NOW + 4000)) == 1
    assert shadow.score_ledger(sd, NOW + 5000) == []  # idempotent
    tr = shadow.build_track_record(sd, NOW + 5000)
    b = tr["brokers"]["fp_markets"]
    assert b["resolved"] == 1 and b["tp"] == 1 and b["sum_r"] == 3.0 and not b["enough_data"]
    assert b["actionable_episodes"] == 1 and b["plans_logged"] == 2


def test_compare_agree_conflict_and_runner_r(tmp_path):
    sd, ctx = str(tmp_path / "s"), str(tmp_path / "c")
    os.makedirs(ctx)
    plan = {"symbol": "XAUUSD", "status": "PLAN", "direction": "BUY", "confidence": 0.8, "entry": 100.0, "stop": 99.0,
            "target": 103.0, "r_multiple": 3.0, "spread": 0.0, "atr_h1": 1.0, "trend": {}, "reasons": [], "spec_source": "EXPORT"}
    ledger.record_scan(sd, NOW, "ic_markets", [plan])
    os.makedirs(os.path.join(sd, "bars", "ic_markets"))
    first = -(-(NOW + 60) // 300) * 300
    open(os.path.join(sd, "bars", "ic_markets", "XAUUSD-M5.csv"), "w").write(f"{first},100,100.5,99.5,100\n{first + 300},100,103.5,99.9,103\n")
    runner = {"label": "IC0001", "broker": "ic_markets", "equity": 200.0, "latest": {}, "counts_24h": {"NO_SIGNAL": 5},
              "decisions": [{"ts": NOW + 60, "symbol": "XAUUSD", "side": "BUY", "price": 100.0, "stop": 99.0, "tp": 103.0, "decision": "CANDIDATE_BUY"},
                            {"ts": NOW + 120, "symbol": "XAUUSD", "side": "SELL", "price": 100.0, "stop": 101.0, "tp": 97.0, "decision": "CANDIDATE_SELL"}],
              "closed": [{"ts": NOW, "symbol": "XAUUSD", "side": "BUY", "pnl_usd": -2.0, "risk_usd": 4.0}]}
    json.dump({"runners": [runner]}, open(os.path.join(ctx, "runners.json"), "w"))
    out = compare.build_comparison(sd, ctx)
    r = out["runners"][0]
    assert r["agree"] == 1 and r["conflict"] == 1 and r["agreement_pct"] == 50.0
    assert r["runner_shadow_r"]["resolved"] == 2 and r["runner_shadow_r"]["sum_r"] == 3.0 - 1.0
    assert r["actual_closed"]["r_sum"] == -0.5
    assert out["labels"]["IC0001"] == "IC demo A"


def test_end_to_end_public_json_is_safe_and_ledger_grows(tmp_path, monkeypatch):
    sd, ctx, fp = tmp_path / "state", tmp_path / "ctx", tmp_path / "fp"
    ctx.mkdir()
    snap = _snap(syms=("XAUUSD", "EURUSD"))
    scan = scanner.scan_snapshot(snap, now_utc=NOW)
    runners = {"runners": [{"label": "FP0512", "broker": "fp_markets", "equity": 101099.88, "latest": {"XAUUSD": {"ts": NOW, "decision": "NO_SIGNAL", "signal": None, "h1_bias": "BUY"}},
                            "counts_24h": {}, "decisions": [], "closed": []}]}
    json.dump(runners, open(ctx / "runners.json", "w"))
    json.dump({"instruments": {"XAUUSD": dict(contract_size=100, tick_size=0.01, tick_value_loss=1, volume_min=0.01, volume_step=0.01, volume_max=100, digits=2)}},
              open(ctx / "specs-fp.json", "w"))
    rep = assemble.build_full_report({FP_MARKETS: snap}, [scan], str(ctx), str(sd), [IC_MARKETS], now_utc=NOW)
    assert rep["execution_enabled"] is False and rep["orders_sent"] == 0
    n1 = len(ledger.read_ledger(str(sd)))
    scan2 = scanner.scan_snapshot(snap, now_utc=NOW + 900)
    assemble.build_full_report({FP_MARKETS: snap}, [scan2], str(ctx), str(sd), [IC_MARKETS], now_utc=NOW + 900)
    assert len(ledger.read_ledger(str(sd))) == 2 * n1 and n1 == 13  # every universe symbol is logged each scan, incl. NO_DATA
    pub = json.dumps(assemble.public_view_full(rep))
    assert "FP0512" not in pub and "101099" not in pub and "equity" not in pub.lower()
    assert not re.search(r"(?<![0-9.])[0-9]{7,8}(?![0-9.])", pub.replace(str(NOW), ""))
    assert "server" not in pub.lower() and "password" not in pub.lower()
    view = json.loads(pub)
    assert view["execution_enabled"] is False and view["orders_sent"] == 0
    m = view["markets"][0]
    assert m["health"]["counts"] and m["symbols"][0]["plan"]["sizing"][0]["account"] == "FP demo A"
    assert view["comparison"]["runners"][0]["runner"] == "FP demo A"


def test_pending_entry_needs_a_fill_before_scoring():
    bars = [_b(0, 100, 100.5, 99.5, 100), _b(300, 99, 99.4, 98.0, 98.5)]
    # SELL stop order below the market at 97.0: never touched -> NO_FILL at expiry
    nf = shadow.walk(bars, "SELL", 97.0, 98.0, 94.0, 0.0, 0, 600, 3.0, fill_required=True)
    assert nf["result"] == "NO_FILL"
    # touched on bar 2, then TP on bar 3
    bars = [_b(0, 100, 100.5, 99.5, 100), _b(300, 98, 98.5, 96.9, 97.5), _b(600, 97, 97.2, 93.5, 94)]
    assert shadow.walk(bars, "SELL", 97.0, 98.0, 94.0, 0.0, 0, 10_000, 3.0, fill_required=True)["result"] == "TP"
    # market entry is unaffected
    assert shadow.walk([_b(0, 97, 97.3, 96.8, 97.1)], "SELL", 97.0, 98.0, 94.0, 0.0, 0, 10_000, 3.0)["result"] == "OPEN"
