from __future__ import annotations

import csv
import io
import json
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal, TypedDict, overload

from binance_p2p_rate_fetch.client import (
    AggregationMethod,
    P2PSnapshot,
    SideSummary,
)


class SidePayload(TypedDict):
    fiat_per_asset: str
    asset_per_fiat: str
    min_fiat_per_asset: str
    max_fiat_per_asset: str
    sample_size: int


class P2PFiltersPayload(TypedDict):
    merchant_only: bool
    pay_types: list[str]
    amount: str | None
    rows: int
    min_finish_rate: str | None
    min_orders: int | None
    exclude_promoted: bool


class P2PSummaryPayload(TypedDict):
    schema_version: str
    source: str
    asset: str
    fiat: str
    side: Literal["buy", "sell", "mid"]
    fetched_at: str
    fiat_per_asset: str
    asset_per_fiat: str


class P2PDetailedPayload(P2PSummaryPayload):
    method: AggregationMethod
    filters: P2PFiltersPayload
    buy: SidePayload | None
    sell: SidePayload | None
    spread_pct: str | None


def inverse_rate(rate: Decimal, decimals: int = 12) -> Decimal:
    """Computes 1 / rate rounded to the requested number of decimal places."""
    if decimals < 1:
        raise ValueError("decimals must be >= 1.")
    if not rate.is_finite() or rate <= 0:
        raise ValueError(f"rate must be positive and finite, got {rate!r}")
    quantum = Decimal(1).scaleb(-decimals)
    return (Decimal(1) / rate).quantize(quantum, rounding=ROUND_HALF_UP)


def format_decimal(value: Decimal) -> str:
    """Formats a Decimal in fixed-point notation without scientific exponents."""
    return format(value, "f")


def _serialize_side(summary: SideSummary, *, inverse_decimals: int) -> SidePayload:
    return {
        "fiat_per_asset": format_decimal(summary.price),
        "asset_per_fiat": format_decimal(inverse_rate(summary.price, inverse_decimals)),
        "min_fiat_per_asset": format_decimal(summary.min_price),
        "max_fiat_per_asset": format_decimal(summary.max_price),
        "sample_size": summary.sample_size,
    }


@overload
def to_dict(
    snapshot: P2PSnapshot,
    *,
    detailed: Literal[False] = False,
    inverse_decimals: int = 12,
    spread_decimals: int = 2,
) -> P2PSummaryPayload: ...


@overload
def to_dict(
    snapshot: P2PSnapshot,
    *,
    detailed: Literal[True],
    inverse_decimals: int = 12,
    spread_decimals: int = 2,
) -> P2PDetailedPayload: ...


@overload
def to_dict(
    snapshot: P2PSnapshot,
    *,
    detailed: bool,
    inverse_decimals: int = 12,
    spread_decimals: int = 2,
) -> P2PSummaryPayload | P2PDetailedPayload: ...


