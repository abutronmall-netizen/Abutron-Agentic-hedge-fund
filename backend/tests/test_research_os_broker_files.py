import json
import os

import pytest

from app.data import broker_files as bf
from app.data import symbol_map as sm
from app.data.symbol_map import FP_MARKETS, IC_MARKETS, V9_UNIVERSE, canonical_for, enabled_brokers
from app.research_os import cli, scanner

WRITTEN = 1_800_000_000  # true UTC written-at
OFFSET = 7200  # broker server time = UTC+2
FAKE_IDENTITY = ["00000000-0000-0000-0000-000000000000", "Example-Demo", "99999999"]


def _header(schema):
    return [schema, "exportid", *FAKE_IDENTITY, "DEMO", str(WRITTEN)]


def _write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _bars(alias, sym, tf, n, start_price, step):
    sec = bf.TF_SECONDS[tf]
    last_open = WRITTEN - (WRITTEN % sec)
    rows = []
    for i in range(n):
        t = last_open - (n - 1 - i) * sec + OFFSET
        p = start_price + step * i
        rows.append(f"{alias}\t{sym}\t{tf}\t{t}\t{p}\t{p + abs(step) + 0.5}\t{p - abs(step) - 0.5}\t{p + step / 2}")
    return rows


@pytest.fixture
def export_dir(tmp_path):
    quotes = _header("ABUTRON_FP_QUOTES_V1")
    barsx = _header("ABUTRON_FP_BARS_V1")
    bars = _header("ABUTRON_FP_BARS_V1")
    for inst in V9_UNIVERSE:
        sym = inst.brokers[FP_MARKETS].symbol
        alias = "SP500" if inst.canonical == "US500" else inst.canonical
        quotes.append(f"{alias}\t{sym}\t{WRITTEN + OFFSET - 5}\t100.0\t100.1")
        step = 1.0 if inst.canonical == "XAUUSD" else -1.0 if inst.canonical == "GER40" else 0.0
        for tf in ("M5", "M15", "H1", "H4"):
            barsx += _bars(alias, sym, tf, 120, 1000.0, step)
        bars += _bars(alias, sym, "M1", 60, 1000.0, step)
    quotes.append("XAGUSD\tXAGUSD.r\t1\t1\t1")
    quotes.append("END\t14")
    _write(tmp_path / "ABUTRON_FP_QUOTES_V305_abc.txt", quotes)
    _write(tmp_path / "ABUTRON_FP_BARSX_V307_abc.txt", barsx + ["END\t1"])
    _write(tmp_path / "ABUTRON_FP_BARS_V305_abc.txt", bars + ["END\t1"])
    return tmp_path


def test_symbol_map_fp_and_ic_enabled_with_confirmed_names():
    assert len(V9_UNIVERSE) == 13
    assert canonical_for(FP_MARKETS, "XAUUSD.r") == "XAUUSD"
    assert canonical_for(FP_MARKETS, "US500") == "US500"
    assert canonical_for(IC_MARKETS, "XAUUSD") == "XAUUSD"
    assert canonical_for(IC_MARKETS, "USTEC") == "US100"  # confirmed on ICMarketsSC-Demo
    assert canonical_for(IC_MARKETS, "DE40") == "GER40"
    assert canonical_for(IC_MARKETS, "US100") is None
    assert all(i.brokers[IC_MARKETS].enabled and i.brokers[IC_MARKETS].verified for i in V9_UNIVERSE)
    assert {i.canonical: i.brokers[IC_MARKETS].symbol for i in V9_UNIVERSE} == {c: n[0] for c, n in sm.IC_CANDIDATES.items()}
    assert enabled_brokers() == [FP_MARKETS, IC_MARKETS]


