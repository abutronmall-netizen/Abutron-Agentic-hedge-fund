from __future__ import annotations

import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from .base import (
    BrokerAccountSnapshot,
    BrokerAdapter,
    BrokerError,
    BrokerExecutionResult,
    BrokerOrderRequest,
    BrokerValidation,
    assert_live_routing_locked,
    redact_secrets,
    require_stop_loss,
)

CTRADER_HOSTS = {"demo": "demo.ctraderapi.com", "live": "live.ctraderapi.com"}
CTRADER_PORT = 5035
_reactor_lock = threading.Lock()
_reactor_thread: threading.Thread | None = None


def ctrader_relative_price(low: int, delta: int, digits: int) -> float:
    return round((low + delta) / 100_000, digits)


def ctrader_volume_to_units(volume_lots: float, lot_size: int, minimum: int, maximum: int, step: int) -> int:
    if lot_size <= 0 or minimum <= 0 or maximum < minimum or step <= 0:
        raise BrokerError("symbol_metadata_invalid", "cTrader returned invalid lot-size or volume metadata")
    raw_units = volume_lots * lot_size
    units = round(raw_units)
    if abs(raw_units - units) > max(1e-6, lot_size * 1e-8):
        raise BrokerError("invalid_volume", "cTrader volume cannot be represented in whole broker units")
    if not minimum <= units <= maximum:
        raise BrokerError("invalid_volume", f"cTrader volume must be between {minimum} and {maximum} broker units")
    steps = (units - minimum) / step
    if abs(steps - round(steps)) > 1e-7:
        raise BrokerError("invalid_volume", f"cTrader volume does not align to the broker's {step}-unit step")
    return int(units)


