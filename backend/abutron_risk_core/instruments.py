"""FX/CFD/metals/crypto/index leg decomposition for gross and net bucket caps."""
from __future__ import annotations

import re

# Broker suffixes observed across FP Markets, IC Markets, JustMarkets, Ultima, and Deriv.
_KNOWN_SUFFIXES = (".raw", ".pro", ".ecn", ".std", ".r", ".c", ".m", ".i", ".p", ".0")

_ISO_CURRENCIES = frozenset({"USD", "EUR", "GBP", "AUD", "NZD", "JPY", "CHF", "CAD", "SGD", "HKD", "ZAR", "MXN", "SEK", "NOK"})

_EXPLICIT_LEGS: dict[str, tuple[tuple[str, float], ...]] = {
    # Precious metals (long XAUUSD = +XAU_METALS, -USD)
    "XAUUSD": (("XAU_METALS", 1.0), ("USD", -1.0)),
    "GOLD": (("XAU_METALS", 1.0), ("USD", -1.0)),
    "XAUEUR": (("XAU_METALS", 1.0), ("EUR", -1.0)),
    "XAGUSD": (("XAU_METALS", 1.0), ("USD", -1.0)),
    "SILVER": (("XAU_METALS", 1.0), ("USD", -1.0)),
    # Energy
    "XTIUSD": (("ENERGY", 1.0), ("USD", -1.0)),
    "WTI": (("ENERGY", 1.0), ("USD", -1.0)),
    "USOIL": (("ENERGY", 1.0), ("USD", -1.0)),
    "XBRUSD": (("ENERGY", 1.0), ("USD", -1.0)),
    "UKOIL": (("ENERGY", 1.0), ("USD", -1.0)),
    "BRENT": (("ENERGY", 1.0), ("USD", -1.0)),
    # Crypto
    "BTCUSD": (("CRYPTO", 1.0), ("USD", -1.0)),
    "ETHUSD": (("CRYPTO", 1.0), ("USD", -1.0)),
    "SOLUSD": (("CRYPTO", 1.0), ("USD", -1.0)),
    # Equity indices: treated strictly as directional index-factor exposure (no FX offset)
    "US100": (("EQUITY_INDICES", 1.0),),
    "USTEC": (("EQUITY_INDICES", 1.0),),
    "NAS100": (("EQUITY_INDICES", 1.0),),
    "NDX": (("EQUITY_INDICES", 1.0),),
    "US30": (("EQUITY_INDICES", 1.0),),
    "DJ30": (("EQUITY_INDICES", 1.0),),
    "WS30": (("EQUITY_INDICES", 1.0),),
    "US500": (("EQUITY_INDICES", 1.0),),
    "SP500": (("EQUITY_INDICES", 1.0),),
    "SPX500": (("EQUITY_INDICES", 1.0),),
    "DE40": (("EQUITY_INDICES", 1.0),),
    "GER40": (("EQUITY_INDICES", 1.0),),
    "DAX40": (("EQUITY_INDICES", 1.0),),
    "UK100": (("EQUITY_INDICES", 1.0),),
    "FR40": (("EQUITY_INDICES", 1.0),),
    "JP225": (("EQUITY_INDICES", 1.0),),
    # Deriv synthetic volatility indices
    "VOLATILITY 10 INDEX": (("SYNTH_VOL", 1.0),),
    "VOLATILITY 25 INDEX": (("SYNTH_VOL", 1.0),),
    "VOLATILITY 50 INDEX": (("SYNTH_VOL", 1.0),),
    "VOLATILITY 75 INDEX": (("SYNTH_VOL", 1.0),),
    "VOLATILITY 100 INDEX": (("SYNTH_VOL", 1.0),),
}

_FX_PAIR_RE = re.compile(r"^([A-Z]{3})([A-Z]{3})$")


class UnknownInstrumentError(ValueError):
    """Raised when a symbol cannot be decomposed into known risk buckets."""


def normalize_symbol(symbol: str) -> str:
    """Strip whitespace and known broker suffixes while preserving internal spaces."""
    cleaned = " ".join(symbol.strip().upper().split())
    if not cleaned:
        raise UnknownInstrumentError("Empty symbol")
    lower = cleaned.lower()
    for suffix in _KNOWN_SUFFIXES:
        if lower.endswith(suffix):
            cleaned = cleaned[: -len(suffix)].strip()
            break
    return cleaned


def decompose_symbol(
    symbol: str,
    side: str,
    overrides: dict[str, list[tuple[str, float]]] | None = None,
) -> list[tuple[str, float]]:
    """Return signed ``(bucket, leg_sign)`` pairs for a position or order intent.

    For example, ``BUY EURUSD`` returns ``[("EUR", +1.0), ("USD", -1.0)]`` and
    ``SELL EURUSD`` returns ``[("EUR", -1.0), ("USD", +1.0)]``.
    """
    side_norm = side.strip().lower()
    if side_norm == "buy":
        direction = 1.0
    elif side_norm == "sell":
        direction = -1.0
    else:
        raise UnknownInstrumentError(f"Unsupported side: {side!r}")

    canonical = normalize_symbol(symbol)
    if overrides:
        norm_overrides = {normalize_symbol(k): v for k, v in overrides.items()}
        if canonical in norm_overrides:
            legs = norm_overrides[canonical]
            if not legs:
                raise UnknownInstrumentError(f"Empty override mapping for {symbol!r}")
            return [(bucket.upper(), float(weight) * direction) for bucket, weight in legs]

    if canonical in _EXPLICIT_LEGS:
        return [(bucket, weight * direction) for bucket, weight in _EXPLICIT_LEGS[canonical]]

    match = _FX_PAIR_RE.match(canonical)
    if match:
        base, quote = match.groups()
        if base in _ISO_CURRENCIES and quote in _ISO_CURRENCIES and base != quote:
            return [(base, 1.0 * direction), (quote, -1.0 * direction)]

    raise UnknownInstrumentError(f"Symbol {symbol!r} (normalized {canonical!r}) has no risk-bucket mapping")
