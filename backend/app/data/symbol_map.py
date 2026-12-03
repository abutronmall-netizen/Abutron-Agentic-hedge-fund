"""Broker symbol map for the Research OS broker-file scanner.

Canonical names follow Abutron V9. FP Markets names are verified against the
FP EA quote/bar exports. The IC Markets slot is prepared for ``ICMarketsSC-Demo``
and its names were confirmed from the IC feed EA output on 3 Dec 2026.
"""
from __future__ import annotations

from dataclasses import dataclass

FP_MARKETS = "fp_markets"
IC_MARKETS = "ic_markets"
BROKERS = (FP_MARKETS, IC_MARKETS)
IC_DEMO_SERVER = "ICMarketsSC-Demo"


@dataclass(frozen=True)
class BrokerSymbol:
    symbol: str
    enabled: bool
    verified: bool


@dataclass(frozen=True)
class Instrument:
    canonical: str
    asset_class: str
    brokers: dict[str, BrokerSymbol]

    def broker_symbol(self, broker: str) -> BrokerSymbol | None:
        entry = self.brokers.get(broker)
        return entry if entry and entry.enabled else None


def _inst(canonical: str, asset_class: str, fp: str, ic_candidate: str) -> Instrument:
    return Instrument(
        canonical,
        asset_class,
        {
            FP_MARKETS: BrokerSymbol(fp, enabled=True, verified=True),
            # Confirmed 3 Dec 2026 by the IC feed EA (ABUTRON_IC_RESOLVE_V1 + SYMBOLS_V1) on ICMarketsSC-Demo.
            IC_MARKETS: BrokerSymbol(ic_candidate, enabled=True, verified=True),
        },
    )


# The 13-instrument V9 universe (order matches the FP quote export).
V9_UNIVERSE: tuple[Instrument, ...] = (
    _inst("XAUUSD", "metal", "XAUUSD.r", "XAUUSD"),
    _inst("BTCUSD", "crypto", "BTCUSD", "BTCUSD"),
    _inst("EURUSD", "fx", "EURUSD.r", "EURUSD"),
    _inst("GBPUSD", "fx", "GBPUSD.r", "GBPUSD"),
    _inst("USDJPY", "fx", "USDJPY.r", "USDJPY"),
    _inst("AUDUSD", "fx", "AUDUSD.r", "AUDUSD"),
    _inst("US100", "index", "US100", "USTEC"),
    _inst("US30", "index", "US30", "US30"),
    _inst("US500", "index", "US500", "US500"),
    _inst("GER40", "index", "GER40", "DE40"),
    _inst("XTIUSD", "energy", "XTIUSD", "XTIUSD"),
    _inst("USDCHF", "fx", "USDCHF.r", "USDCHF"),
    _inst("NZDUSD", "fx", "NZDUSD.r", "NZDUSD"),
)

_BY_CANONICAL = {i.canonical: i for i in V9_UNIVERSE}


# Names the read-only IC feed EA tries (in order) for each canonical symbol on
# ICMarketsSC-Demo. The EA logs which one resolved (ABUTRON_IC_RESOLVE_V1.txt); the
# IC slot above is enabled only after that file confirms the names.
IC_CANDIDATES: dict[str, tuple[str, ...]] = {
    "XAUUSD": ("XAUUSD", "XAUUSD.a", "GOLD"),
    "BTCUSD": ("BTCUSD", "BTCUSD.a"),
    "EURUSD": ("EURUSD", "EURUSD.a"),
    "GBPUSD": ("GBPUSD", "GBPUSD.a"),
    "USDJPY": ("USDJPY", "USDJPY.a"),
    "AUDUSD": ("AUDUSD", "AUDUSD.a"),
    "US100": ("USTEC", "US100", "NAS100", "USTECH", "NDX100", "USTEC.a"),
    "US30": ("US30", "DJ30", "DJI30", "WS30", "US30.a"),
    "US500": ("US500", "SPX500", "SP500", "US500.a"),
    "GER40": ("DE40", "GER40", "DAX40", "DE30", "GER30", "DE40.a"),
    "XTIUSD": ("XTIUSD", "WTI", "USOIL", "XTIUSD.a", "USOUSD"),
    "USDCHF": ("USDCHF", "USDCHF.a"),
    "NZDUSD": ("NZDUSD", "NZDUSD.a"),
}


def canonical_for(broker: str, broker_symbol: str) -> str | None:
    """Return the canonical V9 name for an enabled broker symbol, else ``None``."""
    for inst in V9_UNIVERSE:
        entry = inst.broker_symbol(broker)
        if entry and entry.symbol == broker_symbol:
            return inst.canonical
    return None


def instrument(canonical: str) -> Instrument:
    return _BY_CANONICAL[canonical]


def enabled_brokers() -> list[str]:
    return [b for b in BROKERS if any(i.broker_symbol(b) for i in V9_UNIVERSE)]