def test_parser_reads_exports_and_drops_identity(export_dir):
    snap = bf.read_fp_exports(str(export_dir))
    assert snap.environment == "DEMO"
    assert snap.broker_utc_offset_s == OFFSET
    assert set(snap.quotes) == {i.canonical for i in V9_UNIVERSE}
    assert snap.unmapped_symbols == ["XAGUSD.r"]
    assert len(snap.bars["XAUUSD"]["H4"]) == 120
    assert snap.bars["XAUUSD"]["M1"][-1].open_utc <= WRITTEN
    blob = json.dumps(snap.__dict__, default=lambda o: o.__dict__)
    for secret in FAKE_IDENTITY:
        assert secret not in blob


def test_parser_rejects_missing_or_foreign_files(tmp_path):
    with pytest.raises(bf.BrokerFileError):
        bf.read_fp_exports(str(tmp_path))
    _write(tmp_path / "ABUTRON_FP_QUOTES_V305_x.txt", ["NOT_AN_EXPORT"])
    with pytest.raises(bf.BrokerFileError):
        bf.read_fp_exports(str(tmp_path))


def test_scanner_trends_signals_and_no_orders(export_dir):
    snap = bf.read_fp_exports(str(export_dir))
    scan = scanner.scan_snapshot(snap, now_utc=WRITTEN + 10)
    by = {s["symbol"]: s for s in scan["symbols"]}
    assert by["XAUUSD"]["trend"] == {"M5": "UP", "M15": "UP", "H1": "UP", "H4": "UP"}
    assert by["XAUUSD"]["signal"] == "BUY_BIAS" and by["XAUUSD"]["confidence"] > 0.5
    assert by["GER40"]["signal"] == "SELL_BIAS"
    assert by["EURUSD"]["signal"] == "NEUTRAL"
    assert scan["status"] == "OK" and scan["symbol_count"] == 13
    report = scanner.build_report([scan], now_utc=WRITTEN + 10, pending_brokers=[IC_MARKETS])
    assert report["orders_sent"] == 0 and report["execution_enabled"] is False
    assert report["provider"] == "deterministic" and report["cost_usd"] == 0


def test_stale_feed_is_flagged(export_dir):
    snap = bf.read_fp_exports(str(export_dir))
    scan = scanner.scan_snapshot(snap, now_utc=WRITTEN + 3 * 86400)
    assert scan["status"] == "STALE_OR_MARKET_CLOSED"
    assert all(s["confidence"] == 0 for s in scan["symbols"])


def test_cli_writes_report_and_public_view(export_dir, tmp_path):
    out, pub = tmp_path / "r.json", tmp_path / "p.json"
    assert cli.main(["--fp-dir", str(export_dir), "--out", str(out), "--public-out", str(pub)]) == 0
    report, public = json.loads(out.read_text()), json.loads(pub.read_text())
    assert report["schema"] == scanner.SCHEMA and report["pending_brokers"] == [IC_MARKETS]
    text = pub.read_text()
    assert "broker_symbol" not in text and "environment" not in text and str(export_dir) not in text
    assert public["markets"][0]["symbols"][0]["symbol"] == "XAUUSD"
    assert oct(os.stat(out).st_mode & 0o777) == "0o644"


def test_cli_no_data_exit_code(tmp_path):
    out = tmp_path / "r.json"
    assert cli.main(["--fp-dir", str(tmp_path), "--out", str(out)]) == 2
    assert json.loads(out.read_text())["brokers"][0]["status"] == "NO_DATA"


def test_research_os_has_no_order_or_network_imports():
    import pathlib

    root = pathlib.Path(scanner.__file__).parent
    files = list(root.glob("*.py")) + [pathlib.Path(bf.__file__)]
    for path in files:
        src = path.read_text()
        for banned in ("brokers", "httpx", "requests", "socket", "MetaTrader5", "ctrader", "submit"):
            assert f"import {banned}" not in src and f"from .{banned}" not in src and "..services" not in src, (path, banned)


IC_NAMES = {c: names[0] for c, names in sm.IC_CANDIDATES.items()}


