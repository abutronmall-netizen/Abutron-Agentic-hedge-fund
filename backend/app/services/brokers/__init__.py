from __future__ import annotations

from .base import BrokerAdapter, BrokerConnectionConfig
from .ctrader import CTraderAdapter
from .mt5 import MT5Adapter


def create_broker_adapter(config: BrokerConnectionConfig, credentials: dict[str, str]) -> BrokerAdapter:
    if config.platform == "mt5":
        return MT5Adapter(config, credentials)
    if config.platform == "ctrader":
        return CTraderAdapter(config, credentials)
    raise ValueError(f"Unsupported broker platform: {config.platform}")


__all__ = ["BrokerAdapter", "BrokerConnectionConfig", "CTraderAdapter", "MT5Adapter", "create_broker_adapter"]
