"""Tests for exact Decimal rounding and Indian locale formatting utilities."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

from pricing_engine.utils import (
    format_indian_currency,
    format_indian_date,
    format_indian_number,
    format_ist_timestamp,
    parse_order_date,
    round_money,
    to_decimal,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("10.005", "10.01"),
        ("10.004", "10.00"),
        ("0.005", "0.01"),
        ("123.455", "123.46"),
        ("-0.001", "0.00"),
    ],
)
def test_decimal_precision_and_round_half_up(raw: str, expected: str) -> None:
    """Scenario 31: ROUND_HALF_UP boundary precision and -0.00 normalization."""
    assert round_money(Decimal(raw)) == Decimal(expected)


def test_to_decimal_rejects_float() -> None:
    """to_decimal must reject float inputs to protect monetary accuracy."""
    with pytest.raises(ValueError, match="must not be a float"):
        to_decimal(0.1)


def test_indian_currency_formatting() -> None:
    """Scenario 32: Currency uses ₹ symbol and Indian digit grouping."""
    assert format_indian_currency(Decimal("1250.50")) == "₹1,250.50"
    assert format_indian_currency(Decimal("1000.00")) == "₹1,000.00"


def test_lakh_and_crore_formatting() -> None:
    """Scenario 33: Thousand, lakh, and crore grouping follow en_IN rules."""
    assert format_indian_number(10000) == "10,000"
    assert format_indian_number(100000) == "1,00,000"
    assert format_indian_number(10000000) == "1,00,00,000"
    assert format_indian_currency(Decimal("100000.00")) == "₹1,00,000.00"
    assert format_indian_currency(Decimal("10000000.00")) == "₹1,00,00,000.00"


def test_indian_date_and_ist_timestamp_handling() -> None:
    """Scenario 34: Dates render DD/MM/YYYY and UTC converts cleanly to IST (UTC+05:30)."""
    assert format_indian_date(date(2026, 12, 22)) == "22/12/2026"
    assert parse_order_date("22/12/2026") == date(2026, 12, 22)
    assert parse_order_date("2026-12-22") == date(2026, 12, 22)

    utc_dt = datetime(2026, 12, 22, 6, 30, 0, tzinfo=timezone.utc)
    ist_str = format_ist_timestamp(utc_dt)
    assert ist_str.startswith("22/12/2026 12:00:00")
    assert "UTC+05:30" in ist_str
    assert "IST" in ist_str