def _ic_dir(tmp_path):
    quotes = ["ABUTRON_IC_QUOTES_V1", "IC", "-", "ICMarketsSC-Demo", "-", "DEMO", str(WRITTEN)]
    bars = ["ABUTRON_IC_BARS_V1", "IC", "-", "ICMarketsSC-Demo", "-", "DEMO", str(WRITTEN)]
    for canon, sym in IC_NAMES.items():
        quotes.append(f"{canon}\t{sym}\t{WRITTEN + OFFSET - 5}\t100.0\t100.1")
        for tf in ("M5", "M15", "H1", "H4"):
            bars += _bars(canon, sym, tf, 120, 1000.0, 1.0)
    d = tmp_path / "ic"
    d.mkdir()
    _write(d / "ABUTRON_IC_QUOTES_V1.txt", quotes + ["END\t13"])
    _write(d / "ABUTRON_IC_BARS_V1.txt", bars + ["END\t1"])
    return d


@pytest.fixture
def ic_enabled(monkeypatch):
    insts = tuple(
        sm.Instrument(i.canonical, i.asset_class, {
            FP_MARKETS: i.brokers[FP_MARKETS],
            IC_MARKETS: sm.BrokerSymbol(IC_NAMES[i.canonical], enabled=True, verified=True),
        })
        for i in V9_UNIVERSE
    )
    monkeypatch.setattr(sm, "V9_UNIVERSE", insts)
    monkeypatch.setattr(bf, "canonical_for", sm.canonical_for)


def test_ic_candidates_cover_the_universe_and_start_with_plain_or_variant_names():
    assert set(sm.IC_CANDIDATES) == {i.canonical for i in V9_UNIVERSE}
    assert all(names for names in sm.IC_CANDIDATES.values())


def test_ic_parser_reads_feed_when_slot_enabled(tmp_path, ic_enabled):
    snap = bf.read_ic_exports(str(_ic_dir(tmp_path)))
    assert snap.broker == IC_MARKETS and snap.environment == "DEMO"
    assert snap.broker_utc_offset_s == OFFSET
    assert set(snap.quotes) == {i.canonical for i in V9_UNIVERSE}
    assert len(snap.bars["US100"]["H4"]) == 120


def test_ic_missing_files_are_tolerated_by_cli(export_dir, tmp_path, ic_enabled):
    out = tmp_path / "r.json"
    assert cli.main(["--fp-dir", str(export_dir), "--ic-dir", str(tmp_path / "nope"), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert [b["broker"] for b in report["brokers"]] == [FP_MARKETS]
    assert report["pending_brokers"] == [IC_MARKETS]


def test_ic_slot_disabled_keeps_ic_pending_even_with_files(export_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(sm, "V9_UNIVERSE", tuple(
        sm.Instrument(i.canonical, i.asset_class, {
            FP_MARKETS: i.brokers[FP_MARKETS],
            IC_MARKETS: sm.BrokerSymbol(i.brokers[IC_MARKETS].symbol, enabled=False, verified=False),
        })
        for i in V9_UNIVERSE
    ))
    out = tmp_path / "r.json"
    ic = _ic_dir(tmp_path)
    assert cli.main(["--fp-dir", str(export_dir), "--ic-dir", str(ic), "--out", str(out)]) == 0
    report = json.loads(out.read_text())
    assert [b["broker"] for b in report["brokers"]] == [FP_MARKETS] and report["pending_brokers"] == [IC_MARKETS]


def test_cli_scans_fp_and_ic_side_by_side(export_dir, tmp_path, ic_enabled):
    out, pub = tmp_path / "r.json", tmp_path / "p.json"
    ic = _ic_dir(tmp_path)
    assert cli.main(["--fp-dir", str(export_dir), "--ic-dir", str(ic), "--out", str(out), "--public-out", str(pub)]) == 0
    report, public = json.loads(out.read_text()), json.loads(pub.read_text())
    assert [b["broker"] for b in report["brokers"]] == [FP_MARKETS, IC_MARKETS]
    assert report["pending_brokers"] == []
    assert [m["broker"] for m in public["markets"]] == [FP_MARKETS, IC_MARKETS]
    assert "ICMarketsSC" not in pub.read_text()
