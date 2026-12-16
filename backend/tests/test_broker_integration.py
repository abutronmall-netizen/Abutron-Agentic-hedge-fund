from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import BrokerOrder
from app.services import broker as broker_service
from app.services.brokers.base import (
    BrokerAccountSnapshot,
    BrokerError,
    BrokerExecutionResult,
    BrokerOrderRequest,
    BrokerValidation,
)
from app.services.brokers.ctrader import CTraderAdapter, OfficialCTraderTransport, ctrader_relative_price, ctrader_volume_to_units
from app.services.brokers.mt5 import MT5Adapter


def account_payload(**overrides):
    payload = {
        "alias": "FP demo cTrader",
        "broker": "fp_markets",
        "platform": "ctrader",
        "environment": "demo",
        "server": "",
        "credentialSecretRef": "TEST_BROKER_DEMO",
        "symbolMap": {"EURUSD": "EURUSD"},
        "maxOrderVolumeLots": 0.1,
        "maxOrderNotional": 250,
        "maxDailyOrders": 2,
    }
    payload.update(overrides)
    return payload


def order_payload(**overrides):
    payload = {"clientOrderId": "client-demo-0001", "symbol": "EURUSD", "side": "buy", "volumeLots": 0.01, "stopLoss": 1.095}
    payload.update(overrides)
    return payload


class FakeAdapter:
    def __init__(self, environment="demo"):
        self.environment = environment
        self.validate_calls = 0
        self.submit_calls = 0
        self.reconcile_calls = 0
        self.reconcile_result = None
        self.unknown_on_submit = False

    def check_connection(self):
        return BrokerAccountSnapshot(account_id="123456", environment=self.environment, broker_name="FP Markets", server="demo.ctraderapi.com", currency="USD", balance=10_000, metadata={"mock": True})

    def validate_order(self, request):
        self.validate_calls += 1
        return BrokerValidation(symbol=request.symbol, bid=1.09, ask=1.1, reference_price=1.1, estimated_notional=request.volume_lots * 1000, notional_currency="USD", metadata={"lotSize": 100_000, "mock": True})

    def submit_market_order(self, request):
        self.submit_calls += 1
        if self.unknown_on_submit:
            raise BrokerError("outcome_unknown", "Mock transport timeout after send", outcome_unknown=True)
        return BrokerExecutionResult(status="filled", broker_order_id="broker-42", broker_deal_id="deal-42", execution_price=1.1, executed_volume_lots=request.volume_lots, metadata={"mock": True})

    def reconcile_order(self, request):
        self.reconcile_calls += 1
        return self.reconcile_result or BrokerExecutionResult(status="filled", broker_order_id="broker-42", broker_deal_id="deal-42", execution_price=1.1, executed_volume_lots=request.volume_lots, metadata={"reconciled": True})


def enable_demo(monkeypatch, fake):
    monkeypatch.setattr(broker_service, "settings", replace(settings, broker_demo_execution_enabled=True))
    monkeypatch.setattr(broker_service, "_adapter", lambda _account: fake)
    monkeypatch.setattr(broker_service, "missing_credential_keys", lambda _account: [])


