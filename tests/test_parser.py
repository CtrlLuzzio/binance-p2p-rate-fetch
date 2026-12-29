from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from binance_p2p_rate_fetch import (
    BinanceNoOffersError,
    BinanceParseError,
    BinanceValidationError,
    P2PFilters,
    P2PSnapshot,
    SideSummary,
    parse_adv_search_response,
    parse_trade_methods_response,
    to_csv,
    to_dict,
    to_json,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"
FIXED_NOW = datetime(2026, 12, 29, 18, 45, 0, tzinfo=timezone.utc)


def _make_offer_item(
    price: str,
    *,
    adv_no: str = "1001",
    is_tradable: bool = True,
    is_blocked: bool = False,
    privilege_desc: str | None = None,
    privilege_type: int | None = None,
    adv_privilege_type: int | None = None,
    month_order_count: int = 250,
    month_finish_rate: float = 0.99,
    pay_types: tuple[str, ...] = ("PagoMovil",),
) -> dict[str, Any]:
    return {
        "adv": {
            "advNo": adv_no,
            "price": price,
            "tradableQuantity": "500.00",
            "minSingleTransAmount": "50000",
            "maxSingleTransAmount": "500000",
            "dynamicMaxSingleTransAmount": "450000",
            "isTradable": is_tradable,
            "privilegeType": adv_privilege_type,
            "tradeMethods": [{"identifier": pt} for pt in pay_types],
        },
        "advertiser": {
            "nickName": f"merchant_{adv_no}",
            "monthOrderCount": month_order_count,
            "monthFinishRate": month_finish_rate,
            "isBlocked": is_blocked,
        },
        "privilegeDesc": privilege_desc,
        "privilegeType": privilege_type,
    }


def _envelope(data: Any) -> dict[str, Any]:
    return {"code": "000000", "message": None, "messageDetail": None, "data": data, "success": True}


@pytest.mark.parametrize("fixture_name", ["adv_search_buy.json", "adv_search_sell.json"])
def test_parse_real_adv_search_fixtures(fixture_name: str) -> None:
    payload = json.loads((FIXTURES_DIR / fixture_name).read_text(encoding="utf-8"))
    summary = parse_adv_search_response(payload)

    assert summary.sample_size >= 1
    assert summary.sample_size == len(summary.offers)
    assert summary.min_price <= summary.price <= summary.max_price
    assert all(offer.price > 0 for offer in summary.offers)
    assert all(offer.adv_no != "" for offer in summary.offers)


def test_parse_real_trade_methods_fixture() -> None:
    payload = json.loads((FIXTURES_DIR / "trade_methods_ves.json").read_text(encoding="utf-8"))
    methods = parse_trade_methods_response(payload)

    identifiers = {m.identifier for m in methods}
    assert len(methods) > 0
    assert {"PagoMovil", "Banesco", "BancoDeVenezuela"}.issubset(identifiers)


def test_filters_promoted_untradable_blocked_and_reputation() -> None:
    payload = _envelope(
        [
            _make_offer_item("900.000", adv_no="promo1", privilege_desc="Promoted"),
            _make_offer_item("905.000", adv_no="promo2", privilege_type=1),
            _make_offer_item("910.000", adv_no="promo3", adv_privilege_type=2),
            _make_offer_item("915.000", adv_no="off", is_tradable=False),
            _make_offer_item("920.000", adv_no="blk", is_blocked=True),
            _make_offer_item("925.000", adv_no="low_rate", month_finish_rate=0.80),
            _make_offer_item("930.000", adv_no="low_orders", month_order_count=10),
            _make_offer_item("1100.000", adv_no="ok1", month_finish_rate=0.98, month_order_count=50),
            _make_offer_item("1104.000", adv_no="ok2", month_finish_rate=0.96, month_order_count=80),
        ]
    )

    summary = parse_adv_search_response(
        payload,
        method="median",
        min_finish_rate=0.95,
        min_orders=50,
    )

    assert summary.sample_size == 2
    assert [offer.adv_no for offer in summary.offers] == ["ok1", "ok2"]
    assert summary.price == Decimal("1102.0000")
    assert summary.min_price == Decimal("1100.000")
    assert summary.max_price == Decimal("1104.000")


def test_aggregation_methods_exact_math() -> None:
    prices = [
        "900.000",
        "1100.000",
        "1101.000",
        "1102.000",
        "1103.000",
        "1105.000",
        "1106.000",
        "1107.000",
        "1108.000",
        "1500.000",
    ]
    payload = _envelope([_make_offer_item(p, adv_no=str(i)) for i, p in enumerate(prices)])

    median_sum = parse_adv_search_response(payload, method="median")
    mean_sum = parse_adv_search_response(payload, method="mean")
    trimmed_sum = parse_adv_search_response(payload, method="trimmed_mean")

    assert median_sum.price == Decimal("1104.0000")
    assert mean_sum.price == Decimal("1123.2000")
    assert trimmed_sum.price == Decimal("1104.0000")


def test_empty_data_or_filtered_out_raises_no_offers_error() -> None:
    with pytest.raises(BinanceNoOffersError):
        parse_adv_search_response(_envelope([]))

    only_promo = _envelope([_make_offer_item("1100.000", privilege_desc="Sponsored")])
    with pytest.raises(BinanceNoOffersError):
        parse_adv_search_response(only_promo, exclude_promoted=True)


def test_invalid_envelope_or_arguments_raise_expected_errors() -> None:
    with pytest.raises(BinanceParseError, match="code="):
        parse_adv_search_response({"code": "999999", "success": False, "message": "denied"})

    with pytest.raises(BinanceParseError, match="Expected 'data'"):
        parse_adv_search_response(_envelope({"not": "a list"}))

    with pytest.raises(BinanceValidationError):
        parse_adv_search_response(_envelope([]), min_finish_rate=1.5)

    with pytest.raises(BinanceValidationError):
        parse_adv_search_response(_envelope([]), min_orders=-1)


def test_serializers_compact_default_and_detailed_mode() -> None:
    snapshot = P2PSnapshot(
        asset="USDT",
        fiat="VES",
        fetched_at=FIXED_NOW,
        method="median",
        filters=P2PFilters(
            merchant_only=True,
            pay_types=("PagoMovil",),
            amount=Decimal(100000),
            rows=20,
            min_finish_rate=Decimal("0.95"),
        ),
        buy=SideSummary(
            price=Decimal("1110.0000"),
            min_price=Decimal("1108.000"),
            max_price=Decimal("1112.000"),
            sample_size=10,
        ),
        sell=SideSummary(
            price=Decimal("1090.0000"),
            min_price=Decimal("1088.000"),
            max_price=Decimal("1092.000"),
            sample_size=10,
        ),
    )

    assert snapshot.side == "mid"
    assert snapshot.price == Decimal("1100.0000")

    compact = to_dict(snapshot, inverse_decimals=12)
    assert set(compact.keys()) == {
        "schema_version",
        "source",
        "asset",
        "fiat",
        "side",
        "fetched_at",
        "fiat_per_asset",
        "asset_per_fiat",
    }
    assert compact["side"] == "mid"
    assert compact["fiat_per_asset"] == "1100.0000"
    assert compact["asset_per_fiat"] == "0.000909090909"

    compact_csv = to_csv(snapshot, inverse_decimals=12).splitlines()
    assert len(compact_csv) == 2
    assert compact_csv[0] == "fetched_at,source,asset,fiat,side,fiat_per_asset,asset_per_fiat"
    assert compact_csv[1].endswith(",mid,1100.0000,0.000909090909")

    detailed = to_dict(snapshot, detailed=True, inverse_decimals=12, spread_decimals=2)
    assert detailed["fiat_per_asset"] == "1100.0000"
    assert detailed["asset_per_fiat"] == "0.000909090909"
    assert detailed["filters"]["amount"] == "100000"
    assert detailed["buy"] is not None
    assert detailed["sell"] is not None
    assert detailed["buy"]["fiat_per_asset"] == "1110.0000"
    assert detailed["buy"]["asset_per_fiat"] == "0.000900900901"
    assert detailed["sell"]["fiat_per_asset"] == "1090.0000"
    assert detailed["sell"]["asset_per_fiat"] == "0.000917431193"
    assert detailed["spread_pct"] == "1.82"

    decoded = json.loads(to_json(snapshot, detailed=True, pretty=False))
    assert isinstance(decoded["asset_per_fiat"], str)

    detailed_csv = to_csv(snapshot, detailed=True, inverse_decimals=12).splitlines()
    assert len(detailed_csv) == 4
    assert [line.split(",")[4] for line in detailed_csv[1:]] == ["buy", "sell", "mid"]
    assert ",mid,median,1100.0000,0.000909090909,,," in detailed_csv[3]
