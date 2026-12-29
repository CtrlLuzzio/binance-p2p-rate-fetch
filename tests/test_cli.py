from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

import binance_p2p_rate_fetch.cli as cli_module
from binance_p2p_rate_fetch import (
    BinanceNetworkError,
    BinanceNoOffersError,
    BinanceParseError,
    BinanceValidationError,
    P2PFilters,
    P2PSnapshot,
    SideSummary,
    TradeMethod,
)
from binance_p2p_rate_fetch.cli import (
    EXIT_FETCH_OR_PARSE,
    EXIT_INVALID_ARGS,
    EXIT_IO_ERROR,
    EXIT_OK,
    main,
)

FIXED_SNAPSHOT = P2PSnapshot(
    asset="USDT",
    fiat="VES",
    fetched_at=datetime(2026, 12, 29, 18, 45, 0, tzinfo=timezone.utc),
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


def _mock_fetch_ok(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def fake_fetch(**kwargs: Any) -> P2PSnapshot:
        calls.append(kwargs)
        return FIXED_SNAPSHOT

    monkeypatch.setattr(cli_module, "fetch_p2p_snapshot", fake_fetch)
    return calls


def test_cli_default_json_summary_and_argument_forwarding(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = _mock_fetch_ok(monkeypatch)

    exit_code = main(
        [
            "--asset",
            "USDT",
            "--fiat",
            "VES",
            "--side",
            "both",
            "--method",
            "trimmed_mean",
            "--rows",
            "15",
            "--pay-types",
            "PagoMovil, Banesco",
            "--amount",
            "100000",
            "--min-finish-rate",
            "0.95",
            "--min-orders",
            "50",
            "--all-publishers",
            "--include-promoted",
            "--price-decimals",
            "4",
            "--timeout",
            "8.5",
            "--retries",
            "1",
        ]
    )
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert captured.err == ""
    assert calls == [
        {
            "asset": "USDT",
            "fiat": "VES",
            "side": "both",
            "method": "trimmed_mean",
            "rows": 15,
            "merchant_only": False,
            "pay_types": ["PagoMovil", "Banesco"],
            "amount": "100000",
            "min_finish_rate": "0.95",
            "min_orders": 50,
            "exclude_promoted": False,
            "price_decimals": 4,
            "timeout": 8.5,
            "retries": 1,
        }
    ]

    payload = json.loads(captured.out)
    assert payload["side"] == "mid"
    assert payload["fiat_per_asset"] == "1100.0000"
    assert payload["asset_per_fiat"] == "0.000909090909"
    assert "buy" not in payload
    assert "filters" not in payload


def test_cli_detailed_and_compact_json(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _mock_fetch_ok(monkeypatch)

    exit_code = main(["--detailed", "--compact", "--spread-decimals", "2"])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert captured.err == ""
    assert len(captured.out.strip().splitlines()) == 1

    payload = json.loads(captured.out)
    assert payload["fiat_per_asset"] == "1100.0000"
    assert payload["buy"]["fiat_per_asset"] == "1110.0000"
    assert payload["sell"]["fiat_per_asset"] == "1090.0000"
    assert payload["spread_pct"] == "1.82"
    assert payload["filters"]["pay_types"] == ["PagoMovil"]


def test_cli_csv_default_and_detailed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _mock_fetch_ok(monkeypatch)

    exit_code = main(["--format", "csv", "--inverse-decimals", "6"])
    captured = capsys.readouterr()
    assert exit_code == EXIT_OK
    assert captured.err == ""
    lines = captured.out.strip().splitlines()
    assert len(lines) == 2
    assert lines[0] == "fetched_at,source,asset,fiat,side,fiat_per_asset,asset_per_fiat"
    assert lines[1].endswith(",mid,1100.0000,0.000909")

    exit_code = main(["--format", "csv", "--detailed", "--inverse-decimals", "6"])
    captured = capsys.readouterr()
    assert exit_code == EXIT_OK
    lines = captured.out.strip().splitlines()
    assert len(lines) == 4
    assert [line.split(",")[4] for line in lines[1:]] == ["buy", "sell", "mid"]


@pytest.mark.parametrize("output_format", ["json", "csv"])
def test_cli_list_pay_types(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
) -> None:
    def fake_methods(**kwargs: Any) -> tuple[TradeMethod, ...]:
        assert kwargs["fiat"] == "ves"
        return (
            TradeMethod(identifier="PagoMovil", name="Pago Movil", short_name="Pago Movil"),
            TradeMethod(identifier="BancoDeVenezuela", name="Banco de Venezuela", short_name=None),
        )

    monkeypatch.setattr(cli_module, "fetch_trade_methods", fake_methods)

    exit_code = main(["--list-pay-types", "--fiat", "ves", "--format", output_format])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert captured.err == ""
    if output_format == "json":
        payload = json.loads(captured.out)
        assert payload["fiat"] == "VES"
        assert [m["identifier"] for m in payload["trade_methods"]] == [
            "PagoMovil",
            "BancoDeVenezuela",
        ]
    else:
        lines = captured.out.strip().splitlines()
        assert lines == [
            "identifier,name,short_name",
            "PagoMovil,Pago Movil,Pago Movil",
            "BancoDeVenezuela,Banco de Venezuela,",
        ]


def test_cli_output_writes_atomically_without_tmp_leftover(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    _mock_fetch_ok(monkeypatch)
    out_file = tmp_path / "p2p.json"

    exit_code = main(["--output", str(out_file), "--compact"])
    captured = capsys.readouterr()

    assert exit_code == EXIT_OK
    assert captured.out == ""
    assert captured.err == ""
    assert out_file.exists()
    assert not (tmp_path / ".p2p.json.tmp").exists()
    assert json.loads(out_file.read_text(encoding="utf-8"))["fiat_per_asset"] == "1100.0000"


def test_cli_validation_errors_return_exit_2(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fake_fetch(**kwargs: Any) -> P2PSnapshot:
        raise BinanceValidationError("rows must be between 1 and 50.")

    monkeypatch.setattr(cli_module, "fetch_p2p_snapshot", fake_fetch)

    exit_code = main(["--rows", "999"])
    captured = capsys.readouterr()
    assert exit_code == EXIT_INVALID_ARGS
    assert captured.out == ""
    assert json.loads(captured.err)["error"]["type"] == "BinanceValidationError"

    _mock_fetch_ok(monkeypatch)
    exit_code = main(["--inverse-decimals", "0"])
    captured = capsys.readouterr()
    assert exit_code == EXIT_INVALID_ARGS
    assert json.loads(captured.err)["error"]["type"] == "ValueError"


@pytest.mark.parametrize(
    ("exc", "expected_type"),
    [
        (BinanceNetworkError("HTTP 451 geo-blocked"), "BinanceNetworkError"),
        (BinanceParseError("Invalid JSON"), "BinanceParseError"),
        (BinanceNoOffersError("No tradable offers"), "BinanceNoOffersError"),
    ],
)
@pytest.mark.parametrize("output_format", ["json", "csv"])
def test_cli_fetch_parse_and_empty_errors_return_exit_3(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    exc: Exception,
    expected_type: str,
    output_format: str,
) -> None:
    def fake_fetch(**kwargs: Any) -> P2PSnapshot:
        raise exc

    monkeypatch.setattr(cli_module, "fetch_p2p_snapshot", fake_fetch)

    exit_code = main(["--format", output_format])
    captured = capsys.readouterr()

    assert exit_code == EXIT_FETCH_OR_PARSE
    assert captured.out == ""
    if output_format == "json":
        assert json.loads(captured.err)["error"]["type"] == expected_type
    else:
        assert f"error ({expected_type}):" in captured.err


def test_cli_io_error_returns_exit_4(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    _mock_fetch_ok(monkeypatch)
    missing_dir_target = tmp_path / "missing-dir" / "rates.json"

    exit_code = main(["--output", str(missing_dir_target)])
    captured = capsys.readouterr()

    assert exit_code == EXIT_IO_ERROR
    assert captured.out == ""
    assert json.loads(captured.err)["error"]["type"] == "FileNotFoundError"