def test_broker_demo_lifecycle_is_idempotent_and_audited(client, monkeypatch):
    fake = FakeAdapter()
    enable_demo(monkeypatch, fake)
    capabilities = client.get("/api/v1/brokers/capabilities").json()
    assert capabilities["liveRoutingLocked"] is True and capabilities["autonomousBrokerRouting"] is False
    assert set(capabilities["platforms"]) == {"mt5", "ctrader"}
    assert client.post("/api/v1/brokers/accounts", headers={"X-Demo-Role": "analyst"}, json=account_payload()).status_code == 403
    created = client.post("/api/v1/brokers/accounts", json=account_payload())
    assert created.status_code == 201, created.text
    account = created.json()
    assert account["routingEnabled"] is False and account["liveRoutingLocked"] is True
    assert account["credentialSecretRef"] == "TEST_BROKER_DEMO"
    assert "credentials" not in account and "credentialValues" not in account
    assert isinstance(account["missingCredentialKeys"], list)

    checked = client.post(f"/api/v1/brokers/accounts/{account['id']}/check")
    assert checked.status_code == 200 and checked.json()["connected"] is True
    assert client.post(f"/api/v1/brokers/accounts/{account['id']}/routing", json={"enabled": True}).status_code == 200
    validated = client.post(f"/api/v1/brokers/accounts/{account['id']}/orders/validate", json=order_payload())
    assert validated.status_code == 201, validated.text
    intent = validated.json()
    assert intent["status"] == "validated" and intent["externalOrderSent"] is False
    repeated = client.post(f"/api/v1/brokers/accounts/{account['id']}/orders/validate", json=order_payload())
    assert repeated.json()["id"] == intent["id"] and fake.validate_calls == 1
    conflict = client.post(f"/api/v1/brokers/accounts/{account['id']}/orders/validate", json=order_payload(side="sell"))
    assert conflict.status_code == 409

    assert client.post(f"/api/v1/brokers/orders/{intent['id']}/submit", json={"confirmation": "wrong"}).status_code == 422
    submitted = client.post(f"/api/v1/brokers/orders/{intent['id']}/submit", json={"confirmation": "SEND DEMO ORDER"})
    assert submitted.status_code == 200, submitted.text
    filled = submitted.json()
    assert filled["status"] == "filled" and filled["externalOrderSent"] is True and filled["liveOrderSent"] is False
    assert filled["brokerOrderId"] == "broker-42"
    assert client.post(f"/api/v1/brokers/orders/{intent['id']}/submit", json={"confirmation": "SEND DEMO ORDER"}).json()["id"] == intent["id"]
    assert fake.submit_calls == 1
    reconciled = client.post(f"/api/v1/brokers/orders/{intent['id']}/reconcile")
    assert reconciled.status_code == 200 and reconciled.json()["status"] == "filled"
    assert fake.reconcile_calls == 1
    fake.reconcile_result = BrokerExecutionResult(status="unknown", message="Mock incomplete history")
    preserved = client.post(f"/api/v1/brokers/orders/{intent['id']}/reconcile")
    assert preserved.status_code == 200 and preserved.json()["status"] == "filled"
    assert len(client.get("/api/v1/brokers/orders").json()) == 1
    assert client.get("/api/v1/audit/verify").json()["valid"] is True


def test_unknown_submission_requires_reconciliation_and_recovery_does_not_retry(client, monkeypatch):
    fake = FakeAdapter()
    fake.unknown_on_submit = True
    enable_demo(monkeypatch, fake)
    account = client.post("/api/v1/brokers/accounts", json=account_payload()).json()
    client.post(f"/api/v1/brokers/accounts/{account['id']}/check")
    client.post(f"/api/v1/brokers/accounts/{account['id']}/routing", json={"enabled": True})
    intent = client.post(f"/api/v1/brokers/accounts/{account['id']}/orders/validate", json=order_payload()).json()
    unknown = client.post(f"/api/v1/brokers/orders/{intent['id']}/submit", json={"confirmation": "SEND DEMO ORDER"})
    assert unknown.status_code == 200
    assert unknown.json()["status"] == "unknown" and unknown.json()["externalOrderSent"] is None
    retry = client.post(f"/api/v1/brokers/orders/{intent['id']}/submit", json={"confirmation": "SEND DEMO ORDER"})
    assert retry.status_code == 409 and fake.submit_calls == 1

    db = SessionLocal()
    order = db.get(BrokerOrder, intent["id"])
    order.status = "submitting"
    order.updated_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    db.commit()
    assert broker_service.recover_interrupted_broker_orders(db) == 1
    db.refresh(order)
    assert order.status == "unknown" and order.external_order_sent is None
    db.close()
    fake.reconcile_result = BrokerExecutionResult(status="filled", broker_order_id="broker-42", execution_price=1.1, metadata={"brokerUnitsExecuted": 1000})
    reconciled = client.post(f"/api/v1/brokers/orders/{intent['id']}/reconcile")
    assert reconciled.status_code == 200 and reconciled.json()["status"] == "filled"
    assert reconciled.json()["executedVolumeLots"] == pytest.approx(0.01)
    assert fake.submit_calls == 1


