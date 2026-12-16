from __future__ import annotations

import importlib
from typing import Any

from abutron_risk_core.instruments import UnknownInstrumentError, normalize_symbol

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


class MT5Adapter(BrokerAdapter):
    """Official MetaTrader5 terminal API adapter; requires a Windows terminal runtime."""

    def __init__(self, *args, module: Any | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._module = module

    def _mt5(self):
        if self._module is not None:
            return self._module
        try:
            return importlib.import_module("MetaTrader5")
        except ImportError as error:
            raise BrokerError("runtime_unavailable", "MetaTrader5 is not installed. Use the official Windows MetaTrader 5 terminal/Python runtime") from error

    def _safe(self, error: object) -> str:
        return redact_secrets(error, self.credentials)

    def _initialize(self):
        mt5 = self._mt5()
        try:
            login = int(self.credentials["LOGIN"])
            parameters = {
                "login": login,
                "password": self.credentials["PASSWORD"],
                "server": self.credentials.get("SERVER") or self.config.server,
                "timeout": 60_000,
            }
            path = self.credentials.get("TERMINAL_PATH", "")
            initialized = mt5.initialize(path, **parameters) if path else mt5.initialize(**parameters)
            if not initialized:
                raise BrokerError("connection_failed", f"MT5 initialize failed: {mt5.last_error()}")
            terminal = mt5.terminal_info()
            if terminal is not None and getattr(terminal, "connected", True) is False:
                raise BrokerError("connection_failed", "MT5 terminal is not connected to the broker")
            account = mt5.account_info()
            if account is None:
                raise BrokerError("connection_failed", f"MT5 account_info unavailable: {mt5.last_error()}")
            if int(account.login) != login:
                raise BrokerError("account_mismatch", "MT5 terminal logged into a different account than configured")
            expected_mode = mt5.ACCOUNT_TRADE_MODE_DEMO if self.config.environment == "demo" else mt5.ACCOUNT_TRADE_MODE_REAL
            if int(account.trade_mode) != int(expected_mode):
                raise BrokerError("environment_mismatch", f"MT5 account trade mode does not match configured {self.config.environment} environment")
            if self.config.server and str(account.server).casefold() != self.config.server.casefold():
                raise BrokerError("server_mismatch", "MT5 terminal account server does not match the configured server")
            return mt5, account
        except BrokerError:
            mt5.shutdown()
            raise
        except Exception as error:
            mt5.shutdown()
            raise BrokerError("connection_failed", self._safe(error)) from error

    def check_connection(self) -> BrokerAccountSnapshot:
        mt5, account = self._initialize()
        try:
            equity = getattr(account, "equity", None)
            margin_free = getattr(account, "margin_free", None)
            metadata = {"tradeMode": int(account.trade_mode), "platform": "mt5"}
            if equity is not None:
                metadata["equity"] = float(equity)
            if margin_free is not None:
                metadata["marginFree"] = float(margin_free)
            return BrokerAccountSnapshot(
                account_id=str(account.login), environment=self.config.environment,
                broker_name=self.config.broker, server=str(account.server), currency=str(account.currency),
                balance=float(account.balance), metadata=metadata,
            )
        finally:
            mt5.shutdown()

    def _filling_mode(self, mt5, symbol_info) -> int:
        # SYMBOL_FILLING_MODE is a bitmask: FOK=1, IOC=2.
        return mt5.ORDER_FILLING_IOC if int(getattr(symbol_info, "filling_mode", 0)) & 2 else mt5.ORDER_FILLING_FOK

    def _prepare(self, mt5, request: BrokerOrderRequest) -> tuple[dict, BrokerValidation]:
        symbol = self.broker_symbol(request.symbol)
        if not mt5.symbol_select(symbol, True):
            raise BrokerError("symbol_unavailable", f"MT5 symbol {symbol} is unavailable")
        info = mt5.symbol_info(symbol)
        tick = mt5.symbol_info_tick(symbol)
        if info is None or tick is None:
            raise BrokerError("price_unavailable", f"MT5 has no current symbol/tick data for {symbol}")
        minimum, maximum, step = float(info.volume_min), float(info.volume_max), float(info.volume_step)
        if step <= 0 or not minimum <= request.volume_lots <= maximum:
            raise BrokerError("invalid_volume", f"MT5 volume must be between {minimum} and {maximum} lots")
        steps = (request.volume_lots - minimum) / step
        if abs(steps - round(steps)) > 1e-7:
            raise BrokerError("invalid_volume", f"MT5 volume does not align to the {step}-lot step")
        order_type = mt5.ORDER_TYPE_BUY if request.side == "buy" else mt5.ORDER_TYPE_SELL
        bid, ask = float(tick.bid), float(tick.ask)
        reference = ask if request.side == "buy" else bid
        if reference <= 0:
            raise BrokerError("price_unavailable", "MT5 returned a non-positive executable reference price")
        stop_loss = require_stop_loss(request.side, reference, request.stop_loss)
        order_request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(request.volume_lots),
            "type": order_type,
            "price": reference,
            "sl": stop_loss,
            "deviation": 10,
            "magic": 260_420_001,
            "comment": request.client_order_id,
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": self._filling_mode(mt5, info),
        }
        notional = request.volume_lots * float(info.trade_contract_size) * reference
        account = mt5.account_info()
        metadata: dict = {
            "volumeMin": minimum,
            "volumeMax": maximum,
            "volumeStep": step,
            "contractSize": float(info.trade_contract_size),
            "notionalBasis": "lots × contract size × executable reference price; estimate only",
        }
        raw_offset = self.credentials.get("SERVER_UTC_OFFSET_SECONDS", "").strip()
        if not raw_offset:
            if self.config.environment == "live":
                raise BrokerError(
                    "invalid_config",
                    "SERVER_UTC_OFFSET_SECONDS is required for live MT5 accounts (integer 0..50400 seconds)",
                )
            server_utc_offset = 0
        else:
            try:
                server_utc_offset = int(raw_offset)
            except ValueError as error:
                raise BrokerError("invalid_config", "SERVER_UTC_OFFSET_SECONDS must be an integer number of seconds") from error
            if server_utc_offset < 0 or server_utc_offset > 14 * 3600:
                raise BrokerError(
                    "invalid_config",
                    "SERVER_UTC_OFFSET_SECONDS must be between 0 and 50400 seconds (negative offsets cannot be used because they shift stale quotes forward)",
                )
        metadata["serverUtcOffsetSeconds"] = server_utc_offset
        metadata["serverUtcOffsetConfigured"] = bool(raw_offset)
        tick_time = getattr(tick, "time", None)
        if isinstance(tick_time, (int, float)) and tick_time > 0:
            from datetime import datetime, timezone
            metadata["quoteAt"] = datetime.fromtimestamp(float(tick_time) - server_utc_offset, tz=timezone.utc).isoformat()
            metadata["quoteTimestampBasis"] = "utc-adjusted" if raw_offset else "mt5-tick-time-assume-utc"
        copy_rates = getattr(mt5, "copy_rates_from_pos", None)
        timeframe_d1 = getattr(mt5, "TIMEFRAME_D1", None)
        if callable(copy_rates) and timeframe_d1 is not None:
            from datetime import datetime, timezone
            rates = copy_rates(symbol, timeframe_d1, 0, 61)
            if rates is not None and len(rates) >= 20:
                ratios: list[float] = []
                for idx in range(1, len(rates)):
                    prev_close = float(rates[idx - 1]["close"])
                    high = float(rates[idx]["high"])
                    low = float(rates[idx]["low"])
                    if prev_close > 0:
                        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
                        ratios.append(tr / prev_close)
                if len(ratios) >= 15:
                    ratios.sort()
                    p90_idx = min(len(ratios) - 1, int(0.9 * (len(ratios) - 1)))
                    bar_time = rates[-1]["time"]
                    metadata["p90DailyVol"] = float(ratios[p90_idx])
                    metadata["volBarTime"] = datetime.fromtimestamp(float(bar_time) - server_utc_offset, tz=timezone.utc).isoformat()
                    if metadata.get("quoteAt") or metadata.get("volBarTime"):
                        metadata["volAt"] = metadata.get("quoteAt") or metadata["volBarTime"]

        def _parse_exposure(item: Any, *, is_pending: bool) -> dict:
            raw_sym = str(getattr(item, "symbol", "")).upper()
            try:
                canon_sym = normalize_symbol(raw_sym)
            except UnknownInstrumentError:
                canon_sym = raw_sym
            vol = float(getattr(item, "volume_current", None) or getattr(item, "volume", 0) or 0)
            if is_pending and vol <= 0:
                vol = float(getattr(item, "volume_initial", 0) or 0)
            entry = float(getattr(item, "price_open", 0) or 0)
            sl = float(getattr(item, "sl", 0) or 0)
            side_code = int(getattr(item, "type", 0))
            side = "buy" if side_code % 2 == 0 else "sell"
            item_info = mt5.symbol_info(raw_sym)
            contract_sz = float(getattr(item_info, "trade_contract_size", 0) or 0) if item_info else 0.0
            notional_quote = vol * contract_sz * entry if contract_sz > 0 and entry > 0 else None
            stop_risk_usd = None
            if sl > 0 and entry > 0 and contract_sz > 0 and canon_sym.endswith("USD"):
                stop_risk_usd = abs(entry - sl) * contract_sz * vol
            elif sl > 0 and entry > 0 and contract_sz > 0 and canon_sym.startswith("USD") and len(canon_sym) == 6:
                stop_risk_usd = (abs(entry - sl) / entry) * contract_sz * vol
            notional_usd = (
                notional_quote
                if canon_sym.endswith("USD")
                else (vol * contract_sz if canon_sym.startswith("USD") and len(canon_sym) == 6 and contract_sz > 0 else None)
            )
            return {
                "symbol": raw_sym,
                "side": side,
                "volume_lots": vol,
                "notional_usd": notional_usd,
                "stop_risk_usd": stop_risk_usd,
                "p90_daily_vol": None,
                "magic": int(getattr(item, "magic", 0) or 0),
                "kind": "pending" if is_pending else "position",
            }

        positions_get = getattr(mt5, "positions_get", None)
        if callable(positions_get):
            raw_positions = positions_get()
            if raw_positions is None:
                metadata["openPositionsUnknown"] = True
            else:
                metadata["openPositions"] = [_parse_exposure(pos, is_pending=False) for pos in raw_positions]
        else:
            metadata["openPositionsUnknown"] = True
        orders_get = getattr(mt5, "orders_get", None)
        if callable(orders_get):
            raw_pending = orders_get()
            if raw_pending is None:
                metadata["pendingOrdersUnknown"] = True
            else:
                metadata["pendingOrders"] = [_parse_exposure(ord_item, is_pending=True) for ord_item in raw_pending]
        else:
            metadata["pendingOrdersUnknown"] = True
        history_deals_get = getattr(mt5, "history_deals_get", None)
        if not callable(history_deals_get) or account is None or getattr(account, "balance", None) is None:
            metadata["historyDealsUnknown"] = True
        else:
            from datetime import datetime, timedelta, timezone
            now_utc = datetime.now(timezone.utc)
            day_start_utc = now_utc.replace(hour=0, minute=0, second=0, microsecond=0)
            offset_td = timedelta(seconds=server_utc_offset)
            raw_deals = history_deals_get(day_start_utc + offset_td, now_utc + offset_td + timedelta(seconds=60))
            if raw_deals is None:
                metadata["historyDealsUnknown"] = True
            else:
                trade_pnl = 0.0
                cash_flows = 0.0
                balance_deals: list[dict[str, Any]] = []
                deals_complete = True
                for deal in raw_deals:
                    deal_type = int(getattr(deal, "type", -1))
                    d_profit = float(getattr(deal, "profit", 0) or 0)
                    d_swap = float(getattr(deal, "swap", 0) or 0)
                    d_comm = float(getattr(deal, "commission", 0) or 0)
                    d_fee = float(getattr(deal, "fee", 0) or 0)
                    if deal_type == 2:  # DEAL_TYPE_BALANCE (deposit / withdrawal)
                        net_amt = d_profit + d_comm + d_fee
                        cash_flows += net_amt
                        deal_time = getattr(deal, "time", None)
                        if isinstance(deal_time, (int, float)) and not isinstance(deal_time, bool) and deal_time > 0:
                            deal_at = datetime.fromtimestamp(float(deal_time) - server_utc_offset, tz=timezone.utc).isoformat()
                            balance_deals.append({"at": deal_at, "amount": net_amt})
                        elif net_amt != 0:
                            deals_complete = False
                    elif deal_type in (0, 1):  # DEAL_TYPE_BUY / DEAL_TYPE_SELL
                        trade_pnl += d_profit + d_swap + d_comm + d_fee
                implied_start = float(account.balance) - trade_pnl - cash_flows
                if implied_start > 0 and deals_complete:
                    metadata["historyDayStartBalance"] = implied_start
                    metadata["historyNetCashFlowsToday"] = cash_flows
                    metadata["historyBalanceDeals"] = balance_deals
                else:
                    metadata["historyDealsUnknown"] = True
        validation = BrokerValidation(
            symbol=symbol, bid=bid, ask=ask, reference_price=reference,
            estimated_notional=notional, notional_currency=str(getattr(account, "currency", "")),
            metadata=metadata,
        )
        return order_request, validation

    def validate_order(self, request: BrokerOrderRequest) -> BrokerValidation:
        assert_live_routing_locked(self.config.environment, allow_live_override=self.config.live_execution_authorized)
        mt5, _account = self._initialize()
        try:
            order_request, validation = self._prepare(mt5, request)
            checked = mt5.order_check(order_request)
            if checked is None:
                raise BrokerError("validation_failed", f"MT5 order_check failed: {mt5.last_error()}")
            if int(checked.retcode) not in {0, int(mt5.TRADE_RETCODE_DONE)}:
                raise BrokerError("order_rejected", f"MT5 order_check rejected the intent: {checked.comment} ({checked.retcode})")
            metadata = {**validation.metadata, "checkRetcode": int(checked.retcode), "checkComment": str(checked.comment), "estimatedMargin": float(getattr(checked, "margin", 0))}
            return BrokerValidation(**{**validation.__dict__, "metadata": metadata})
        except BrokerError:
            raise
        except Exception as error:
            raise BrokerError("validation_failed", self._safe(error)) from error
        finally:
            mt5.shutdown()

    def _find_order(self, mt5, client_order_id: str):
        try:
            active = mt5.orders_get()
            history = mt5.history_orders_get()
            if active is None or history is None:
                raise BrokerError("outcome_unknown", f"MT5 order lookup failed; do not submit a duplicate: {mt5.last_error()}", outcome_unknown=True)
            matches = [order for order in (*active, *history) if str(getattr(order, "comment", "")) == client_order_id]
            return matches[-1] if matches else None
        except BrokerError:
            raise
        except Exception as error:
            raise BrokerError("reconciliation_failed", self._safe(error)) from error

    def _existing_result(self, order) -> BrokerExecutionResult:
        mt5 = self._mt5()
        state = int(getattr(order, "state", -1))
        filled_states = {int(getattr(mt5, name, -100 - index)) for index, name in enumerate(("ORDER_STATE_FILLED",))}
        rejected_states = {int(getattr(mt5, name, -200 - index)) for index, name in enumerate(("ORDER_STATE_REJECTED", "ORDER_STATE_CANCELED", "ORDER_STATE_EXPIRED"))}
        initial_volume = float(getattr(order, "volume_initial", 0) or 0)
        remaining_volume = float(getattr(order, "volume_current", 0) or 0)
        executed_volume = max(0.0, initial_volume - remaining_volume) if initial_volume else None
        if state in filled_states:
            status = "filled"
        elif state in rejected_states:
            status = "rejected" if state == int(getattr(mt5, "ORDER_STATE_REJECTED", -1)) else "cancelled"
        elif executed_volume:
            status = "partially_filled"
        else:
            status = "accepted"
        return BrokerExecutionResult(
            status=status, broker_order_id=str(getattr(order, "ticket", "")) or None,
            execution_price=float(getattr(order, "price_current", 0) or 0) or None,
            executed_volume_lots=executed_volume,
            message="Existing MT5 order with the same client order ID; no duplicate sent",
            metadata={"duplicate": True, "state": state},
        )

    def submit_market_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        assert_live_routing_locked(self.config.environment, allow_live_override=self.config.live_execution_authorized)
        mt5, _account = self._initialize()
        send_started = False
        try:
            existing = self._find_order(mt5, request.client_order_id)
            if existing is not None:
                return self._existing_result(existing)
            order_request, _validation = self._prepare(mt5, request)
            checked = mt5.order_check(order_request)
            if checked is None or int(checked.retcode) not in {0, int(mt5.TRADE_RETCODE_DONE)}:
                message = mt5.last_error() if checked is None else f"{checked.comment} ({checked.retcode})"
                raise BrokerError("order_rejected", f"MT5 pre-send check rejected the intent: {message}")
            send_started = True
            try:
                result = mt5.order_send(order_request)
            except Exception as error:
                raise BrokerError("outcome_unknown", self._safe(error), outcome_unknown=True) from error
            if result is None:
                raise BrokerError("outcome_unknown", f"MT5 order_send returned no result: {mt5.last_error()}", outcome_unknown=True)
            retcode = int(result.retcode)
            common = {
                "broker_order_id": str(getattr(result, "order", "")) or None,
                "broker_deal_id": str(getattr(result, "deal", "")) or None,
                "execution_price": float(getattr(result, "price", 0) or 0) or None,
                "executed_volume_lots": float(getattr(result, "volume", 0) or 0) or None,
                "message": str(getattr(result, "comment", "")),
                "metadata": {"retcode": retcode, "requestId": int(getattr(result, "request_id", 0) or 0)},
            }
            if retcode == int(mt5.TRADE_RETCODE_DONE):
                return BrokerExecutionResult(status="filled", **common)
            if retcode == int(mt5.TRADE_RETCODE_DONE_PARTIAL):
                return BrokerExecutionResult(status="partially_filled", **common)
            if retcode == int(mt5.TRADE_RETCODE_PLACED):
                return BrokerExecutionResult(status="accepted", **common)
            return BrokerExecutionResult(status="rejected", **common)
        except BrokerError as error:
            if send_started and not error.outcome_unknown and error.code not in {"order_rejected"}:
                error.outcome_unknown = True
            raise
        except Exception as error:
            raise BrokerError("outcome_unknown" if send_started else "submission_failed", self._safe(error), outcome_unknown=send_started) from error
        finally:
            mt5.shutdown()

    def reconcile_order(self, request: BrokerOrderRequest) -> BrokerExecutionResult:
        mt5, _account = self._initialize()
        try:
            existing = self._find_order(mt5, request.client_order_id)
            if existing is None:
                return BrokerExecutionResult(status="unknown", message="No MT5 order with this client ID was found; do not resubmit automatically")
            return self._existing_result(existing)
        finally:
            mt5.shutdown()
