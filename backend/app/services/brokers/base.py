from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

LIVE_ROUTING_LOCKED = True
LIVE_CONFIRM_PHRASE = "ENABLE_LIVE_TRADING"
LIVE_LOCK_REASON = "Real-money routing is hard-locked by default until all 5 live unlock gates pass (flag, confirmation phrase, allow file, clear kill switch, and pinned signed live manifest)"


@dataclass(frozen=True)
class BrokerConnectionConfig:
    id: str
    workspace: str
    alias: str
    broker: str
    platform: str
    environment: Literal["demo", "live"]
    server: str
    credential_secret_ref: str
    symbol_map: dict[str, str] = field(default_factory=dict)
    live_execution_authorized: bool = False


@dataclass(frozen=True)
class BrokerOrderRequest:
    client_order_id: str
    symbol: str
    side: Literal["buy", "sell"]
    volume_lots: float


@dataclass(frozen=True)
class BrokerAccountSnapshot:
    account_id: str
    environment: str
    broker_name: str
    server: str
    currency: str = ""
    balance: float | None = None
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class BrokerValidation:
    symbol: str
    bid: float | None
    ask: float | None
    reference_price: float | None
    estimated_notional: float | None
    notional_currency: str
    metadata: dict = field(default_factory=dict)


@dataclass(frozen=True)
class BrokerExecutionResult:
    status: Literal["accepted", "filled", "partially_filled", "rejected", "cancelled", "unknown"]
    broker_order_id: str | None = None
    broker_deal_id: str | None = None
    execution_price: float | None = None
    executed_volume_lots: float | None = None
    message: str = ""
    metadata: dict = field(default_factory=dict)


class BrokerError(RuntimeError):
    def __init__(self, code: str, message: str, *, outcome_unknown: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.outcome_unknown = outcome_unknown


def assert_live_routing_locked(environment: str, *, allow_live_override: bool = False) -> None:
    """Fail-closed live guard; adapters only receive ``allow_live_override=True`` after all control-plane gates pass."""
    if LIVE_ROUTING_LOCKED and environment == "live" and not allow_live_override:
        raise BrokerError("live_locked", LIVE_LOCK_REASON)


def redact_secrets(message: object, credentials: dict[str, str]) -> str:
    text = str(message)[:2000]
    for key, value in credentials.items():
        if value and any(marker in key for marker in ("PASSWORD", "SECRET", "TOKEN")):
            text = text.replace(value, "[redacted]")
    return text[:1000]


class BrokerAdapter(ABC):
    def __init__(self, config: BrokerConnectionConfig, credentials: dict[str, str]):
        self.config = config
        self.credentials = credentials

    def broker_symbol(self, symbol: str) -> str:
        return self.config.symbol_map.get(symbol.upper(), symbol.upper())

    @abstractmethod
    def check_connection(self) -> BrokerAccountSnapshot:
        raise NotImplementedError

    @abstractmethod
    def validate_order(self, request: BrokerOrderRequest) -> BrokerValidation:
        raise NotImplementedError

    @abstractmethod
    def submit_market_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        raise NotImplementedError

    @abstractmethod
    def reconcile_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        raise NotImplementedError