def test_live_lock_workspace_isolation_and_emergency_stop(client, monkeypatch):
    fake = FakeAdapter(environment="live")
    enable_demo(monkeypatch, fake)
    live = client.post("/api/v1/brokers/accounts", json=account_payload(alias="IC live read-only", broker="ic_markets", environment="live")).json()
    assert live["status"] == "live_locked"
    checked = client.post(f"/api/v1/brokers/accounts/{live['id']}/check")
    assert checked.status_code == 200 and checked.json()["status"] == "connected_live_read_only"
    assert client.post(f"/api/v1/brokers/accounts/{live['id']}/routing", json={"enabled": True}).status_code == 423
    assert client.post(f"/api/v1/brokers/accounts/{live['id']}/orders/validate", json=order_payload()).status_code == 423

    beta = {"X-Workspace": "beta-lab"}
    assert client.get("/api/v1/brokers/accounts", headers=beta).json() == []
    assert client.post(f"/api/v1/brokers/accounts/{live['id']}/check", headers=beta).status_code == 404

    demo_fake = FakeAdapter()
    monkeypatch.setattr(broker_service, "_adapter", lambda _account: demo_fake)
    demo = client.post("/api/v1/brokers/accounts", json=account_payload()).json()
    client.post(f"/api/v1/brokers/accounts/{demo['id']}/check")
    client.post(f"/api/v1/brokers/accounts/{demo['id']}/routing", json={"enabled": True})
    assert client.post("/api/v1/risk/emergency-stop").status_code == 200
    stopped = client.get("/api/v1/brokers/accounts").json()
    assert next(item for item in stopped if item["id"] == demo["id"])["configuredRoutingFlag"] is False
    assert client.post(f"/api/v1/brokers/accounts/{demo['id']}/routing", json={"enabled": True}).status_code == 409


def test_missing_credentials_fail_without_calling_adapter(client):
    created = client.post("/api/v1/brokers/accounts", json=account_payload(credentialSecretRef="DEFINITELY_MISSING_BROKER")).json()
    response = client.post(f"/api/v1/brokers/accounts/{created['id']}/check")
    assert response.status_code == 422 and "Missing server-side" in response.json()["detail"]
    persisted = client.get("/api/v1/brokers/accounts").json()[0]
    assert persisted["status"] == "configuration_required"
    assert set(persisted["missingCredentialKeys"]) == {"CLIENT_ID", "CLIENT_SECRET", "ACCESS_TOKEN", "ACCOUNT_ID"}


def connection_config(environment="demo", platform="ctrader"):
    from app.services.brokers.base import BrokerConnectionConfig
    return BrokerConnectionConfig(id="broker_test", workspace="alpha-lab", alias="Test account", broker="fp_markets", platform=platform, environment=environment, server="Demo-Server" if platform == "mt5" else "", credential_secret_ref="TEST_BROKER", symbol_map={})


def test_broker_account_platform_server_contract(client):
    ctrader_custom_host = client.post("/api/v1/brokers/accounts", json=account_payload(server="unapproved.example.com"))
    assert ctrader_custom_host.status_code == 422
    mt5_missing_server = client.post("/api/v1/brokers/accounts", json=account_payload(platform="mt5", server=""))
    assert mt5_missing_server.status_code == 422
    mt5 = client.post("/api/v1/brokers/accounts", json=account_payload(platform="mt5", server="FPMarkets-Demo"))
    assert mt5.status_code == 201 and mt5.json()["server"] == "FPMarkets-Demo"


def test_adapter_level_live_lock_runs_before_transport():
    class NoTransport:
        def submit_market_order(self, _request):
            raise AssertionError("Transport must not be called")

    request = BrokerOrderRequest(client_order_id="client-live-0001", symbol="EURUSD", side="buy", volume_lots=0.01)
    ctrader = CTraderAdapter(connection_config("live"), {}, transport=NoTransport())
    with pytest.raises(BrokerError, match="hard-locked"):
        ctrader.validate_order(request)
    with pytest.raises(BrokerError, match="hard-locked"):
        ctrader.submit_market_order(request)
    mt5 = MT5Adapter(connection_config("live", "mt5"), {}, module=NoTransport())
    with pytest.raises(BrokerError, match="hard-locked"):
        mt5.validate_order(request)
    with pytest.raises(BrokerError, match="hard-locked"):
        mt5.submit_market_order(request)


