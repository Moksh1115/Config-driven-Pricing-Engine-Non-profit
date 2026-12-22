"""Tests for coupon validation, caps, expiry, and stacking compatibility."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from pricing_engine.coupons import evaluate_coupon
from pricing_engine.models import CouponRule, GlobalSettings, Order


@pytest.fixture
def settings() -> GlobalSettings:
    return GlobalSettings(
        currency_code="INR",
        locale="en_IN",
        timezone="Asia/Kolkata",
        decimal_places=2,
        rounding_mode="ROUND_HALF_UP",
        discount_stacking_mode="sequential",
        allow_coupon_with_exclusive_discount=True,
        gst_on_discounted_amount=True,
    )


def _order(
    coupon_code: str | None,
    unit_price: str = "1000.00",
    order_date: date = date(2026, 12, 22),
    customer_type: str = "student",
    category: str = "education_kits",
    rural: bool = True,
) -> Order:
    return Order(
        product_id="K-1",
        product_name="Kit",
        product_category=category,
        unit_price=Decimal(unit_price),
        quantity=1,
        customer_type=customer_type,
        rural_education_eligible=rural,
        order_date=order_date,
        coupon_code=coupon_code,
    )


@pytest.fixture
def coupon_catalog() -> dict[str, CouponRule]:
    return {
        "EDU50": CouponRule(
            coupon_code="EDU50",
            description="Flat ₹50 off",
            calculation_type="fixed",
            value=Decimal("50.00"),
            min_order_amount=Decimal("200.00"),
            max_discount_amount=None,
            start_date=date(2026, 1, 1),
            expiry_date=date(2027, 12, 31),
            active=True,
            eligible_customer_types=(),
            eligible_categories=(),
            requires_rural_eligibility=False,
            stackable_with_discounts=True,
            stackable_with_exclusive=True,
        ),
        "LEARN10": CouponRule(
            coupon_code="LEARN10",
            description="10% off up to ₹300",
            calculation_type="percentage",
            value=Decimal("10"),
            min_order_amount=Decimal("500.00"),
            max_discount_amount=Decimal("300.00"),
            start_date=date(2026, 1, 1),
            expiry_date=date(2027, 12, 31),
            active=True,
            eligible_customer_types=(),
            eligible_categories=(),
            requires_rural_eligibility=False,
            stackable_with_discounts=True,
            stackable_with_exclusive=False,
        ),
        "EXPIRED100": CouponRule(
            coupon_code="EXPIRED100",
            description="Expired",
            calculation_type="fixed",
            value=Decimal("100.00"),
            min_order_amount=Decimal("100.00"),
            max_discount_amount=None,
            start_date=date(2025, 1, 1),
            expiry_date=date(2025, 12, 31),
            active=True,
            eligible_customer_types=(),
            eligible_categories=(),
            requires_rural_eligibility=False,
            stackable_with_discounts=True,
            stackable_with_exclusive=True,
        ),
        "INACTIVE20": CouponRule(
            coupon_code="INACTIVE20",
            description="Inactive",
            calculation_type="percentage",
            value=Decimal("20"),
            min_order_amount=Decimal("0.00"),
            max_discount_amount=None,
            start_date=None,
            expiry_date=None,
            active=False,
            eligible_customer_types=(),
            eligible_categories=(),
            requires_rural_eligibility=False,
            stackable_with_discounts=True,
            stackable_with_exclusive=False,
        ),
    }


def test_valid_fixed_coupon(settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]) -> None:
    """Scenario 15: Valid fixed coupon deducts exact configured amount."""
    result, ev = evaluate_coupon(
        _order("edu50"), Decimal("1000.00"), Decimal("855.00"), coupon_catalog, settings, True, False
    )
    assert result is not None and result.applied is True
    assert result.amount == Decimal("50.00")
    assert ev is not None and ev.applied is True


def test_valid_percentage_coupon(
    settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]
) -> None:
    """Scenario 16: Valid percentage coupon calculates against remaining amount."""
    result, _ = evaluate_coupon(
        _order("LEARN10"), Decimal("1000.00"), Decimal("855.00"), coupon_catalog, settings, True, False
    )
    assert result is not None and result.applied is True
    assert result.amount == Decimal("85.50")


def test_invalid_coupon_rejected_with_reason(
    settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]
) -> None:
    """Scenario 17: Unknown coupon returns applied=False and explanation."""
    result, ev = evaluate_coupon(
        _order("FAKE999"), Decimal("1000.00"), Decimal("1000.00"), coupon_catalog, settings, False, False
    )
    assert result is not None and result.applied is False
    assert result.amount == Decimal("0.00")
    assert "does not exist" in result.reason
    assert ev is not None and ev.applied is False


def test_expired_coupon_rejected(
    settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]
) -> None:
    """Scenario 18: Expired coupon returns applied=False with Indian expiry date."""
    result, _ = evaluate_coupon(
        _order("EXPIRED100"), Decimal("1000.00"), Decimal("1000.00"), coupon_catalog, settings, False, False
    )
    assert result is not None and result.applied is False
    assert "31/12/2025" in result.reason


def test_inactive_coupon_rejected(
    settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]
) -> None:
    """Scenario 19: Inactive coupon returns applied=False."""
    result, _ = evaluate_coupon(
        _order("INACTIVE20"), Decimal("1000.00"), Decimal("1000.00"), coupon_catalog, settings, False, False
    )
    assert result is not None and result.applied is False
    assert "inactive" in result.reason


def test_coupon_minimum_order_requirement(
    settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]
) -> None:
    """Scenario 20: Coupon rejected when order subtotal is below min_order_amount."""
    result, _ = evaluate_coupon(
        _order("LEARN10", unit_price="499.99"),
        Decimal("499.99"),
        Decimal("499.99"),
        coupon_catalog,
        settings,
        False,
        False,
    )
    assert result is not None and result.applied is False
    assert "below coupon minimum" in result.reason


def test_coupon_maximum_discount_cap(
    settings: GlobalSettings, coupon_catalog: dict[str, CouponRule]
) -> None:
    """Scenario 21: Percentage coupon capped at configured max_discount_amount (₹300.00)."""
    result, _ = evaluate_coupon(
        _order("LEARN10", unit_price="5000.00"),
        Decimal("5000.00"),
        Decimal("5000.00"),
        coupon_catalog,
        settings,
        False,
        False,
    )
    assert result is not None and result.applied is True
    assert result.amount == Decimal("300.00")
    assert "capped at maximum" in result.reason


def test_coupon_and_exclusive_discount_conflict(
    coupon_catalog: dict[str, CouponRule],
) -> None:
    """Scenario 22: Coupon incompatible with exclusive discount is rejected."""
    strict_settings = GlobalSettings(
        currency_code="INR",
        locale="en_IN",
        timezone="Asia/Kolkata",
        decimal_places=2,
        rounding_mode="ROUND_HALF_UP",
        discount_stacking_mode="sequential",
        allow_coupon_with_exclusive_discount=False,
        gst_on_discounted_amount=True,
    )
    # Global prohibition blocks EDU50
    res_global, _ = evaluate_coupon(
        _order("EDU50"), Decimal("1000.00"), Decimal("750.00"), coupon_catalog, strict_settings, True, True
    )
    assert res_global is not None and res_global.applied is False
    assert "Global policy" in res_global.reason

    # Coupon-level prohibition blocks LEARN10 even when global allows
    permissive_settings = GlobalSettings(
        currency_code="INR",
        locale="en_IN",
        timezone="Asia/Kolkata",
        decimal_places=2,
        rounding_mode="ROUND_HALF_UP",
        discount_stacking_mode="sequential",
        allow_coupon_with_exclusive_discount=True,
        gst_on_discounted_amount=True,
    )
    res_coupon, _ = evaluate_coupon(
        _order("LEARN10"),
        Decimal("1000.00"),
        Decimal("750.00"),
        coupon_catalog,
        permissive_settings,
        True,
        True,
    )
    assert res_coupon is not None and res_coupon.applied is False
    assert "exclusive discount" in res_coupon.reason
