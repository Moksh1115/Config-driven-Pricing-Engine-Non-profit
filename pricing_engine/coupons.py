"""Configuration-driven coupon validation and application engine.

Invalid, expired, inactive, ineligible, usage-limited, or incompatible coupons
never crash the order calculation; instead they return a clear rejection reason
inside ``CouponResult`` so users understand exactly why the coupon was skipped.

NOTE: This module only *evaluates* (quotes) coupons. It never mutates usage
counters. Transactional coupon redemption with idempotency keys lives in
``app/services/store_service.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from pricing_engine.condition_evaluator import compile_conditions
from pricing_engine.models import (
    CouponResult,
    CouponRule,
    GlobalSettings,
    Order,
    RuleEvaluation,
)
from pricing_engine.utils import (
    format_indian_currency_fast,
    format_indian_date,
    get_quantum,
    get_rounding_mode,
    round_money_fast,
)

_HUNDRED = Decimal("100")


def evaluate_coupon(
    order: Order,
    original_subtotal: Decimal,
    remaining_amount: Decimal,
    coupons: Mapping[str, CouponRule],
    settings: GlobalSettings,
    has_applied_discounts: bool,
    exclusive_discount_applied: bool,
    *,
    quantum: Decimal | None = None,
    rounding_const: str | None = None,
) -> tuple[CouponResult | None, RuleEvaluation | None]:
    """Validate and apply ``order.coupon_code`` if present (quotation only)."""
    q = quantum if quantum is not None else get_quantum(settings.decimal_places)
    r_const = rounding_const if rounding_const is not None else get_rounding_mode(settings.rounding_mode)
    zero = round_money_fast(Decimal("0"), q, r_const)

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
        sub_txt = format_indian_currency_fast(
            original_subtotal, settings.currency_code, settings.locale, settings.decimal_places, settings.rounding_mode
        )
        min_txt = format_indian_currency_fast(
            coupon.min_order_amount, settings.currency_code, settings.locale, settings.decimal_places, settings.rounding_mode
        )
        return _reject(f"Order subtotal {sub_txt} is below coupon minimum {min_txt}.")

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

    if coupon.eligible_regions:
        reg = (order.region or "").strip().lower()
        if not reg or reg not in coupon.eligible_regions:
            allowed = ", ".join(coupon.eligible_regions)
            return _reject(
                f"Region '{order.region or 'unspecified'}' is not eligible for coupon "
                f"'{coupon.coupon_code}' (allowed: {allowed})."
            )

    if coupon.campaign_id:
        camp = (order.campaign_id or "").strip().lower()
        if camp != coupon.campaign_id:
            return _reject(
                f"Coupon '{coupon.coupon_code}' is restricted to campaign '{coupon.campaign_id}'."
            )

    if coupon.requires_rural_eligibility and not order.rural_education_eligible:
        return _reject(
            f"Coupon '{coupon.coupon_code}' requires rural education drive eligibility."
        )

    if coupon.max_uses is not None and order.coupon_usage_count is not None:
        if order.coupon_usage_count >= coupon.max_uses:
            return _reject(
                f"Coupon '{coupon.coupon_code}' has reached its total usage limit ({coupon.max_uses})."
            )

    if coupon.max_uses_per_user is not None and order.user_coupon_usage_count is not None:
        if order.user_coupon_usage_count >= coupon.max_uses_per_user:
            return _reject(
                f"Per-user usage limit ({coupon.max_uses_per_user}) reached for coupon '{coupon.coupon_code}'."
            )

    if coupon.conditions:
        pred = compile_conditions(dict(coupon.conditions))
        if pred is not None:
            ok, cond_reason = pred(order, original_subtotal)
            if not ok:
                return _reject(cond_reason)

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

    if coupon.calculation_type == "percentage":
        raw_amount = (remaining_amount * coupon.value) / _HUNDRED
    else:
        raw_amount = coupon.value

    deduction = round_money_fast(raw_amount, q, r_const)

    capped_note = ""
    if coupon.max_discount_amount is not None:
        max_cap = round_money_fast(coupon.max_discount_amount, q, r_const)
        if deduction > max_cap:
            deduction = max_cap
            cap_txt = format_indian_currency_fast(
                max_cap, settings.currency_code, settings.locale, settings.decimal_places, settings.rounding_mode
            )
            capped_note = f" (capped at maximum {cap_txt})"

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
            calculation_base=remaining_amount,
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