def test_ctrader_volume_conversion_and_host_verification():
    assert ctrader_relative_price(110_000, 20, 5) == 1.1002
    assert ctrader_volume_to_units(0.01, 100_000, 1000, 1_000_000, 1000) == 1000
    with pytest.raises(BrokerError, match="step"):
        ctrader_volume_to_units(0.011, 100_000, 1000, 1_000_000, 1000)

    class WrongHost(FakeAdapter):
        def check_connection(self):
            return BrokerAccountSnapshot(account_id="1", environment="demo", broker_name="FP", server="live.ctraderapi.com")

    with pytest.raises(BrokerError, match="required environment host"):
        CTraderAdapter(connection_config(), {}, transport=WrongHost()).check_connection()


@pytest.mark.parametrize(("environment", "host"), [("demo", "demo.ctraderapi.com"), ("live", "live.ctraderapi.com")])
def test_ctrader_mocked_application_account_authentication(environment, host):
    def message_type(name):
        return type(name, (), {"__init__": lambda self, **kwargs: self.__dict__.update(kwargs)})

    messages = SimpleNamespace(**{name: message_type(name) for name in ("ProtoOAApplicationAuthReq", "ProtoOAAccountAuthReq", "ProtoOATraderReq")})

    class Client:
        last = None

        def __init__(self, connected_host, port, _protocol):
            self.host = connected_host
            self.port = port
            self.requests = []
            self.stopped = False
            Client.last = self

        def startService(self):
            return None

        def stopService(self):
            self.stopped = True

        async def send(self, request, **_kwargs):
            self.requests.append(request)
            name = type(request).__name__
            if name == "ProtoOAApplicationAuthReq":
                return SimpleNamespace(payloadType=2101)
            if name == "ProtoOAAccountAuthReq":
                return SimpleNamespace(payloadType=2103)
            trader = SimpleNamespace(ctidTraderAccountId=123, brokerName="FP Markets", balance=100_000, moneyDigits=2, leverageInCents=10_000, accountType=0)
            return SimpleNamespace(payloadType=2122, trader=trader)

    transport = OfficialCTraderTransport(connection_config(environment), {"CLIENT_ID": "app", "CLIENT_SECRET": "secret", "ACCESS_TOKEN": "token", "ACCOUNT_ID": "123"})
    transport._imports = lambda: (Client, SimpleNamespace(extract=lambda value: value), object(), messages, SimpleNamespace(), None, None)
    transport._run = lambda operation, **_kwargs: asyncio.run(operation())
    snapshot = transport.check_connection()
    assert snapshot.account_id == "123" and snapshot.server == host
    client = Client.last
    assert client.host == host and client.port == 5035 and client.stopped is True
    assert [type(request).__name__ for request in client.requests] == ["ProtoOAApplicationAuthReq", "ProtoOAAccountAuthReq", "ProtoOATraderReq"]
    assert client.requests[0].clientSecret == "secret" and client.requests[1].accessToken == "token"
    assert client.requests[1].ctidTraderAccountId == 123


def test_ctrader_history_paginates_before_allowing_submission():
    class OrderListRequest:
        def __init__(self, **kwargs):
            self.__dict__.update(kwargs)

    def order(client_id, timestamp):
        return SimpleNamespace(orderId="42", clientOrderId=client_id, tradeData=SimpleNamespace(label=client_id), orderStatus=2, executionPrice=1.1, executedVolume=1000, utcLastUpdateTimestamp=timestamp)

    class Client:
        def __init__(self):
            self.requests = []

        async def send(self, request, **_kwargs):
            self.requests.append(request)
            if len(self.requests) == 1:
                return SimpleNamespace(payloadType=2176, order=[order("other", request.fromTimestamp + 100)], hasMore=True)
            return SimpleNamespace(payloadType=2176, order=[order("client-page-two", request.fromTimestamp + 100)], hasMore=False)

    client = Client()
    transport = OfficialCTraderTransport(connection_config(), {})
    messages = SimpleNamespace(ProtoOAOrderListReq=OrderListRequest)
    protobuf = SimpleNamespace(extract=lambda value: value)
    models = SimpleNamespace(ProtoOAOrderStatus=SimpleNamespace(ORDER_STATUS_ACCEPTED=1, ORDER_STATUS_FILLED=2, ORDER_STATUS_REJECTED=3, ORDER_STATUS_CANCELLED=4, ORDER_STATUS_EXPIRED=5))
    result = asyncio.run(transport._find_order(client, protobuf, messages, models, 123, "client-page-two"))
    assert result is not None and result.status == "filled" and result.metadata["duplicate"] is True
    assert len(client.requests) == 2 and client.requests[1].fromTimestamp == client.requests[0].fromTimestamp + 101


