from __future__ import annotations

from decimal import Decimal

import pytest

from binance_p2p_rate_fetch import fetch_p2p_snapshot, fetch_trade_methods


@pytest.mark.live
def test_live_trade_methods_ves() -> None:
    methods = fetch_trade_methods("VES")
    identifiers = {m.identifier for m in methods}
    assert "PagoMovil" in identifiers
    assert "Banesco" in identifiers


@pytest.mark.live
def test_live_p2p_snapshot_usdt_ves() -> None:
    snapshot = fetch_p2p_snapshot(
        asset="USDT",
        fiat="VES",
        side="both",
        pay_types=["PagoMovil"],
        amount=100000,
        min_finish_rate=0.95,
    )

    assert snapshot.buy is not None
    assert snapshot.sell is not None
    assert snapshot.mid_price is not None
    assert snapshot.buy.price > Decimal(0)
    assert snapshot.sell.price > Decimal(0)
    assert snapshot.mid_price > Decimal(0)
