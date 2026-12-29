from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Literal

import requests

ADV_SEARCH_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
TRADE_METHODS_URL = "https://www.binance.com/bapi/c2c/v1/public/c2c/agent/trade-methods"
SCHEMA_VERSION = "1.0"
MAX_ROWS = 50
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

Side = Literal["buy", "sell", "both"]
AggregationMethod = Literal["median", "mean", "trimmed_mean"]

VALID_SIDES: tuple[Side, ...] = ("buy", "sell", "both")
VALID_METHODS: tuple[AggregationMethod, ...] = ("median", "mean", "trimmed_mean")


class BinanceP2PError(Exception):
    """Base exception for binance-p2p-rate-fetch."""


class BinanceValidationError(BinanceP2PError, ValueError):
    """Raised when input arguments or filters are invalid."""


class BinanceNetworkError(BinanceP2PError):
    """Raised when a Binance HTTP request fails or is geo-blocked."""


class BinanceParseError(BinanceP2PError, ValueError):
    """Raised when Binance returns an unexpected or malformed JSON payload."""


class BinanceNoOffersError(BinanceP2PError):
    """Raised when no tradable P2P offers match the requested pair and filters."""


@dataclass(frozen=True)
class TradeMethod:
    identifier: str
    name: str
    short_name: str | None = None


@dataclass(frozen=True)
class P2POffer:
    adv_no: str
    price: Decimal
    tradable_quantity: Decimal
    min_amount: Decimal
    max_amount: Decimal
    pay_types: tuple[str, ...]
    merchant_name: str
    month_order_count: int
    month_finish_rate: Decimal


@dataclass(frozen=True)
class SideSummary:
    price: Decimal
    min_price: Decimal
    max_price: Decimal
    sample_size: int
    offers: tuple[P2POffer, ...] = ()

    def __post_init__(self) -> None:
        if self.sample_size < 1:
            raise BinanceParseError("SideSummary requires sample_size >= 1.")
        for label, value in (
            ("price", self.price),
            ("min_price", self.min_price),
            ("max_price", self.max_price),
        ):
            if not value.is_finite() or value <= 0:
                raise BinanceParseError(f"Invalid {label}: {value!r}")


@dataclass(frozen=True)
class P2PFilters:
    merchant_only: bool = True
    pay_types: tuple[str, ...] = ()
    amount: Decimal | None = None
    rows: int = 20
    min_finish_rate: Decimal | None = None
    min_orders: int | None = None
    exclude_promoted: bool = True


@dataclass(frozen=True)
class P2PSnapshot:
    asset: str
    fiat: str
    fetched_at: datetime
    method: AggregationMethod
    filters: P2PFilters
    buy: SideSummary | None = None
    sell: SideSummary | None = None
    price_decimals: int = 4
    source: str = "binance_p2p"
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if self.buy is None and self.sell is None:
            raise BinanceParseError("Snapshot must contain at least one side (buy or sell).")
        if self.price_decimals < 0:
            raise BinanceValidationError("price_decimals must be >= 0.")

    @property
    def side(self) -> Literal["buy", "sell", "mid"]:
        if self.buy is not None and self.sell is not None:
            return "mid"
        if self.buy is not None:
            return "buy"
        return "sell"

    @property
    def mid_price(self) -> Decimal | None:
        if self.buy is None or self.sell is None:
            return None
        raw = (self.buy.price + self.sell.price) / Decimal(2)
        quantum = Decimal(1).scaleb(-self.price_decimals)
        return raw.quantize(quantum, rounding=ROUND_HALF_UP)

    @property
    def price(self) -> Decimal:
        if self.buy is not None and self.sell is not None:
            mid = self.mid_price
            assert mid is not None
            return mid
        if self.buy is not None:
            return self.buy.price
        assert self.sell is not None
        return self.sell.price

    @property
    def spread_pct(self) -> Decimal | None:
        mid = self.mid_price
        if mid is None or self.buy is None or self.sell is None or mid <= 0:
            return None
        return ((self.buy.price - self.sell.price) / mid) * Decimal(100)


def _normalize_code(value: str, field_name: str) -> str:
    cleaned = value.strip().upper()
    if not cleaned or not cleaned.isalnum():
        raise BinanceValidationError(f"Invalid {field_name} code: {value!r}")
    return cleaned


def _normalize_pay_types(pay_types: Sequence[str] | None) -> tuple[str, ...]:
    if not pay_types:
        return ()
    return tuple(dict.fromkeys(item.strip() for item in pay_types if item.strip()))


def _normalize_positive_decimal(
    value: Decimal | float | str | None,
    field_name: str,
) -> Decimal | None:
    if value is None:
        return None
    raw = str(value).strip()
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise BinanceValidationError(f"Invalid {field_name}: {value!r}") from exc
    if not dec.is_finite() or dec <= 0:
        raise BinanceValidationError(f"{field_name} must be greater than 0.")
    return dec


