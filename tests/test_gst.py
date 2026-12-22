"""Tests for configurable GST slab selection and category tax calculation."""

from __future__ import annotations

from decimal import Decimal

import pytest

from pricing_engine.config_loader import load_config
from pricing_engine.exceptions import OrderValidationError
from pricing_engine.gst import calculate_gst, select_gst_slab


@pytest.fixture
def config():
    return load_config()


def test_zero_gst_category_calculation(config) -> None:
    """Scenario 23: Zero-rated category produces ₹0.00 GST."""
    breakdown = calculate_gst(
        "books", Decimal("1500.00"), config.category_tax_mappings, config.gst_slabs, config.global_settings
    )
    assert breakdown.rate_percent == Decimal("0")
    assert breakdown.gst_amount == Decimal("0.00")
    assert breakdown.tax_mode == "zero_rated"


def test_configured_fixed_gst_calculation(config) -> None:
    """Scenario 24: Fixed-rate category applies configured GST percentage."""
    breakdown = calculate_gst(
        "stationery",
        Decimal("1000.00"),
        config.category_tax_mappings,
        config.gst_slabs,
        config.global_settings,
    )
    assert breakdown.rate_percent == Decimal("12")
    assert breakdown.gst_amount == Decimal("120.00")


@pytest.mark.parametrize(
    "amount,expected_slab,expected_rate",
    [
        ("0.00", "SLAB_0", "0"),
        ("499.99", "SLAB_0", "0"),
        ("500.00", "SLAB_5", "5"),
        ("999.99", "SLAB_5", "5"),
        ("1000.00", "SLAB_12", "12"),
        ("2499.99", "SLAB_12", "12"),
        ("2500.00", "SLAB_18", "18"),
        ("100000.00", "SLAB_18", "18"),
    ],
)
def test_gst_slab_boundaries(config, amount: str, expected_slab: str, expected_rate: str) -> None:
    """Scenario 25: Exact boundary checks for half-open GST slabs [min, max)."""
    slab = select_gst_slab(Decimal(amount), config.gst_slabs)
    assert slab.slab_id == expected_slab
    assert slab.rate_percent == Decimal(expected_rate)


def test_unknown_category_raises_order_validation_error(config) -> None:
    """Unknown categories must fail loudly rather than guessing a GST rate."""
    with pytest.raises(OrderValidationError, match="Unknown product category"):
        calculate_gst(
            "unknown_item",
            Decimal("500.00"),
            config.category_tax_mappings,
            config.gst_slabs,
            config.global_settings,
        )
