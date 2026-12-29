# binance-p2p-rate-fetch

Librería Python y CLI agnóstica para consultar tasas de cambio agregadas directamente desde el libro público de órdenes de **Binance P2P**, sin API Keys ni intermediarios de terceros.

> **Aviso legal:** Esta es una herramienta independiente y no oficial; no está afiliada, respaldada ni operada por Binance. Las tasas reflejan agregaciones estadísticas de ofertas públicas P2P en un instante dado y no constituyen asesoría financiera ni cotización oficial garantizada.

## Características

- **Consulta directa sin API Key:** lee ofertas públicas del libro P2P (`adv/search`) y métodos de pago por fiat (`agent/trade-methods`).
- **Salida directa por defecto:** devuelve un único precio consolidado (`mid` entre compra y venta) con `fiat_per_asset` y `asset_per_fiat`; añade `detailed=True` / `--detailed` solo cuando necesites ver puntas, rangos, filtros y *spread*.
- **Precisión decimal exacta:** usa `decimal.Decimal` internamente y serializa cadenas en punto fijo (`ROUND_HALF_UP`) para evitar errores de `float` en ERPs u otros lenguajes.
- **Filtrado de ruido real:** descarta anuncios promovidos, no operables o bloqueados; filtra por comerciantes verificados, métodos de pago (`--pay-types`), monto en fiat (`--amount`), tasa de finalización (`--min-finish-rate`) y volumen mínimo de órdenes (`--min-orders`).
- **Multipar:** configurado por defecto en `USDT/VES`, compatible con cualquier par disponible en Binance P2P (`COP`, `BRL`, `ARS`, `EUR`, `BTC`, `USDC`, etc.).
- **Ligera y tipada:** Python 3.10+, única dependencia `requests`, incluye `py.typed`.

## Instalación

```bash
pip install binance-p2p-rate-fetch
```

Para uso aislado como CLI en servidores no-Python (PHP, Node, Go, crons de Bash):

```bash
pipx install binance-p2p-rate-fetch
```

## Uso como librería Python

```python
from binance_p2p_rate_fetch import fetch_p2p_snapshot, fetch_trade_methods, to_dict, to_json

# Consultar métodos de pago válidos para un fiat
methods = fetch_trade_methods("VES")
print([m.identifier for m in methods[:5]])

# Tasa consolidada (mid por defecto sobre BUY y SELL)
snapshot = fetch_p2p_snapshot(
    asset="USDT",
    fiat="VES",
    pay_types=["PagoMovil"],
    amount=100000,
    min_finish_rate=0.95,
)

print(snapshot.price)                # Decimal('1105.1900')
print(to_dict(snapshot))             # Payload compacto (solo fiat_per_asset y asset_per_fiat)
print(to_json(snapshot, detailed=True))  # Desglose completo con buy, sell, filtros y spread
```

Para pruebas offline o parseo de respuestas JSON guardadas:

```python
from binance_p2p_rate_fetch import parse_adv_search_response

summary = parse_adv_search_response(raw_json_dict, method="median")
```

## Uso desde la CLI

```bash
# Por defecto: tasa mid USDT/VES en JSON compacto
binance-p2p-rate-fetch

# Filtrado por método de pago y monto operable en VES
binance-p2p-rate-fetch --pay-types PagoMovil --amount 100000

# Desglose completo (buy, sell, min, max, sample_size, spread_pct, filters)
binance-p2p-rate-fetch --pay-types PagoMovil --amount 100000 --detailed

# Consultar otro par cripto/fiat
binance-p2p-rate-fetch --asset USDT --fiat COP --compact

# Listar identificadores válidos de métodos de pago para un fiat
binance-p2p-rate-fetch --list-pay-types --fiat VES --format csv

# Salida CSV escrita de forma atómica en disco
binance-p2p-rate-fetch --format csv --pay-types PagoMovil --amount 100000 --output /var/cache/p2p/usdt_ves.csv

# Ejecución como módulo Python (útil en crons sin PATH)
python3 -m binance_p2p_rate_fetch --compact
```

### Esquema JSON por defecto (`schema_version: "1.0"`)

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

Con `--detailed` (o `detailed=True`), el objeto conserva las mismas claves raíz y añade `method`, `filters`, `buy`, `sell` y `spread_pct`.

### Códigos de salida

| Código | Significado |
| :--- | :--- |
| `0` | Éxito (`stdout` contiene JSON/CSV válido, o `--output` se escribió de forma atómica). |
| `2` | Argumentos o filtros inválidos (`BinanceValidationError` / `ValueError`). |
| `3` | Error de red o geo-bloqueo `HTTP 451` (`BinanceNetworkError`), respuesta malformada (`BinanceParseError`) o libro vacío tras aplicar filtros (`BinanceNoOffersError`). |
| `4` | Error de E/S en el sistema de archivos al escribir `--output`. |

Cuando `--format json` está activo, los errores se emiten por `stderr` como `{"error": {"type": "...", "message": "..."}}`, manteniendo `stdout` limpio.

## Nota sobre geo-bloqueo (`HTTP 451`) y proxies

Binance restringe peticiones desde ciertas regiones (como servidores alojados en Estados Unidos) devolviendo `HTTP 451`. El cliente no reintenta respuestas `451` y propaga un error claro (`BinanceNetworkError`). Como la librería usa `requests`, puedes enrutar las consultas configurando las variables de entorno estándar `HTTPS_PROXY` / `HTTP_PROXY` sin modificar el código.

## Licencia

MIT — ver [LICENSE](LICENSE).