def to_dict(
    snapshot: P2PSnapshot,
    *,
    detailed: bool = False,
    inverse_decimals: int = 12,
    spread_decimals: int = 2,
) -> P2PSummaryPayload | P2PDetailedPayload:
    """Serializes a P2PSnapshot into a language-agnostic dict with decimal strings.

    Defaults to a compact single-rate payload (`mid` when both sides were fetched).
    Pass `detailed=True` to include filters, method, per-side breakdown, and spread.
    """
    if spread_decimals < 0:
        raise ValueError("spread_decimals must be >= 0.")

    summary: P2PSummaryPayload = {
        "schema_version": snapshot.schema_version,
        "source": snapshot.source,
        "asset": snapshot.asset,
        "fiat": snapshot.fiat,
        "side": snapshot.side,
        "fetched_at": snapshot.fetched_at.isoformat(),
        "fiat_per_asset": format_decimal(snapshot.price),
        "asset_per_fiat": format_decimal(inverse_rate(snapshot.price, inverse_decimals)),
    }
    if not detailed:
        return summary

    raw_spread = snapshot.spread_pct
    spread_str: str | None = None
    if raw_spread is not None:
        spread_quantum = Decimal(1).scaleb(-spread_decimals)
        spread_str = format_decimal(raw_spread.quantize(spread_quantum, rounding=ROUND_HALF_UP))

    filters = snapshot.filters
    detailed_payload: P2PDetailedPayload = {
        **summary,
        "method": snapshot.method,
        "filters": {
            "merchant_only": filters.merchant_only,
            "pay_types": list(filters.pay_types),
            "amount": format_decimal(filters.amount) if filters.amount is not None else None,
            "rows": filters.rows,
            "min_finish_rate": (
                format_decimal(filters.min_finish_rate)
                if filters.min_finish_rate is not None
                else None
            ),
            "min_orders": filters.min_orders,
            "exclude_promoted": filters.exclude_promoted,
        },
        "buy": (
            _serialize_side(snapshot.buy, inverse_decimals=inverse_decimals)
            if snapshot.buy is not None
            else None
        ),
        "sell": (
            _serialize_side(snapshot.sell, inverse_decimals=inverse_decimals)
            if snapshot.sell is not None
            else None
        ),
        "spread_pct": spread_str,
    }
    return detailed_payload


def to_json(
    snapshot: P2PSnapshot,
    *,
    detailed: bool = False,
    pretty: bool = True,
    inverse_decimals: int = 12,
    spread_decimals: int = 2,
) -> str:
    """Serializes a P2PSnapshot to JSON."""
    payload = to_dict(
        snapshot,
        detailed=detailed,
        inverse_decimals=inverse_decimals,
        spread_decimals=spread_decimals,
    )
    return json.dumps(payload, ensure_ascii=False, indent=2 if pretty else None)


def to_csv(
    snapshot: P2PSnapshot,
    *,
    detailed: bool = False,
    inverse_decimals: int = 12,
) -> str:
    """Serializes a P2PSnapshot to CSV.

    Defaults to a single summary row (`mid`, `buy`, or `sell`).
    Pass `detailed=True` for full per-side rows including min/max and sample size.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    fetched_iso = snapshot.fetched_at.isoformat()

    if not detailed:
        writer.writerow(
            [
                "fetched_at",
                "source",
                "asset",
                "fiat",
                "side",
                "fiat_per_asset",
                "asset_per_fiat",
            ]
        )
        writer.writerow(
            [
                fetched_iso,
                snapshot.source,
                snapshot.asset,
                snapshot.fiat,
                snapshot.side,
                format_decimal(snapshot.price),
                format_decimal(inverse_rate(snapshot.price, inverse_decimals)),
            ]
        )
        return buf.getvalue().rstrip("\n")

    writer.writerow(
        [
            "fetched_at",
            "source",
            "asset",
            "fiat",
            "side",
            "method",
            "fiat_per_asset",
            "asset_per_fiat",
            "min_fiat_per_asset",
            "max_fiat_per_asset",
            "sample_size",
        ]
    )

    for side_name, summary in (("buy", snapshot.buy), ("sell", snapshot.sell)):
        if summary is None:
            continue
        writer.writerow(
            [
                fetched_iso,
                snapshot.source,
                snapshot.asset,
                snapshot.fiat,
                side_name,
                snapshot.method,
                format_decimal(summary.price),
                format_decimal(inverse_rate(summary.price, inverse_decimals)),
                format_decimal(summary.min_price),
                format_decimal(summary.max_price),
                summary.sample_size,
            ]
        )

    if snapshot.mid_price is not None:
        writer.writerow(
            [
                fetched_iso,
                snapshot.source,
                snapshot.asset,
                snapshot.fiat,
                "mid",
                snapshot.method,
                format_decimal(snapshot.mid_price),
                format_decimal(inverse_rate(snapshot.mid_price, inverse_decimals)),
                "",
                "",
                "",
            ]
        )

    return buf.getvalue().rstrip("\n")