def _normalize_finish_rate(value: Decimal | float | str | None) -> Decimal | None:
    if value is None:
        return None
    raw = str(value).strip()
    try:
        dec = Decimal(raw)
    except InvalidOperation as exc:
        raise BinanceValidationError(f"Invalid min_finish_rate: {value!r}") from exc
    if not dec.is_finite() or dec < 0 or dec > 1:
        raise BinanceValidationError("min_finish_rate must be between 0 and 1.")
    return dec


def _parse_decimal_field(value: Any, field_name: str, *, allow_zero: bool = False) -> Decimal:
    if value is None or isinstance(value, bool):
        raise BinanceParseError(f"Missing or invalid numeric field '{field_name}': {value!r}")
    try:
        dec = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise BinanceParseError(f"Invalid decimal for '{field_name}': {value!r}") from exc
    if not dec.is_finite() or (dec < 0 if allow_zero else dec <= 0):
        raise BinanceParseError(f"Out-of-range value for '{field_name}': {value!r}")
    return dec


def _validate_envelope(payload: Mapping[str, Any]) -> Any:
    if not isinstance(payload, Mapping):
        raise BinanceParseError("Binance response payload must be a JSON object.")

    code = payload.get("code")
    success = payload.get("success")
    if success is not True or code != "000000":
        message = payload.get("message") or payload.get("messageDetail") or "unknown error"
        raise BinanceParseError(f"Binance API error (code={code!r}): {message}")

    return payload.get("data")


def _is_promoted(item: Mapping[str, Any], adv: Mapping[str, Any]) -> bool:
    return bool(
        item.get("privilegeDesc")
        or item.get("privilegeType") is not None
        or adv.get("privilegeType") is not None
    )


def _aggregate_prices(
    prices: Sequence[Decimal],
    method: AggregationMethod,
    price_decimals: int,
) -> Decimal:
    if not prices:
        raise BinanceNoOffersError("Cannot aggregate an empty price list.")
    if price_decimals < 0:
        raise BinanceValidationError("price_decimals must be >= 0.")

    ordered = sorted(prices)
    n = len(ordered)

    if method == "median":
        mid = n // 2
        if n % 2 == 1:
            raw = ordered[mid]
        else:
            raw = (ordered[mid - 1] + ordered[mid]) / Decimal(2)
    elif method == "mean":
        raw = sum(ordered, Decimal(0)) / Decimal(n)
    elif method == "trimmed_mean":
        if n >= 5:
            trim = max(1, int(n * 0.1))
            sliced = ordered[trim : n - trim]
        else:
            sliced = ordered
        raw = sum(sliced, Decimal(0)) / Decimal(len(sliced))
    else:
        raise BinanceValidationError(f"Unsupported aggregation method: {method!r}")

    quantum = Decimal(1).scaleb(-price_decimals)
    return raw.quantize(quantum, rounding=ROUND_HALF_UP)


