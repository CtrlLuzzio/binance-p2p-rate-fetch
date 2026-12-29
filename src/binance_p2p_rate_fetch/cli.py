from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from binance_p2p_rate_fetch.client import (
    MAX_ROWS,
    SCHEMA_VERSION,
    VALID_METHODS,
    VALID_SIDES,
    BinanceNetworkError,
    BinanceNoOffersError,
    BinanceParseError,
    BinanceValidationError,
    TradeMethod,
    fetch_p2p_snapshot,
    fetch_trade_methods,
)
from binance_p2p_rate_fetch.serializers import to_csv, to_json

EXIT_OK = 0
EXIT_INVALID_ARGS = 2
EXIT_FETCH_OR_PARSE = 3
EXIT_IO_ERROR = 4


def _write_atomic(path: Path, content: str) -> None:
    tmp_path = path.with_name(f".{path.name}.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    tmp_path.replace(path)


def _emit_error(exc: Exception, *, output_format: str) -> None:
    if output_format == "json":
        payload = {
            "error": {
                "type": type(exc).__name__,
                "message": str(exc),
            }
        }
        sys.stderr.write(json.dumps(payload, ensure_ascii=False) + "\n")
    else:
        sys.stderr.write(f"error ({type(exc).__name__}): {exc}\n")


def _trade_methods_to_json(
    fiat: str,
    methods: Sequence[TradeMethod],
    *,
    pretty: bool,
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source": "binance_p2p",
        "fiat": fiat,
        "trade_methods": [
            {
                "identifier": method.identifier,
                "name": method.name,
                "short_name": method.short_name,
            }
            for method in methods
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2 if pretty else None)


def _trade_methods_to_csv(methods: Sequence[TradeMethod]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["identifier", "name", "short_name"])
    for method in methods:
        writer.writerow([method.identifier, method.name, method.short_name or ""])
    return buf.getvalue().rstrip("\n")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="binance-p2p-rate-fetch",
        description="Fetch aggregated Binance P2P exchange rates with exact Decimal precision.",
    )
    parser.add_argument(
        "--asset",
        default="USDT",
        help="Crypto asset code (default: USDT).",
    )
    parser.add_argument(
        "--fiat",
        default="VES",
        help="Fiat currency code (default: VES).",
    )
    parser.add_argument(
        "--side",
        choices=VALID_SIDES,
        default="both",
        help="Order book side to query: both (mid), buy, or sell (default: both).",
    )
    parser.add_argument(
        "--method",
        choices=VALID_METHODS,
        default="median",
        help="Price aggregation method (default: median).",
    )
    parser.add_argument(
        "--rows",
        type=int,
        default=20,
        help=f"Offers to inspect per side, 1..{MAX_ROWS} (default: 20).",
    )
    parser.add_argument(
        "--pay-types",
        help="Comma-separated Binance payment identifiers (e.g. PagoMovil,Banesco).",
    )
    parser.add_argument(
        "--amount",
        help="Reference fiat transaction amount to filter tradable limits.",
    )
    parser.add_argument(
        "--min-finish-rate",
        help="Minimum merchant 30-day completion rate between 0 and 1 (e.g. 0.95).",
    )
    parser.add_argument(
        "--min-orders",
        type=int,
        help="Minimum merchant 30-day completed order count.",
    )
    parser.add_argument(
        "--all-publishers",
        action="store_true",
        help="Include non-verified publishers instead of merchants only.",
    )
    parser.add_argument(
        "--include-promoted",
        action="store_true",
        help="Include promoted/sponsored offers in the aggregation.",
    )
    parser.add_argument(
        "--detailed",
        action="store_true",
        help="Include filters, per-side buy/sell breakdown, min/max, sample size, and spread.",
    )
    parser.add_argument(
        "--list-pay-types",
        action="store_true",
        help="List valid payment method identifiers for --fiat and exit.",
    )
    parser.add_argument(
        "--format",
        choices=("json", "csv"),
        default="json",
        help="Output format (default: json).",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Emit single-line JSON (ignored for CSV).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Write atomically to a file instead of stdout.",
    )
    parser.add_argument(
        "--price-decimals",
        type=int,
        default=4,
        help="Decimal places for aggregated fiat_per_asset prices (default: 4).",
    )
    parser.add_argument(
        "--inverse-decimals",
        type=int,
        default=12,
        help="Decimal places for asset_per_fiat (default: 12).",
    )
    parser.add_argument(
        "--spread-decimals",
        type=int,
        default=2,
        help="Decimal places for spread_pct when --detailed is set (default: 2).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="HTTP timeout per attempt in seconds (default: 15).",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="Retry attempts on transient network errors (default: 2).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    pay_types = (
        [item.strip() for item in args.pay_types.split(",") if item.strip()]
        if args.pay_types is not None
        else None
    )

    try:
        if args.list_pay_types:
            methods = fetch_trade_methods(
                fiat=args.fiat,
                timeout=args.timeout,
                retries=args.retries,
            )
            normalized_fiat = args.fiat.strip().upper()
            if args.format == "csv":
                output = _trade_methods_to_csv(methods)
            else:
                output = _trade_methods_to_json(
                    normalized_fiat,
                    methods,
                    pretty=not args.compact,
                )
        else:
            snapshot = fetch_p2p_snapshot(
                asset=args.asset,
                fiat=args.fiat,
                side=args.side,
                method=args.method,
                rows=args.rows,
                merchant_only=not args.all_publishers,
                pay_types=pay_types,
                amount=args.amount,
                min_finish_rate=args.min_finish_rate,
                min_orders=args.min_orders,
                exclude_promoted=not args.include_promoted,
                price_decimals=args.price_decimals,
                timeout=args.timeout,
                retries=args.retries,
            )
            if args.format == "csv":
                output = to_csv(
                    snapshot,
                    detailed=args.detailed,
                    inverse_decimals=args.inverse_decimals,
                )
            else:
                output = to_json(
                    snapshot,
                    detailed=args.detailed,
                    pretty=not args.compact,
                    inverse_decimals=args.inverse_decimals,
                    spread_decimals=args.spread_decimals,
                )

        if args.output is not None:
            _write_atomic(args.output, output + "\n")
        else:
            sys.stdout.write(output + "\n")
    except (BinanceNetworkError, BinanceParseError, BinanceNoOffersError) as exc:
        _emit_error(exc, output_format=args.format)
        return EXIT_FETCH_OR_PARSE
    except (BinanceValidationError, ValueError) as exc:
        _emit_error(exc, output_format=args.format)
        return EXIT_INVALID_ARGS
    except OSError as exc:
        _emit_error(exc, output_format=args.format)
        return EXIT_IO_ERROR

    return EXIT_OK