class OfficialCTraderTransport:
    """Short-lived authenticated sessions on the official Twisted Open API client."""

    def __init__(self, config, credentials):
        self.config = config
        self.credentials = credentials

    def broker_symbol(self, symbol: str) -> str:
        return self.config.symbol_map.get(symbol.upper(), symbol.upper())

    def _imports(self):
        try:
            from ctrader_open_api import Client, Protobuf, TcpProtocol
            from ctrader_open_api.messages import OpenApiMessages_pb2 as messages
            from ctrader_open_api.messages import OpenApiModelMessages_pb2 as models
            from twisted.internet import defer, reactor
        except ImportError as error:
            raise BrokerError("runtime_unavailable", "cTrader Open API dependencies are not installed; install backend/requirements-brokers.txt on the broker runtime") from error
        return Client, Protobuf, TcpProtocol, messages, models, defer, reactor

    def _run(self, operation, *, outcome_unknown: bool = False):
        _Client, _Protobuf, _TcpProtocol, _messages, _models, defer, reactor = self._imports()
        global _reactor_thread
        with _reactor_lock:
            if _reactor_thread is None or not _reactor_thread.is_alive():
                _reactor_thread = threading.Thread(target=reactor.run, kwargs={"installSignalHandlers": False}, name="abutron-ctrader-reactor", daemon=True)
                _reactor_thread.start()
        future: Future = Future()
        deferred_holder = {}
        cancel_requested = threading.Event()

        def resolve(result):
            if not future.done():
                future.set_result(result)

        def reject(failure):
            if not future.done():
                future.set_exception(failure.value)

        def invoke():
            if cancel_requested.is_set():
                return
            deferred = defer.ensureDeferred(operation())
            deferred_holder["deferred"] = deferred
            deferred.addCallbacks(resolve, reject)
            if cancel_requested.is_set():
                deferred.cancel()

        reactor.callFromThread(invoke)
        try:
            return future.result(timeout=25)
        except FutureTimeoutError as error:
            cancel_requested.set()
            future.cancel()
            deferred = deferred_holder.get("deferred")
            if deferred is not None:
                reactor.callFromThread(deferred.cancel)
            raise BrokerError("outcome_unknown" if outcome_unknown else "connection_timeout", "cTrader request timed out; transport cancellation was requested", outcome_unknown=outcome_unknown) from error
        except BrokerError as error:
            raise BrokerError(error.code, redact_secrets(error.message, self.credentials), outcome_unknown=error.outcome_unknown) from error
        except Exception as error:
            raise BrokerError("outcome_unknown" if outcome_unknown else "connection_failed", redact_secrets(error, self.credentials), outcome_unknown=outcome_unknown) from error

    def _session(self, operation):
        Client, Protobuf, TcpProtocol, messages, _models, _defer, _reactor = self._imports()
        host = CTRADER_HOSTS[self.config.environment]

        async def authenticated():
            client = Client(host, CTRADER_PORT, TcpProtocol)
            client.startService()
            try:
                application = Protobuf.extract(await client.send(messages.ProtoOAApplicationAuthReq(
                    clientId=self.credentials["CLIENT_ID"], clientSecret=self.credentials["CLIENT_SECRET"],
                ), responseTimeoutInSeconds=10))
                self._expect(application, 2101)
                account_id = int(self.credentials["ACCOUNT_ID"])
                account = Protobuf.extract(await client.send(messages.ProtoOAAccountAuthReq(
                    ctidTraderAccountId=account_id, accessToken=self.credentials["ACCESS_TOKEN"],
                ), responseTimeoutInSeconds=10))
                self._expect(account, 2103)
                return await operation(client, Protobuf, messages, account_id)
            finally:
                client.stopService()

        return authenticated

    def _expect(self, payload, expected_type: int):
        if payload.payloadType == expected_type:
            return payload
        if payload.payloadType == 2142:
            raise BrokerError("broker_error", f"cTrader rejected the request: {payload.errorCode} {getattr(payload, 'description', '')}")
        raise BrokerError("protocol_error", f"Unexpected cTrader payload type {payload.payloadType}; expected {expected_type}")

    def check_connection(self) -> BrokerAccountSnapshot:
        async def operation(client, Protobuf, messages, account_id):
            response = self._expect(Protobuf.extract(await client.send(messages.ProtoOATraderReq(ctidTraderAccountId=account_id), responseTimeoutInSeconds=10)), 2122)
            trader = response.trader
            if int(trader.ctidTraderAccountId) != account_id:
                raise BrokerError("account_mismatch", "cTrader returned a different account than the authenticated account ID")
            return BrokerAccountSnapshot(
                account_id=str(account_id), environment=self.config.environment,
                broker_name=str(trader.brokerName) or self.config.broker,
                server=CTRADER_HOSTS[self.config.environment],
                balance=None, metadata={"platform": "ctrader", "balanceMinorUnits": int(trader.balance), "moneyDigits": int(trader.moneyDigits), "leverageInCents": int(trader.leverageInCents), "accountType": int(trader.accountType)},
            )
        return self._run(self._session(operation))

    async def _symbol_details(self, client, Protobuf, messages, account_id: int, symbol: str):
        symbols = self._expect(Protobuf.extract(await client.send(messages.ProtoOASymbolsListReq(ctidTraderAccountId=account_id, includeArchivedSymbols=False), responseTimeoutInSeconds=10)), 2115)
        candidates = [item for item in symbols.symbol if item.symbolName.casefold() == symbol.casefold() and item.enabled]
        if not candidates:
            raise BrokerError("symbol_unavailable", f"cTrader symbol {symbol} is unavailable or disabled")
        symbol_id = int(candidates[0].symbolId)
        details = self._expect(Protobuf.extract(await client.send(messages.ProtoOASymbolByIdReq(ctidTraderAccountId=account_id, symbolId=[symbol_id]), responseTimeoutInSeconds=10)), 2117)
        if not details.symbol:
            raise BrokerError("symbol_unavailable", f"cTrader returned no detailed metadata for {symbol}")
        return candidates[0], details.symbol[0]

    def _validation(self, light, details, volume_lots: float, reference_price: float | None, timestamp: int | None) -> BrokerValidation:
        units = ctrader_volume_to_units(volume_lots, int(details.lotSize), int(details.minVolume), int(details.maxVolume), int(details.stepVolume))
        return BrokerValidation(
            symbol=str(light.symbolName), bid=None, ask=None, reference_price=reference_price,
            estimated_notional=units * reference_price if reference_price else None,
            notional_currency="quote",
            metadata={
                "symbolId": int(light.symbolId),
                "brokerUnits": units,
                "lotSize": int(details.lotSize),
                "minVolume": int(details.minVolume),
                "maxVolume": int(details.maxVolume),
                "stepVolume": int(details.stepVolume),
                "priceType": "indicative-latest-m1-close",
                "priceTimestamp": timestamp,
                "quoteAt": datetime.fromtimestamp(float(timestamp), tz=timezone.utc).isoformat() if timestamp else None,
            },
        )

    def validate_order(self, request: BrokerOrderRequest) -> BrokerValidation:
        symbol = self.broker_symbol(request.symbol)

        async def operation(client, Protobuf, messages, account_id):
            light, details = await self._symbol_details(client, Protobuf, messages, account_id, symbol)
            now_ms = int(time.time() * 1000)
            bars = self._expect(Protobuf.extract(await client.send(messages.ProtoOAGetTrendbarsReq(
                ctidTraderAccountId=account_id, symbolId=int(light.symbolId), period=1,
                fromTimestamp=now_ms - 7 * 86_400_000, toTimestamp=now_ms, count=1,
            ), responseTimeoutInSeconds=10)), 2138)
            if not bars.trendbar:
                raise BrokerError("price_unavailable", "cTrader returned no recent indicative trend bar")
            bar = bars.trendbar[-1]
            # Open API trend bars use relative integer prices in units of 1/100000.
            close = ctrader_relative_price(int(bar.low), int(bar.deltaClose), int(details.digits))
            if close <= 0:
                raise BrokerError("price_unavailable", "cTrader returned a non-positive indicative close")
            timestamp = int(bar.utcTimestampInMinutes) * 60
            if timestamp < int(time.time()) - 900:
                raise BrokerError("price_stale", "The latest cTrader M1 reference bar is more than 15 minutes old")
            require_stop_loss(request.side, close, request.stop_loss)
            return self._validation(light, details, request.volume_lots, close, timestamp)

        return self._run(self._session(operation))

    def _order_result(self, event, models, *, duplicate: bool = False, previous_order_id: str | None = None) -> BrokerExecutionResult:
        order = getattr(event, "order", None)
        deal = getattr(event, "deal", None)
        order_id = str(getattr(order, "orderId", "") or getattr(event, "orderId", "") or previous_order_id or "")
        if previous_order_id and order_id == previous_order_id and int(getattr(event, "executionType", 0)) == int(models.ProtoOAExecutionType.ORDER_FILLED):
            status = "partially_filled"
            message = "Additional cTrader fill event for an existing order; reconcile accumulated volume"
            return BrokerExecutionResult(
                status=status, broker_order_id=order_id or None,
                broker_deal_id=str(getattr(deal, "dealId", "")) or None,
                execution_price=float(getattr(order, "executionPrice", 0) or getattr(deal, "executionPrice", 0) or 0) or None,
                executed_volume_lots=None, message=message,
                metadata={"executionType": int(event.executionType), "duplicate": duplicate, "accumulatedVolumeUnknown": True, "brokerUnitsExecuted": 0},
            )
        execution_type = int(getattr(event, "executionType", 0))
        status_by_type = {
            int(models.ProtoOAExecutionType.ORDER_ACCEPTED): "accepted",
            int(models.ProtoOAExecutionType.ORDER_FILLED): "filled",
            int(models.ProtoOAExecutionType.ORDER_PARTIAL_FILL): "partially_filled",
            int(models.ProtoOAExecutionType.ORDER_CANCELLED): "cancelled",
            int(models.ProtoOAExecutionType.ORDER_EXPIRED): "cancelled",
            int(models.ProtoOAExecutionType.ORDER_REJECTED): "rejected",
        }
        status = status_by_type.get(execution_type, "unknown")
        return BrokerExecutionResult(
            status=status, broker_order_id=order_id or None,
            broker_deal_id=str(getattr(deal, "dealId", "")) or None,
            execution_price=float(getattr(order, "executionPrice", 0) or getattr(deal, "executionPrice", 0) or 0) or None,
            executed_volume_lots=None,
            message=str(getattr(event, "errorCode", "")) or f"cTrader execution event {execution_type}",
            metadata={"executionType": execution_type, "duplicate": duplicate, "brokerUnitsExecuted": int(getattr(order, "executedVolume", 0) or getattr(deal, "volume", 0) or 0)},
        )

    def _historical_result(self, order, models, *, duplicate: bool = False) -> BrokerExecutionResult:
        status_by_order = {
            int(models.ProtoOAOrderStatus.ORDER_STATUS_ACCEPTED): "accepted",
            int(models.ProtoOAOrderStatus.ORDER_STATUS_FILLED): "filled",
            int(models.ProtoOAOrderStatus.ORDER_STATUS_REJECTED): "rejected",
            int(models.ProtoOAOrderStatus.ORDER_STATUS_CANCELLED): "cancelled",
            int(models.ProtoOAOrderStatus.ORDER_STATUS_EXPIRED): "cancelled",
        }
        return BrokerExecutionResult(
            status=status_by_order.get(int(order.orderStatus), "unknown"), broker_order_id=str(order.orderId),
            execution_price=float(getattr(order, "executionPrice", 0) or 0) or None,
            message="Existing cTrader order with this client ID; no duplicate sent" if duplicate else "cTrader order reconciled",
            metadata={"duplicate": duplicate, "orderStatus": int(order.orderStatus), "brokerUnitsExecuted": int(getattr(order, "executedVolume", 0) or 0)},
        )

    async def _find_order(self, client, Protobuf, messages, models, account_id: int, client_order_id: str):
        now_ms = int(time.time() * 1000)
        from_timestamp = now_ms - 30 * 86_400_000
        to_timestamp = now_ms + 60_000
        for _page in range(1000):
            response = self._expect(Protobuf.extract(await client.send(messages.ProtoOAOrderListReq(
                ctidTraderAccountId=account_id, fromTimestamp=from_timestamp, toTimestamp=to_timestamp,
            ), responseTimeoutInSeconds=10)), 2176)
            for order in response.order:
                if str(getattr(order, "clientOrderId", "")) == client_order_id or str(order.tradeData.label) == client_order_id:
                    return self._historical_result(order, models, duplicate=True)
            if not bool(getattr(response, "hasMore", False)):
                break
            if not response.order:
                raise BrokerError("lookup_incomplete", "cTrader indicated more order history but returned an empty page; do not submit a duplicate")
            last_timestamp = max(int(getattr(order, "utcLastUpdateTimestamp", 0) or 0) for order in response.order)
            if last_timestamp < from_timestamp or last_timestamp >= to_timestamp:
                raise BrokerError("lookup_incomplete", "cTrader order-history pagination did not advance; do not submit a duplicate")
            from_timestamp = last_timestamp + 1
        else:
            raise BrokerError("lookup_incomplete", "cTrader order-history pagination did not terminate; do not submit a duplicate")
        return None

    def submit_market_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        assert_live_routing_locked(self.config.environment, allow_live_override=self.config.live_execution_authorized)
        symbol = self.broker_symbol(request.symbol)

        async def operation(client, Protobuf, messages, account_id):
            from ctrader_open_api.messages import OpenApiModelMessages_pb2 as models
            existing = await self._find_order(client, Protobuf, messages, models, account_id, request.client_order_id)
            if existing:
                return existing
            light, details = await self._symbol_details(client, Protobuf, messages, account_id, symbol)
            now_ms = int(time.time() * 1000)
            bars = self._expect(Protobuf.extract(await client.send(messages.ProtoOAGetTrendbarsReq(
                ctidTraderAccountId=account_id, symbolId=int(light.symbolId), period=1,
                fromTimestamp=now_ms - 7 * 86_400_000, toTimestamp=now_ms, count=1,
            ), responseTimeoutInSeconds=10)), 2138)
            if not bars.trendbar:
                raise BrokerError("price_unavailable", "cTrader returned no recent indicative trend bar for SL validation")
            bar = bars.trendbar[-1]
            reference = ctrader_relative_price(int(bar.low), int(bar.deltaClose), int(details.digits))
            if reference <= 0:
                raise BrokerError("price_unavailable", "cTrader returned a non-positive indicative close")
            timestamp = int(bar.utcTimestampInMinutes) * 60
            if timestamp < int(time.time()) - 900:
                raise BrokerError("price_stale", "The latest cTrader M1 reference bar is more than 15 minutes old")
            stop_loss = require_stop_loss(request.side, reference, request.stop_loss)
            relative_sl = round(abs(reference - stop_loss) * 100_000)
            if relative_sl < 1:
                raise BrokerError("invalid_stop_loss", "Stop-loss distance is smaller than cTrader's 1-unit relative precision")
            units = ctrader_volume_to_units(request.volume_lots, int(details.lotSize), int(details.minVolume), int(details.maxVolume), int(details.stepVolume))
            try:
                message = await client.send(messages.ProtoOANewOrderReq(
                    ctidTraderAccountId=account_id, symbolId=int(light.symbolId), orderType=models.ProtoOAOrderType.MARKET,
                    tradeSide=models.ProtoOATradeSide.BUY if request.side == "buy" else models.ProtoOATradeSide.SELL,
                    volume=units, timeInForce=models.ProtoOATimeInForce.IMMEDIATE_OR_CANCEL,
                    relativeStopLoss=relative_sl,
                    label=request.client_order_id, clientOrderId=request.client_order_id,
                    comment="Abutron validated broker-demo order" if self.config.environment == "demo" else "Abutron validated order",
                ), responseTimeoutInSeconds=15)
            except Exception as error:
                raise BrokerError("outcome_unknown", redact_secrets(error, self.credentials), outcome_unknown=True) from error
            event = self._expect(Protobuf.extract(message), 2126)
            return self._order_result(event, models)

        return self._run(self._session(operation), outcome_unknown=True)

    def reconcile_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        async def operation(client, Protobuf, messages, account_id):
            from ctrader_open_api.messages import OpenApiModelMessages_pb2 as models
            existing = await self._find_order(client, Protobuf, messages, models, account_id, request.client_order_id)
            if existing:
                return replace(existing, metadata={**existing.metadata, "duplicate": False}, message="cTrader order reconciled")
            return BrokerExecutionResult(status="unknown", message="No cTrader order with this client ID was found in the 30-day lookup; do not resubmit automatically")
        return self._run(self._session(operation))


class CTraderAdapter(BrokerAdapter):
    def __init__(self, *args, transport: Any | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._transport = transport

    def _client(self):
        return self._transport or OfficialCTraderTransport(self.config, self.credentials)

    def check_connection(self) -> BrokerAccountSnapshot:
        snapshot = self._client().check_connection()
        if snapshot.environment != self.config.environment or snapshot.server != CTRADER_HOSTS[self.config.environment]:
            raise BrokerError("environment_mismatch", "cTrader connection did not use the required environment host")
        return snapshot

    def validate_order(self, request: BrokerOrderRequest) -> BrokerValidation:
        assert_live_routing_locked(self.config.environment, allow_live_override=self.config.live_execution_authorized)
        return self._client().validate_order(request)

    def submit_market_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        assert_live_routing_locked(self.config.environment, allow_live_override=self.config.live_execution_authorized)
        return self._client().submit_market_order(request)

    def reconcile_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        return self._client().reconcile_order(request)
