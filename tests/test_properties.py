"""Hypothesis property-based tests for financial invariants of the pricing engine."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import settings as hy_settings
from hypothesis import strategies as st

from pricing_engine.engine import PricingEngine
from pricing_engine.models import Order

_ENGINE = PricingEngine.from_config_file()

_PRICES = st.decimals(min_value=Decimal("0.00"), max_value=Decimal("500000.00"), places=2, allow_nan=False, allow_infinity=False)
_QTYS = st.integers(min_value=1, max_value=200)
_CUSTOMERS = st.sampled_from(["student", "school", "ngo_partner", "community_center", "general"])
_CATEGORIES = st.sampled_from(["education_kits", "books", "stationery", "solar_lamps", "digital_devices", "uniforms"])
_COUPONS = st.sampled_from([None, "EDU50", "LEARN10", "RURAL200", "KITONLY15", "INVALID", "EXPIRED100"])
_DATES = st.dates(min_value=date(2025, 1, 1), max_value=date(2028, 12, 31))


@hy_settings(max_examples=80, deadline=None)
@given(
    unit_price=_PRICES,
    quantity=_QTYS,
    customer_type=_CUSTOMERS,
    category=_CATEGORIES,
    rural=st.booleans(),
    coupon=_COUPONS,
    order_date=_DATES,
)
def test_pricing_invariants_hold_for_arbitrary_orders(
    unit_price: Decimal,
    quantity: int,
    customer_type: str,
    category: str,
    rural: bool,
    coupon: str | None,
    order_date: date,
) -> None:
    order = Order(
        product_id="PROP-1",
        product_name="Property Test Item",
        product_category=category,
        unit_price=unit_price,
        quantity=quantity,
        customer_type=customer_type,
        rural_education_eligible=rural,
        order_date=order_date,
        coupon_code=coupon,
    )
    bd1 = _ENGINE.calculate(order)
    bd2 = _ENGINE.calculate(order)

    # 1. Exact determinism
    assert bd1.final_payable_amount == bd2.final_payable_amount
    assert bd1.total_discount_savings == bd2.total_discount_savings
    assert bd1.gst_breakdown.gst_amount == bd2.gst_breakdown.gst_amount

    # 2. Non-negativity
    assert bd1.subtotal >= Decimal("0.00")
    assert bd1.total_discount_savings >= Decimal("0.00")
    assert bd1.taxable_amount >= Decimal("0.00")
    assert bd1.gst_breakdown.gst_amount >= Decimal("0.00")
    assert bd1.final_payable_amount >= Decimal("0.00")

    # 3. Discounts never exceed original subtotal
    assert bd1.total_discount_savings <= bd1.subtotal

    # 4. Exact reconciliation
    discount_sum = sum((d.amount for d in bd1.applied_discounts), Decimal("0.00"))
    coupon_amt = bd1.coupon_result.amount if (bd1.coupon_result and bd1.coupon_result.applied) else Decimal("0.00")
    assert discount_sum + coupon_amt == bd1.total_discount_savings
    assert bd1.subtotal - bd1.total_discount_savings == bd1.taxable_amount
    assert bd1.taxable_amount + bd1.gst_breakdown.gst_amount == bd1.final_payable_amount