def parse_adv_search_response(
    payload: Mapping[str, Any],
    *,
    method: AggregationMethod = "median",
    exclude_promoted: bool = True,
    min_finish_rate: Decimal | float | str | None = None,
    min_orders: int | None = None,
    price_decimals: int = 4,
) -> SideSummary:
    """Parses a raw Binance P2P adv/search JSON payload into a SideSummary without network I/O."""
    if method not in VALID_METHODS:
        raise BinanceValidationError(
            f"Unsupported method {method!r}. Valid: {', '.join(VALID_METHODS)}"
        )
    if price_decimals < 0:
        raise BinanceValidationError("price_decimals must be >= 0.")
    if min_orders is not None and min_orders < 0:
        raise BinanceValidationError("min_orders must be >= 0.")

    normalized_min_finish = _normalize_finish_rate(min_finish_rate)
    data = _validate_envelope(payload)
    if data is None:
        data = []
    if not isinstance(data, list):
        raise BinanceParseError("Expected 'data' to be a list in Binance adv/search response.")

    offers: list[P2POffer] = []
    for item in data:
        if not isinstance(item, Mapping):
            raise BinanceParseError("Each item in 'data' must be a JSON object.")

        adv = item.get("adv")
        advertiser = item.get("advertiser")
        if not isinstance(adv, Mapping) or not isinstance(advertiser, Mapping):
            raise BinanceParseError("Offer entry is missing 'adv' or 'advertiser' object.")

        if exclude_promoted and _is_promoted(item, adv):
            continue
        if adv.get("isTradable") is False:
            continue
        if advertiser.get("isBlocked") is True:
            continue

        raw_orders = advertiser.get("monthOrderCount")
        month_order_count = int(raw_orders) if isinstance(raw_orders, int) else 0
        if min_orders is not None and month_order_count < min_orders:
            continue

        raw_finish = advertiser.get("monthFinishRate")
        month_finish_rate = (
            _parse_decimal_field(raw_finish, "monthFinishRate", allow_zero=True)
            if raw_finish is not None
            else Decimal(0)
        )
        if normalized_min_finish is not None and month_finish_rate < normalized_min_finish:
            continue

        price = _parse_decimal_field(adv.get("price"), "price")
        tradable_qty = _parse_decimal_field(
            adv.get("tradableQuantity", "0"), "tradableQuantity", allow_zero=True
        )
        min_amount = _parse_decimal_field(
            adv.get("minSingleTransAmount", "0"), "minSingleTransAmount", allow_zero=True
        )
        raw_max = adv.get("dynamicMaxSingleTransAmount") or adv.get("maxSingleTransAmount", "0")
        max_amount = _parse_decimal_field(raw_max, "maxSingleTransAmount", allow_zero=True)

        raw_methods = adv.get("tradeMethods")
        pay_types = tuple(
            str(entry["identifier"]).strip()
            for entry in (raw_methods if isinstance(raw_methods, list) else [])
            if isinstance(entry, Mapping) and entry.get("identifier")
        )

        offers.append(
            P2POffer(
                adv_no=str(adv.get("advNo") or ""),
                price=price,
                tradable_quantity=tradable_qty,
                min_amount=min_amount,
                max_amount=max_amount,
                pay_types=pay_types,
                merchant_name=str(advertiser.get("nickName") or ""),
                month_order_count=month_order_count,
                month_finish_rate=month_finish_rate,
            )
        )

    if not offers:
        raise BinanceNoOffersError("No tradable P2P offers matched the requested criteria.")

    prices = [offer.price for offer in offers]
    return SideSummary(
        price=_aggregate_prices(prices, method=method, price_decimals=price_decimals),
        min_price=min(prices),
        max_price=max(prices),
        sample_size=len(offers),
        offers=tuple(offers),
    )


def parse_trade_methods_response(payload: Mapping[str, Any]) -> tuple[TradeMethod, ...]:
    """Parses a raw Binance P2P trade-methods JSON payload into TradeMethod items."""
    data = _validate_envelope(payload)
    if data is None:
        return ()
    if not isinstance(data, list):
        raise BinanceParseError("Expected 'data' to be a list in trade-methods response.")

    methods: list[TradeMethod] = []
    for item in data:
        if not isinstance(item, Mapping):
            raise BinanceParseError("Each trade method entry must be a JSON object.")
        identifier = item.get("identifier")
        name = item.get("tradeMethodName")
        if not isinstance(identifier, str) or not identifier.strip():
            raise BinanceParseError("Trade method entry is missing a valid 'identifier'.")
        short_name = item.get("tradeMethodShortName")
        methods.append(
            TradeMethod(
                identifier=identifier.strip(),
                name=str(name).strip() if name else identifier.strip(),
                short_name=(
                    short_name.strip()
                    if isinstance(short_name, str) and short_name.strip()
                    else None
                ),
            )
        )
    return tuple(methods)


def _request_json(
    session: requests.Session,
    http_method: Literal["GET", "POST"],
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, str] | None = None,
    timeout: float,
    retries: int,
    retry_delay: float,
) -> Mapping[str, Any]:
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "application/json",
    }
    if json_body is not None:
        headers["Content-Type"] = "application/json"

    last_error: requests.RequestException | None = None
    for attempt in range(retries + 1):
        try:
            response = session.request(
                http_method,
                url,
                json=json_body,
                params=params,
                headers=headers,
                timeout=timeout,
            )

            if response.status_code == 451:
                raise BinanceNetworkError(
                    "Binance returned HTTP 451 (geo-blocked region). "
                    "Use a non-restricted network or configure HTTPS_PROXY."
                )
            if 400 <= response.status_code < 500:
                raise BinanceNetworkError(
                    f"Binance returned client error HTTP {response.status_code}."
                )

            response.raise_for_status()

            try:
                decoded = response.json()
            except ValueError as exc:
                raise BinanceParseError("Binance response body is not valid JSON.") from exc

            if not isinstance(decoded, Mapping):
                raise BinanceParseError("Expected a JSON object from Binance endpoint.")
            return decoded
        except requests.RequestException as exc:
            last_error = exc
            if attempt < retries and retry_delay > 0:
                time.sleep(retry_delay * (attempt + 1))

    raise BinanceNetworkError(
        f"Failed to query Binance P2P after {retries + 1} attempt(s): {last_error}"
    ) from last_error


