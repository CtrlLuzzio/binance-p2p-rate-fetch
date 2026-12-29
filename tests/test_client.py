from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import requests

import binance_p2p_rate_fetch.client as client_module
from binance_p2p_rate_fetch import (
    BinanceNetworkError,
    BinanceNoOffersError,
    BinanceParseError,
    BinanceValidationError,
    fetch_p2p_snapshot,
    fetch_trade_methods,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


class FakeResponse:
    def __init__(
        self,
        status_code: int,
        payload: Any = None,
        *,
        invalid_json: bool = False,
    ) -> None:
        self.status_code = status_code
        self._payload = payload
        self._invalid_json = invalid_json

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        if self._invalid_json:
            raise ValueError("Expecting value")
        return self._payload


def test_fetch_both_sides_forwards_filters_and_parses_real_fixtures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buy_json = json.loads((FIXTURES_DIR / "adv_search_buy.json").read_text(encoding="utf-8"))
    sell_json = json.loads((FIXTURES_DIR / "adv_search_sell.json").read_text(encoding="utf-8"))
    recorded_bodies: list[dict[str, Any]] = []

    def fake_request(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        assert method == "POST"
        body = kwargs["json"]
        recorded_bodies.append(body)
        if body["tradeType"] == "BUY":
            return FakeResponse(200, buy_json)
        return FakeResponse(200, sell_json)

    monkeypatch.setattr(client_module.requests.Session, "request", fake_request)

    snapshot = fetch_p2p_snapshot(
        asset="usdt",
        fiat="ves",
        side="both",
        pay_types=[" PagoMovil ", "Banesco", "PagoMovil"],
        amount=100000,
        merchant_only=False,
        rows=20,
    )

    assert len(recorded_bodies) == 2
    assert [b["tradeType"] for b in recorded_bodies] == ["BUY", "SELL"]
    assert recorded_bodies[0]["asset"] == "USDT"
    assert recorded_bodies[0]["fiat"] == "VES"
    assert recorded_bodies[0]["payTypes"] == ["PagoMovil", "Banesco"]
    assert recorded_bodies[0]["transAmount"] == "100000"
    assert recorded_bodies[0]["publisherType"] is None

    assert snapshot.buy is not None
    assert snapshot.sell is not None
    assert snapshot.mid_price is not None
    assert snapshot.mid_price > Decimal(0)


def test_fetch_retries_on_timeout_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    buy_json = json.loads((FIXTURES_DIR / "adv_search_buy.json").read_text(encoding="utf-8"))
    attempts = 0
    sleeps: list[float] = []

    def fake_request(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise requests.Timeout("read timed out")
        return FakeResponse(200, buy_json)

    monkeypatch.setattr(client_module.requests.Session, "request", fake_request)
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)

    snapshot = fetch_p2p_snapshot(side="buy", retries=2, retry_delay=0.5)

    assert attempts == 3
    assert sleeps == [0.5, 1.0]
    assert snapshot.buy is not None
    assert snapshot.sell is None


def test_fetch_retries_on_5xx_until_exhausted(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_request(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        nonlocal attempts
        attempts += 1
        return FakeResponse(503)

    monkeypatch.setattr(client_module.requests.Session, "request", fake_request)
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)

    with pytest.raises(BinanceNetworkError, match="after 3 attempt"):
        fetch_p2p_snapshot(side="buy", retries=2, retry_delay=0.5)

    assert attempts == 3
    assert sleeps == [0.5, 1.0]


@pytest.mark.parametrize(
    ("status_code", "expected_match"),
    [
        (451, "geo-blocked"),
        (403, "HTTP 403"),
        (404, "HTTP 404"),
    ],
)
def test_fetch_does_not_retry_on_4xx_or_451(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    expected_match: str,
) -> None:
    attempts = 0
    sleeps: list[float] = []

    def fake_request(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        nonlocal attempts
        attempts += 1
        return FakeResponse(status_code)

    monkeypatch.setattr(client_module.requests.Session, "request", fake_request)
    monkeypatch.setattr(client_module.time, "sleep", sleeps.append)

    with pytest.raises(BinanceNetworkError, match=expected_match):
        fetch_p2p_snapshot(side="buy", retries=2, retry_delay=0.5)

    assert attempts == 1
    assert sleeps == []


def test_fetch_does_not_retry_on_invalid_json_or_empty_book(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = 0

    def fake_bad_json(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        nonlocal attempts
        attempts += 1
        return FakeResponse(200, invalid_json=True)

    monkeypatch.setattr(client_module.requests.Session, "request", fake_bad_json)
    with pytest.raises(BinanceParseError, match="valid JSON"):
        fetch_p2p_snapshot(side="buy", retries=2, retry_delay=0.0)
    assert attempts == 1

    attempts = 0

    def fake_empty(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        nonlocal attempts
        attempts += 1
        return FakeResponse(200, {"code": "000000", "success": True, "data": []})

    monkeypatch.setattr(client_module.requests.Session, "request", fake_empty)
    with pytest.raises(BinanceNoOffersError):
        fetch_p2p_snapshot(fiat="XYZ", side="buy", retries=2, retry_delay=0.0)
    assert attempts == 1


def test_fetch_trade_methods_uses_get_with_fiat_param(monkeypatch: pytest.MonkeyPatch) -> None:
    methods_json = json.loads((FIXTURES_DIR / "trade_methods_ves.json").read_text(encoding="utf-8"))
    captured: dict[str, Any] = {}

    def fake_request(
        self: requests.Session,
        method: str,
        url: str,
        **kwargs: Any,
    ) -> FakeResponse:
        captured["method"] = method
        captured["params"] = kwargs.get("params")
        return FakeResponse(200, methods_json)

    monkeypatch.setattr(client_module.requests.Session, "request", fake_request)

    methods = fetch_trade_methods(" ves ")

    assert captured == {"method": "GET", "params": {"fiat": "VES"}}
    assert any(m.identifier == "PagoMovil" for m in methods)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"asset": ""},
        {"fiat": "VE$"},
        {"rows": 0},
        {"rows": 51},
        {"amount": 0},
        {"amount": -100},
        {"min_finish_rate": 1.2},
        {"min_orders": -1},
        {"timeout": 0},
        {"retries": -1},
    ],
)
def test_fetch_validates_inputs_before_network(
    monkeypatch: pytest.MonkeyPatch,
    kwargs: dict[str, Any],
) -> None:
    def fail_if_called(*args: Any, **kwargs: Any) -> FakeResponse:
        raise AssertionError("HTTP session should not be called on invalid inputs")

    monkeypatch.setattr(client_module.requests.Session, "request", fail_if_called)

    with pytest.raises(BinanceValidationError):
        fetch_p2p_snapshot(**kwargs)