def test_ctrader_additional_fill_does_not_claim_final_fill():
    transport = OfficialCTraderTransport(connection_config(), {})
    models = SimpleNamespace(ProtoOAExecutionType=SimpleNamespace(ORDER_ACCEPTED=2, ORDER_FILLED=3, ORDER_PARTIAL_FILL=4, ORDER_CANCELLED=5, ORDER_EXPIRED=6, ORDER_REJECTED=7))
    event = SimpleNamespace(executionType=3, order=SimpleNamespace(orderId=42, executionPrice=1.1, executedVolume=500), deal=SimpleNamespace(dealId=43, executionPrice=1.1, volume=500), errorCode="")
    result = transport._order_result(event, models, previous_order_id="42")
    assert result.status == "partially_filled"
    assert result.broker_order_id == "42" and result.metadata["accumulatedVolumeUnknown"] is True


class FakeMT5:
    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_REAL = 2
    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1
    TRADE_ACTION_DEAL = 1
    ORDER_TIME_GTC = 0
    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010
    TRADE_RETCODE_PLACED = 10008
    ORDER_STATE_FILLED = 4
    ORDER_STATE_REJECTED = 5
    ORDER_STATE_CANCELED = 6
    ORDER_STATE_EXPIRED = 7

    def __init__(self):
        self.sent = []
        self.history = []

    def initialize(self, **_kwargs): return True
    def shutdown(self): return None
    def last_error(self): return (0, "ok")
    def terminal_info(self): return SimpleNamespace(connected=True)
    def account_info(self): return SimpleNamespace(login=123, trade_mode=0, server="Demo-Server", currency="USD", balance=10_000)
    def symbol_select(self, _symbol, _enabled): return True
    def symbol_info(self, _symbol): return SimpleNamespace(volume_min=0.01, volume_max=10, volume_step=0.01, trade_contract_size=100_000, filling_mode=2)
    def symbol_info_tick(self, _symbol): return SimpleNamespace(bid=1.1, ask=1.1002)
    def order_check(self, _request): return SimpleNamespace(retcode=0, comment="OK", margin=1.1)
    def orders_get(self): return []
    def history_orders_get(self): return self.history

    def order_send(self, request):
        self.sent.append(request)
        return SimpleNamespace(retcode=self.TRADE_RETCODE_DONE, order=42, deal=43, price=request["price"], volume=request["volume"], comment="filled", request_id=7)


def test_mt5_contract_validates_account_and_deduplicates_orders():
    module = FakeMT5()
    credentials = {"LOGIN": "123", "PASSWORD": "secret", "SERVER": "Demo-Server"}
    adapter = MT5Adapter(connection_config(platform="mt5"), credentials, module=module)
    snapshot = adapter.check_connection()
    assert snapshot.account_id == "123" and snapshot.environment == "demo"
    request = BrokerOrderRequest(client_order_id="client-mt5-0001", symbol="EURUSD", side="buy", volume_lots=0.01, stop_loss=1.095)
    validation = adapter.validate_order(request)
    assert validation.reference_price == 1.1002 and validation.estimated_notional == pytest.approx(1100.2)
    result = adapter.submit_market_order(request)
    assert result.status == "filled" and result.broker_order_id == "42"
    assert module.sent[0]["comment"] == request.client_order_id
    assert module.sent[0]["sl"] == pytest.approx(1.095)

    module.history = [SimpleNamespace(comment=request.client_order_id, ticket=42, state=module.ORDER_STATE_FILLED, price_current=1.1, volume_current=0)]
    duplicate = adapter.submit_market_order(request)
    assert duplicate.metadata["duplicate"] is True and len(module.sent) == 1


def test_mt5_rejects_account_environment_mismatch():
    module = FakeMT5()
    adapter = MT5Adapter(connection_config("live", "mt5"), {"LOGIN": "123", "PASSWORD": "secret", "SERVER": "Demo-Server"}, module=module)
    with pytest.raises(BrokerError, match="does not match"):
        adapter.check_connection()
