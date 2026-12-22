"""End-to-end integration tests for PricingEngine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from pricing_engine.engine import PricingEngine
from pricing_engine.exceptions import OrderValidationError
from pricing_engine.models import Order


@pytest.fixture
def engine() -> PricingEngine:
    return PricingEngine.from_config_file()


def test_basic_price_without_discounts(engine: PricingEngine) -> None:
    """Scenario 1: General customer on zero-rated book gets exact original amount."""
    order = Order(
        product_id="BK-1",
        product_name="Primer Book",
        product_category="books",
        unit_price=Decimal("400.00"),
        quantity=1,
        customer_type="general",
        rural_education_eligible=False,
        order_date=date(2026, 12, 22),
    )
    breakdown = engine.calculate(order)
    assert breakdown.subtotal == Decimal("400.00")
    assert breakdown.applied_discounts == ()
    assert breakdown.total_discount_savings == Decimal("0.00")
    assert breakdown.gst_breakdown.gst_amount == Decimal("0.00")
    assert breakdown.final_payable_amount == Decimal("400.00")


def test_multiple_product_quantities(engine: PricingEngine) -> None:
    """Scenario 5: Subtotal scales cleanly across multiple quantities."""
    order = Order(
        product_id="SL-1",
        product_name="Solar Study Lamp",
        product_category="solar_lamps",
        unit_price=Decimal("250.50"),
        quantity=4,
        customer_type="general",
        rural_education_eligible=False,
        order_date=date(2026, 12, 22),
    )
    breakdown = engine.calculate(order)
    # 250.50 * 4 = 1002.00; 5% fixed GST on solar_lamps = 50.10; total = 1052.10
    assert breakdown.subtotal == Decimal("1002.00")
    assert breakdown.gst_breakdown.gst_amount == Decimal("50.10")
    assert breakdown.final_payable_amount == Decimal("1052.10")


def test_gst_calculated_after_discounts(engine: PricingEngine) -> None:
    """Scenario 26: Discounts push taxable value into a lower GST slab."""
    order = Order(
        product_id="KIT-SLAB",
        product_name="Rural Education Kit",
        product_category="education_kits",
        unit_price=Decimal("1000.00"),
        quantity=1,
        customer_type="student",
        rural_education_eligible=False,
        order_date=date(2026, 12, 22),
    )
    breakdown = engine.calculate(order)
    # Original 1000.00 would be SLAB_12 (12%), but after 10% student discount -> 900.00 (SLAB_5, 5%).
    assert breakdown.taxable_amount == Decimal("900.00")
    assert breakdown.gst_breakdown.slab_id == "SLAB_5"
    assert breakdown.gst_breakdown.rate_percent == Decimal("5")
    assert breakdown.gst_breakdown.gst_amount == Decimal("45.00")
    assert breakdown.final_payable_amount == Decimal("945.00")


def test_zero_priced_order(engine: PricingEngine) -> None:
    """Scenario 27: Free donated kit (₹0.00) produces ₹0.00 payable without errors."""
    order = Order(
        product_id="FREE-1",
        product_name="Donated Kit",
        product_category="education_kits",
        unit_price=Decimal("0.00"),
        quantity=3,
        customer_type="student",
        rural_education_eligible=True,
        order_date=date(2026, 12, 22),
        coupon_code="EDU50",
    )
    breakdown = engine.calculate(order)
    assert breakdown.subtotal == Decimal("0.00")
    assert breakdown.total_discount_savings == Decimal("0.00")
    assert breakdown.gst_breakdown.gst_amount == Decimal("0.00")
    assert breakdown.final_payable_amount == Decimal("0.00")


def test_negative_price_rejected(engine: PricingEngine) -> None:
    """Scenario 28: Negative unit_price raises OrderValidationError."""
    order = Order(
        product_id="BAD-1",
        product_name="Bad Item",
        product_category="books",
        unit_price=Decimal("-10.00"),
        quantity=1,
        customer_type="student",
        rural_education_eligible=True,
        order_date=date(2026, 12, 22),
    )
    with pytest.raises(OrderValidationError, match="negative"):
        engine.calculate(order)


@pytest.mark.parametrize("bad_qty", [0, -5, True, "2"])
def test_invalid_quantity_rejected(engine: PricingEngine, bad_qty) -> None:
    """Scenario 29: Zero, negative, boolean, or non-integer quantities fail validation."""
    order = Order(
        product_id="BAD-Q",
        product_name="Bad Qty",
        product_category="books",
        unit_price=Decimal("100.00"),
        quantity=bad_qty,
        customer_type="general",
        rural_education_eligible=False,
        order_date=date(2026, 12, 22),
    )
    with pytest.raises(OrderValidationError, match="quantity"):
        engine.calculate(order)


def test_float_unit_price_rejected(engine: PricingEngine) -> None:
    """Passing a binary float directly must raise OrderValidationError."""
    order = Order(
        product_id="FLT-1",
        product_name="Float Test",
        product_category="books",
        unit_price=100.5,  # type: ignore[arg-type]
        quantity=1,
        customer_type="general",
        rural_education_eligible=False,
        order_date=date(2026, 12, 22),
    )
    with pytest.raises(OrderValidationError, match="must not be a float"):
        engine.calculate(order)


def test_combined_discount_coupon_and_gst_sample_scenario(engine: PricingEngine) -> None:
    """Scenario 38: Full NGO sample flow matching exact expected receipt breakdown."""
    order = Order(
        product_id="KIT-001",
        product_name="Rural Education Kit",
        product_category="education_kits",
        unit_price=Decimal("1000.00"),
        quantity=1,
        customer_type="student",
        rural_education_eligible=True,
        order_date=date(2026, 12, 22),
        coupon_code="EDU50",
    )
    breakdown = engine.calculate(order)

    assert breakdown.subtotal == Decimal("1000.00")
    assert [d.rule_id for d in breakdown.applied_discounts] == ["STUDENT10", "RURAL5"]
    assert breakdown.applied_discounts[0].amount == Decimal("100.00")
    assert breakdown.applied_discounts[1].amount == Decimal("45.00")
    assert breakdown.coupon_result is not None and breakdown.coupon_result.applied is True
    assert breakdown.coupon_result.amount == Decimal("50.00")
    assert breakdown.total_discount_savings == Decimal("195.00")
    assert breakdown.taxable_amount == Decimal("805.00")
    assert breakdown.gst_breakdown.rate_percent == Decimal("5")
    assert breakdown.gst_breakdown.gst_amount == Decimal("40.25")
    assert breakdown.final_payable_amount == Decimal("845.25")
    # Exact reconciliation check
    assert breakdown.subtotal - breakdown.total_discount_savings == breakdown.taxable_amount
    assert breakdown.taxable_amount + breakdown.gst_breakdown.gst_amount == breakdown.final_payable_amount
