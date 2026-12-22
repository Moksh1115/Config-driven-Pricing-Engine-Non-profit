"""Tests for discount evaluation, stacking, priority, and exclusivity logic."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from pricing_engine.discounts import apply_discounts
from pricing_engine.models import DiscountRule, GlobalSettings, Order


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


def _make_order(
    unit_price: str = "1000.00",
    quantity: int = 1,
    customer_type: str = "student",
    category: str = "education_kits",
    rural: bool = True,
    order_date: date = date(2026, 12, 22),
) -> Order:
    return Order(
        product_id="P-01",
        product_name="Test Kit",
        product_category=category,
        unit_price=Decimal(unit_price),
        quantity=quantity,
        customer_type=customer_type,
        rural_education_eligible=rural,
        order_date=order_date,
    )


def _make_rule(**overrides) -> DiscountRule:
    defaults = {
        "rule_id": "R1",
        "name": "Rule 1",
        "discount_type": "percentage",
        "calculation_type": "percentage",
        "value": Decimal("10"),
        "priority": 10,
        "active": True,
        "exclusive": False,
        "min_order_amount": Decimal("0.00"),
        "min_quantity": 1,
        "eligible_customer_types": (),
        "eligible_categories": (),
        "requires_rural_eligibility": False,
        "start_date": None,
        "expiry_date": None,
        "max_discount_amount": None,
    }
    defaults.update(overrides)
    return DiscountRule(**defaults)


def test_single_percentage_discount(settings: GlobalSettings) -> None:
    """Scenario 2: Single 10% discount on ₹1,000.00 gives ₹100.00 off."""
    order = _make_order()
    result = apply_discounts(order, Decimal("1000.00"), (_make_rule(value=Decimal("10")),), settings)
    assert result.total_discount_amount == Decimal("100.00")
    assert result.remaining_amount == Decimal("900.00")


def test_single_fixed_discount(settings: GlobalSettings) -> None:
    """Scenario 3: Single fixed ₹150.00 discount on ₹1,000.00 gives ₹850.00 remaining."""
    order = _make_order()
    rule = _make_rule(discount_type="fixed", calculation_type="fixed", value=Decimal("150.00"))
    result = apply_discounts(order, Decimal("1000.00"), (rule,), settings)
    assert result.total_discount_amount == Decimal("150.00")
    assert result.remaining_amount == Decimal("850.00")


def test_multiple_stacked_discounts_sequential(settings: GlobalSettings) -> None:
    """Scenario 4: 10% then 5% applied sequentially on ₹1,000.00 yields ₹855.00."""
    order = _make_order()
    r1 = _make_rule(rule_id="STU10", name="Student 10%", value=Decimal("10"), priority=10)
    r2 = _make_rule(rule_id="RUR5", name="Rural 5%", value=Decimal("5"), priority=20)
    result = apply_discounts(order, Decimal("1000.00"), (r2, r1), settings)  # Intentionally reversed

    assert [d.rule_id for d in result.applied_discounts] == ["STU10", "RUR5"]
    assert result.applied_discounts[0].amount == Decimal("100.00")
    assert result.applied_discounts[1].amount == Decimal("45.00")
    assert result.total_discount_amount == Decimal("145.00")
    assert result.remaining_amount == Decimal("855.00")


def test_discount_priority_ordering(settings: GlobalSettings) -> None:
    """Scenario 6: Fixed discount before percentage yields different result than reversed."""
    order = _make_order()
    fixed_first = _make_rule(
        rule_id="FIX",
        calculation_type="fixed",
        discount_type="fixed",
        value=Decimal("200.00"),
        priority=1,
    )
    pct_second = _make_rule(rule_id="PCT", value=Decimal("10"), priority=2)

    result = apply_discounts(order, Decimal("1000.00"), (pct_second, fixed_first), settings)
    # 1000 - 200 = 800; 10% of 800 = 80; remaining = 720
    assert [d.rule_id for d in result.applied_discounts] == ["FIX", "PCT"]
    assert result.applied_discounts[0].amount == Decimal("200.00")
    assert result.applied_discounts[1].amount == Decimal("80.00")
    assert result.remaining_amount == Decimal("720.00")


def test_exclusive_discount_blocks_other_rules(settings: GlobalSettings) -> None:
    """Scenario 7: Eligible exclusive rule suppresses all non-exclusive rules."""
    order = _make_order()
    excl = _make_rule(rule_id="EXCL20", value=Decimal("20"), priority=5, exclusive=True)
    non_excl = _make_rule(rule_id="NORM10", value=Decimal("10"), priority=1, exclusive=False)

    result = apply_discounts(order, Decimal("1000.00"), (non_excl, excl), settings)
    assert result.exclusive_applied is True
    assert [d.rule_id for d in result.applied_discounts] == ["EXCL20"]
    assert result.total_discount_amount == Decimal("200.00")
    skipped = {ev.rule_id: ev for ev in result.evaluations if not ev.applied}
    assert "EXCL20" in skipped["NORM10"].reason


def test_multiple_conflicting_exclusive_discounts(settings: GlobalSettings) -> None:
    """Scenario 8: Highest-priority eligible exclusive rule wins over lower-priority ones."""
    order = _make_order()
    excl_high = _make_rule(rule_id="EXCL_B", value=Decimal("15"), priority=5, exclusive=True)
    excl_low = _make_rule(rule_id="EXCL_A", value=Decimal("30"), priority=10, exclusive=True)

    result = apply_discounts(order, Decimal("1000.00"), (excl_low, excl_high), settings)
    assert [d.rule_id for d in result.applied_discounts] == ["EXCL_B"]
    assert result.total_discount_amount == Decimal("150.00")


def test_equal_priority_rules_tiebreak_by_rule_id(settings: GlobalSettings) -> None:
    """Scenario 9: Equal priority resolves deterministically by ascending rule_id."""
    order = _make_order()
    rule_z = _make_rule(
        rule_id="Z_FIX",
        calculation_type="fixed",
        discount_type="fixed",
        value=Decimal("100.00"),
        priority=10,
    )
    rule_a = _make_rule(rule_id="A_PCT", value=Decimal("10"), priority=10)

    result = apply_discounts(order, Decimal("1000.00"), (rule_z, rule_a), settings)
    # A_PCT applies before Z_FIX: 1000 - 100 = 900; 900 - 100 = 800
    assert [d.rule_id for d in result.applied_discounts] == ["A_PCT", "Z_FIX"]
    assert result.remaining_amount == Decimal("800.00")


def test_inactive_discount_rule_skipped(settings: GlobalSettings) -> None:
    """Scenario 10: Inactive rules must not apply and record clear rejection reason."""
    order = _make_order()
    rule = _make_rule(rule_id="OFF", active=False)
    result = apply_discounts(order, Decimal("1000.00"), (rule,), settings)
    assert result.applied_discounts == ()
    assert result.evaluations[0].reason == "Rule is inactive."


def test_ineligible_customer_type_rejected(settings: GlobalSettings) -> None:
    """Scenario 11: Customer type mismatch skips rule."""
    order = _make_order(customer_type="general")
    rule = _make_rule(rule_id="STU_ONLY", eligible_customer_types=("student", "school"))
    result = apply_discounts(order, Decimal("1000.00"), (rule,), settings)
    assert result.applied_discounts == ()
    assert "not eligible" in result.evaluations[0].reason


def test_ineligible_product_category_rejected(settings: GlobalSettings) -> None:
    """Scenario 12: Product category mismatch skips rule."""
    order = _make_order(category="books")
    rule = _make_rule(rule_id="STAT_ONLY", eligible_categories=("stationery",))
    result = apply_discounts(order, Decimal("1000.00"), (rule,), settings)
    assert result.applied_discounts == ()
    assert "Product category" in result.evaluations[0].reason


@pytest.mark.parametrize("qty,expected_applied", [(19, False), (20, True), (50, True)])
def test_bulk_quantity_eligibility_boundary(
    settings: GlobalSettings, qty: int, expected_applied: bool
) -> None:
    """Scenario 13: Bulk quantity rule triggers at >= min_quantity."""
    order = _make_order(unit_price="100.00", quantity=qty)
    rule = _make_rule(rule_id="BULK20", discount_type="bulk_purchase", min_quantity=20)
    result = apply_discounts(order, Decimal("100.00") * qty, (rule,), settings)
    assert (len(result.applied_discounts) == 1) is expected_applied


@pytest.mark.parametrize("subtotal,expected_applied", [("499.99", False), ("500.00", True), ("500.01", True)])
def test_minimum_order_boundary(
    settings: GlobalSettings, subtotal: str, expected_applied: bool
) -> None:
    """Scenario 14: Minimum order threshold uses inclusive >= comparison."""
    order = _make_order(unit_price=subtotal)
    rule = _make_rule(rule_id="MIN500", min_order_amount=Decimal("500.00"))
    result = apply_discounts(order, Decimal(subtotal), (rule,), settings)
    assert (len(result.applied_discounts) == 1) is expected_applied


def test_discount_exceeding_subtotal_capped_at_zero(settings: GlobalSettings) -> None:
    """Scenario 30: Fixed discount larger than subtotal never produces a negative balance."""
    order = _make_order(unit_price="200.00")
    rule = _make_rule(
        rule_id="BIGFIX",
        discount_type="fixed",
        calculation_type="fixed",
        value=Decimal("500.00"),
    )
    result = apply_discounts(order, Decimal("200.00"), (rule,), settings)
    assert result.total_discount_amount == Decimal("200.00")
    assert result.remaining_amount == Decimal("0.00")


def test_duplicate_rule_id_not_applied_twice_at_runtime(settings: GlobalSettings) -> None:
    """Runtime guard prevents duplicate rule application even with repeated input."""
    order = _make_order()
    rule = _make_rule(rule_id="DUP10", value=Decimal("10"))
    result = apply_discounts(order, Decimal("1000.00"), (rule, rule), settings)
    assert len(result.applied_discounts) == 1
    assert result.total_discount_amount == Decimal("100.00")