def fetch_trade_methods(
    fiat: str = "VES",
    *,
    timeout: float = 15.0,
    retries: int = 2,
    retry_delay: float = 1.0,
    url: str = TRADE_METHODS_URL,
) -> tuple[TradeMethod, ...]:
    """Fetches valid Binance P2P payment method identifiers for a given fiat currency."""
    normalized_fiat = _normalize_code(fiat, "fiat")
    if timeout <= 0:
        raise BinanceValidationError("timeout must be greater than 0.")
    if retries < 0:
        raise BinanceValidationError("retries must be >= 0.")

    with requests.Session() as session:
        payload = _request_json(
            session,
            "GET",
            url,
            params={"fiat": normalized_fiat},
            timeout=timeout,
            retries=retries,
            retry_delay=retry_delay,
        )
    return parse_trade_methods_response(payload)


def fetch_p2p_snapshot(
    asset: str = "USDT",
    fiat: str = "VES",
    *,
    side: Side = "both",
    method: AggregationMethod = "median",
    rows: int = 20,
    merchant_only: bool = True,
    pay_types: Sequence[str] | None = None,
    amount: Decimal | float | str | None = None,
    min_finish_rate: Decimal | float | str | None = None,
    min_orders: int | None = None,
    exclude_promoted: bool = True,
    price_decimals: int = 4,
    timeout: float = 15.0,
    retries: int = 2,
    retry_delay: float = 1.0,
    url: str = ADV_SEARCH_URL,
) -> P2PSnapshot:
    """Queries Binance P2P order book and returns an immutable aggregated P2PSnapshot."""
    normalized_asset = _normalize_code(asset, "asset")
    normalized_fiat = _normalize_code(fiat, "fiat")
    if side not in VALID_SIDES:
        raise BinanceValidationError(f"Unsupported side {side!r}. Valid: {', '.join(VALID_SIDES)}")
    if method not in VALID_METHODS:
        raise BinanceValidationError(
            f"Unsupported method {method!r}. Valid: {', '.join(VALID_METHODS)}"
        )
    if not (1 <= rows <= MAX_ROWS):
        raise BinanceValidationError(f"rows must be between 1 and {MAX_ROWS}.")
    if min_orders is not None and min_orders < 0:
        raise BinanceValidationError("min_orders must be >= 0.")
    if price_decimals < 0:
        raise BinanceValidationError("price_decimals must be >= 0.")
    if timeout <= 0:
        raise BinanceValidationError("timeout must be greater than 0.")
    if retries < 0:
        raise BinanceValidationError("retries must be >= 0.")

    normalized_pay_types = _normalize_pay_types(pay_types)
    normalized_amount = _normalize_positive_decimal(amount, "amount")
    normalized_min_finish = _normalize_finish_rate(min_finish_rate)

    filters = P2PFilters(
        merchant_only=merchant_only,
        pay_types=normalized_pay_types,
        amount=normalized_amount,
        rows=rows,
        min_finish_rate=normalized_min_finish,
        min_orders=min_orders,
        exclude_promoted=exclude_promoted,
    )

    def _build_body(trade_type: Literal["BUY", "SELL"]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "fiat": normalized_fiat,
            "asset": normalized_asset,
            "tradeType": trade_type,
            "page": 1,
            "rows": rows,
            "payTypes": list(normalized_pay_types),
            "publisherType": "merchant" if merchant_only else None,
        }
        if normalized_amount is not None:
            body["transAmount"] = format(normalized_amount, "f")
        return body

    buy_summary: SideSummary | None = None
    sell_summary: SideSummary | None = None

    with requests.Session() as session:
        if side in ("buy", "both"):
            buy_payload = _request_json(
                session,
                "POST",
                url,
                json_body=_build_body("BUY"),
                timeout=timeout,
                retries=retries,
                retry_delay=retry_delay,
            )
            buy_summary = parse_adv_search_response(
                buy_payload,
                method=method,
                exclude_promoted=exclude_promoted,
                min_finish_rate=normalized_min_finish,
                min_orders=min_orders,
                price_decimals=price_decimals,
            )

        if side in ("sell", "both"):
            sell_payload = _request_json(
                session,
                "POST",
                url,
                json_body=_build_body("SELL"),
                timeout=timeout,
                retries=retries,
                retry_delay=retry_delay,
            )
            sell_summary = parse_adv_search_response(
                sell_payload,
                method=method,
                exclude_promoted=exclude_promoted,
                min_finish_rate=normalized_min_finish,
                min_orders=min_orders,
                price_decimals=price_decimals,
            )

    return P2PSnapshot(
        asset=normalized_asset,
        fiat=normalized_fiat,
        fetched_at=datetime.now(timezone.utc).replace(microsecond=0),
        method=method,
        filters=filters,
        buy=buy_summary,
        sell=sell_summary,
        price_decimals=price_decimals,
    )
