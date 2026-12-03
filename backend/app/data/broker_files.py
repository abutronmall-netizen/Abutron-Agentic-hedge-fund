"""Read-only parser for the FP Markets EA export files used by Abutron V9.

Supported exports (tab separated, 7 header lines, then rows, then ``END\t<n>``):

* ``ABUTRON_FP_QUOTES_V305_*.txt``  rows: alias, broker_symbol, broker_ts, bid, ask
* ``ABUTRON_FP_BARS_V305_*.txt``    rows: alias, broker_symbol, tf, broker_open_ts, o, h, l, c (M1)
* ``ABUTRON_FP_BARSX_V307_*.txt``   same row shape (M5/M15/H1/H4)
* ``ABUTRON_IC_QUOTES_V1.txt`` / ``ABUTRON_IC_BARS_V1.txt`` (IC Markets demo feed,
  same layout, M5/M15/H1/H4) read by :func:`read_ic_exports`.

Header lines: 1 schema, 2 export id, 3-5 account identity, 6 environment,
7 written-at (true UTC epoch). Lines 3-5 are skipped and never stored, so no
account identifier can leave this module. Broker row timestamps are broker
server time; the offset is derived from quotes vs the UTC written-at stamp.

This module only opens files for reading. It has no order or network path.
"""
from __future__ import annotations

import glob
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone

from .symbol_map import FP_MARKETS, IC_MARKETS, canonical_for

HEADER_LINES = 7
QUOTES_GLOB = "ABUTRON_FP_QUOTES_V305_*.txt"
BARS_GLOB = "ABUTRON_FP_BARS_V305_*.txt"
BARSX_GLOB = "ABUTRON_FP_BARSX_V307_*.txt"
IC_QUOTES_GLOB = "ABUTRON_IC_QUOTES_V1.txt"
IC_BARS_GLOB = "ABUTRON_IC_BARS_V1.txt"
TIMEFRAMES = ("M1", "M5", "M15", "H1", "H4")
TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "H1": 3600, "H4": 14400}


class BrokerFileError(ValueError):
    pass


class MissingExport(BrokerFileError):
    """The expected export file does not exist (yet): not an error for a pending slot."""


@dataclass(frozen=True)
class Bar:
    open_utc: int
    open: float
    high: float
    low: float
    close: float


@dataclass(frozen=True)
class Quote:
    ts_utc: int
    bid: float
    ask: float


@dataclass
class ExportHeader:
    schema: str
    environment: str
    written_utc: int
    file_mtime_utc: int


@dataclass
class BrokerSnapshot:
    broker: str
    environment: str
    written_utc: int
    broker_utc_offset_s: int
    quotes: dict[str, Quote] = field(default_factory=dict)
    bars: dict[str, dict[str, list[Bar]]] = field(default_factory=dict)
    unmapped_symbols: list[str] = field(default_factory=list)
    sources: dict[str, dict] = field(default_factory=dict)


def _read_lines(path: str) -> list[str]:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return [line.replace("\x00", "").rstrip("\r\n") for line in fh]


def _header(lines: list[str], path: str, prefix: str = "ABUTRON_FP_") -> ExportHeader:
    if len(lines) < HEADER_LINES or not lines[0].startswith(prefix):
        raise BrokerFileError(f"not an {prefix.rstrip('_')} export: {os.path.basename(path)}")
    try:
        written = int(lines[6].strip())
    except ValueError as exc:
        raise BrokerFileError(f"bad written-at header in {os.path.basename(path)}") from exc
    env = lines[5].strip().upper()
    if env not in ("DEMO", "LIVE"):
        env = "UNKNOWN"
    return ExportHeader(lines[0].strip(), env, written, int(os.path.getmtime(path)))


def _rows(lines: list[str]):
    for line in lines[HEADER_LINES:]:
        if not line or line.startswith("END"):
            continue
        yield line.split("\t")


def _pick(directory: str, pattern: str) -> str | None:
    matches = sorted(glob.glob(os.path.join(directory, pattern)), key=os.path.getmtime, reverse=True)
    return matches[0] if matches else None


def _offset(quotes_raw: list[tuple[str, int, float, float]], written_utc: int) -> int:
    if not quotes_raw:
        return 0
    newest = max(ts for _, ts, _, _ in quotes_raw)
    hours = round((newest - written_utc) / 3600)
    return hours * 3600 if -12 <= hours <= 14 else 0


def read_fp_exports(directory: str, broker: str = FP_MARKETS) -> BrokerSnapshot:
    """Parse the newest FP quote/bar exports in ``directory`` (read-only)."""
    return _read_exports(directory, broker, "ABUTRON_FP_", QUOTES_GLOB, (("bars_m1", BARS_GLOB), ("bars_x", BARSX_GLOB)),
                         "no ABUTRON_FP_QUOTES_V305 export found")


def read_ic_exports(directory: str, broker: str = IC_MARKETS) -> BrokerSnapshot:
    """Parse the IC Markets demo feed (ABUTRON_IC_*_V1) written by the read-only EA."""
    return _read_exports(directory, broker, "ABUTRON_IC_", IC_QUOTES_GLOB, (("bars_ic", IC_BARS_GLOB),),
                         "no ABUTRON_IC_QUOTES_V1 export found")


def _read_exports(directory: str, broker: str, prefix: str, quotes_glob: str,
                  bar_globs: tuple[tuple[str, str], ...], missing_msg: str) -> BrokerSnapshot:
    qpath = _pick(directory, quotes_glob)
    if not qpath:
        raise MissingExport(missing_msg)
    qlines = _read_lines(qpath)
    qhead = _header(qlines, qpath, prefix)
    raw: list[tuple[str, int, float, float]] = []
    for cols in _rows(qlines):
        if len(cols) < 5:
            continue
        try:
            raw.append((cols[1], int(cols[2]), float(cols[3]), float(cols[4])))
        except ValueError:
            continue
    offset = _offset(raw, qhead.written_utc)
    snap = BrokerSnapshot(broker, qhead.environment, qhead.written_utc, offset)
    snap.sources["quotes"] = {"schema": qhead.schema, "written_utc": qhead.written_utc, "file_mtime_utc": qhead.file_mtime_utc}
    unmapped: set[str] = set()
    for sym, ts, bid, ask in raw:
        canon = canonical_for(broker, sym)
        if canon is None:
            unmapped.add(sym)
            continue
        snap.quotes[canon] = Quote(ts - offset, bid, ask)
    for key, pattern in bar_globs:
        path = _pick(directory, pattern)
        if not path:
            continue
        lines = _read_lines(path)
        head = _header(lines, path, prefix)
        snap.sources[key] = {"schema": head.schema, "written_utc": head.written_utc, "file_mtime_utc": head.file_mtime_utc}
        for cols in _rows(lines):
            if len(cols) < 8 or cols[2] not in TF_SECONDS:
                continue
            canon = canonical_for(broker, cols[1])
            if canon is None:
                unmapped.add(cols[1])
                continue
            try:
                bar = Bar(int(cols[3]) - offset, float(cols[4]), float(cols[5]), float(cols[6]), float(cols[7]))
            except ValueError:
                continue
            snap.bars.setdefault(canon, {}).setdefault(cols[2], []).append(bar)
    for per_tf in snap.bars.values():
        for tf, bars in per_tf.items():
            dedup = {b.open_utc: b for b in bars}
            per_tf[tf] = [dedup[k] for k in sorted(dedup)]
    snap.unmapped_symbols = sorted(unmapped)
    return snap


def utc_iso(ts: int | float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
