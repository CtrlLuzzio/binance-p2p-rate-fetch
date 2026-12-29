# binance-p2p-rate-fetch

> [Leer en Español](README.es.md)

Agnostic Python library and CLI to fetch aggregated exchange rates directly from the public **Binance P2P** order book, without API keys or third-party intermediaries.

> **Disclaimer:** This is an unofficial, independent tool and is not affiliated with, endorsed by, or operated by Binance. Rates represent statistical aggregations of public P2P offers at a point in time and do not constitute financial advice or guaranteed official quotes.

## Features

- **Direct queries without API keys:** reads public P2P order book offers (`adv/search`) and valid payment methods per fiat (`agent/trade-methods`).
- **Single-rate output by default:** returns a single consolidated price (`mid` across buy and sell) with `fiat_per_asset` and `asset_per_fiat`; opt in to `detailed=True` / `--detailed` only when you need per-side breakdowns, ranges, filters, and spread.
- **Exact decimal precision:** uses `decimal.Decimal` internally and serializes fixed-point strings (`ROUND_HALF_UP`) to avoid floating-point drift across ERPs and other languages.
- **Real noise filtering:** discards promoted, untradable, and blocked offers; supports filtering by verified merchants, payment methods (`--pay-types`), fiat transaction amount (`--amount`), completion rate (`--min-finish-rate`), and minimum order count (`--min-orders`).
- **Multi-pair support:** defaults to `USDT/VES`, compatible with any trading pair available on Binance P2P (`COP`, `BRL`, `ARS`, `EUR`, `BTC`, `USDC`, etc.).
- **Lightweight & typed:** Python 3.10+, single runtime dependency (`requests`), ships with `py.typed`.

## Installation

```bash
pip install binance-p2p-rate-fetch
```

For isolated CLI usage on non-Python servers (PHP, Node, Go, Bash crons):

```bash
pipx install binance-p2p-rate-fetch
```

## Python Library Usage

```python
from binance_p2p_rate_fetch import fetch_p2p_snapshot, fetch_trade_methods, to_dict, to_json

# Discover valid payment method identifiers for a fiat currency
methods = fetch_trade_methods("VES")
print([m.identifier for m in methods[:5]])

# Consolidated rate (mid across BUY and SELL by default)
snapshot = fetch_p2p_snapshot(
    asset="USDT",
    fiat="VES",
    pay_types=["PagoMovil"],
    amount=100000,
    min_finish_rate=0.95,
)

print(snapshot.price)                     # Decimal('1105.1900')
print(to_dict(snapshot))                  # Compact payload (fiat_per_asset & asset_per_fiat)
print(to_json(snapshot, detailed=True))   # Full breakdown with buy, sell, filters, and spread
```

For offline testing or parsing saved JSON responses:

```python
from binance_p2p_rate_fetch import parse_adv_search_response

summary = parse_adv_search_response(raw_json_dict, method="median")
```

## CLI Usage

```bash
# Default: USDT/VES mid rate as compact JSON
binance-p2p-rate-fetch

# Filtered by payment method and operable fiat amount
binance-p2p-rate-fetch --pay-types PagoMovil --amount 100000

# Full breakdown (buy, sell, min, max, sample_size, spread_pct, filters)
binance-p2p-rate-fetch --pay-types PagoMovil --amount 100000 --detailed

# Query another crypto/fiat pair
binance-p2p-rate-fetch --asset USDT --fiat COP --compact

# List valid payment method identifiers for a fiat currency
binance-p2p-rate-fetch --list-pay-types --fiat VES --format csv

# CSV output written atomically to disk
binance-p2p-rate-fetch --format csv --pay-types PagoMovil --amount 100000 --output /var/cache/p2p/usdt_ves.csv

# Invoking as a Python module (useful in crons without PATH)
python3 -m binance_p2p_rate_fetch --compact
```

### Default JSON Output Schema (`schema_version: "1.0"`)

```json
{
  "schema_version": "1.0",
  "source": "binance_p2p",
  "asset": "USDT",
  "fiat": "VES",
  "side": "mid",
  "fetched_at": "2026-12-29T18:58:22+00:00",
  "fiat_per_asset": "1105.1900",
  "asset_per_fiat": "0.000904821795"
}
```

With `--detailed` (or `detailed=True`), the payload keeps the same root keys and adds `method`, `filters`, `buy`, `sell`, and `spread_pct`.

### Exit Codes

| Code | Meaning |
| :--- | :--- |
| `0` | Success (`stdout` contains valid JSON/CSV, or `--output` was written atomically). |
| `2` | Invalid arguments or filter values (`BinanceValidationError` / `ValueError`). |
| `3` | Network error or `HTTP 451` geo-block (`BinanceNetworkError`), malformed response (`BinanceParseError`), or empty order book after filtering (`BinanceNoOffersError`). |
| `4` | Filesystem I/O error writing `--output`. |

When `--format json` is active, errors are emitted to `stderr` as `{"error": {"type": "...", "message": "..."}}`, keeping `stdout` clean.

## Geo-blocking (`HTTP 451`) & Proxy Note

Binance restricts requests originating from certain regions (such as US-hosted servers), returning `HTTP 451`. The client does not retry `451` responses and raises a clear `BinanceNetworkError`. Because the library uses `requests`, you can route traffic through a non-restricted region via standard `HTTPS_PROXY` / `HTTP_PROXY` environment variables without changing any code.

## License

MIT — see [LICENSE](LICENSE).
