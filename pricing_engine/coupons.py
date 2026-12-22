"""Configuration-driven coupon validation and application engine.

Invalid, expired, inactive, ineligible, or incompatible coupons never crash
the order calculation; instead they return a clear rejection reason inside
``CouponResult`` so users can understand exactly why the coupon was skipped.
"""

from __future__ import annotations

from decimal import Decimal

from pricing_engine.models import (
    CouponResult,
    CouponRule,
    GlobalSettings,
    Order,
    RuleEvaluation,
)
from pricing_engine.utils import format_indian_currency, format_indian_date, round_money


def evaluate_coupon(
    order: Order,
    original_subtotal: Decimal,
    remaining_amount: Decimal,
    coupons: dict[str, CouponRule],
    settings: GlobalSettings,
    has_applied_discounts: bool,
    exclusive_discount_applied: bool,
) -> tuple[CouponResult | None, RuleEvaluation | None]:
    """Validate and apply ``order.coupon_code`` if present."""
    zero = round_money(Decimal("0"), settings.decimal_places, settings.rounding_mode)

    if not order.coupon_code:
        return None, None

    code = order.coupon_code.strip().upper()
    coupon = coupons.get(code)
    if coupon is None:
        reason = f"Coupon '{code}' does not exist."
        return (
            CouponResult(coupon_code=code, applied=False, amount=zero, reason=reason),
            RuleEvaluation(
                rule_id=code,
                rule_name=f"Coupon {code}",
                rule_kind="coupon",
                applied=False,
                reason=reason,
            ),
        )

    def _reject(reason: str) -> tuple[CouponResult, RuleEvaluation]:
        return (
            CouponResult(
                coupon_code=coupon.coupon_code,
                applied=False,
                amount=zero,
                reason=reason,
                calculation_type=coupon.calculation_type,
                configured_value=coupon.value,
            ),
            RuleEvaluation(
                rule_id=coupon.coupon_code,
                rule_name=f"Coupon {coupon.coupon_code}",
                rule_kind="coupon",
                applied=False,
                reason=reason,
            ),
        )

    if not coupon.active:
        return _reject(f"Coupon '{coupon.coupon_code}' is currently inactive.")

    if coupon.start_date is not None and order.order_date < coupon.start_date:
        return _reject(
            f"Coupon '{coupon.coupon_code}' is not valid until "
            f"{format_indian_date(coupon.start_date)}."
        )

    if coupon.expiry_date is not None and order.order_date > coupon.expiry_date:
        return _reject(
            f"Coupon '{coupon.coupon_code}' expired on "
            f"{format_indian_date(coupon.expiry_date)}."
        )

    if original_subtotal < coupon.min_order_amount:
        return _reject(
            f"Order subtotal "
            f"{format_indian_currency(original_subtotal, settings.currency_code, settings.locale)} "
            f"is below coupon minimum "
            f"{format_indian_currency(coupon.min_order_amount, settings.currency_code, settings.locale)}."
        )

    if coupon.eligible_customer_types and order.customer_type.lower() not in coupon.eligible_customer_types:
        allowed = ", ".join(coupon.eligible_customer_types)
        return _reject(
            f"Customer type '{order.customer_type}' is not eligible for coupon "
            f"'{coupon.coupon_code}' (allowed: {allowed})."
        )

    if coupon.eligible_categories and order.product_category.lower() not in coupon.eligible_categories:
        allowed = ", ".join(coupon.eligible_categories)
        return _reject(
            f"Product category '{order.product_category}' is not eligible for coupon "
            f"'{coupon.coupon_code}' (allowed: {allowed})."
        )

    if coupon.requires_rural_eligibility and not order.rural_education_eligible:
        return _reject(
            f"Coupon '{coupon.coupon_code}' requires rural education drive eligibility."
        )

    # Check discount compatibility rules.
    if exclusive_discount_applied:
        if not settings.allow_coupon_with_exclusive_discount:
            return _reject(
                "Global policy prohibits combining coupons with an exclusive discount."
            )
        if coupon.stackable_with_exclusive is False:
            return _reject(
                f"Coupon '{coupon.coupon_code}' cannot be combined with an exclusive discount."
            )

    if has_applied_discounts and not coupon.stackable_with_discounts:
        return _reject(
            f"Coupon '{coupon.coupon_code}' cannot be combined with other discounts."
        )

    if remaining_amount <= zero:
        return _reject("Remaining order amount is already ₹0.00.")

    # Calculate deduction on the remaining post-discount balance.
    if coupon.calculation_type == "percentage":
        raw_amount = (remaining_amount * coupon.value) / Decimal("100")
    else:
        raw_amount = coupon.value

    deduction = round_money(raw_amount, settings.decimal_places, settings.rounding_mode)

    capped_note = ""
    if coupon.max_discount_amount is not None:
        max_cap = round_money(
            coupon.max_discount_amount, settings.decimal_places, settings.rounding_mode
        )
        if deduction > max_cap:
            deduction = max_cap
            capped_note = (
                f" (capped at maximum "
                f"{format_indian_currency(max_cap, settings.currency_code, settings.locale)})"
            )

    if deduction > remaining_amount:
        deduction = remaining_amount
        capped_note = " (capped at remaining balance)"

    reason = f"Applied coupon '{coupon.coupon_code}'{capped_note}."
    return (
        CouponResult(
            coupon_code=coupon.coupon_code,
            applied=True,
            amount=deduction,
            reason=reason,
            calculation_type=coupon.calculation_type,
            configured_value=coupon.value,
        ),
        RuleEvaluation(
            rule_id=coupon.coupon_code,
            rule_name=f"Coupon {coupon.coupon_code}",
            rule_kind="coupon",
            applied=True,
            reason=reason,
            amount_deducted=deduction,
        ),
    )
