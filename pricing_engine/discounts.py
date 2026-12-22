"""Generic configuration-driven discount evaluator, priority sorter, and stacker.

Design highlights:
- No discount names or values are hardcoded here.
- Lower priority numbers represent higher priority (e.g., 5 beats 10).
- Ties are resolved deterministically by ascending ``rule_id``.
- If any eligible rule is marked ``exclusive=True``, only the single
  highest-priority eligible exclusive rule is applied.
- Otherwise, all eligible non-exclusive rules stack sequentially on the
  remaining balance, and the balance is never allowed to drop below ``0.00``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from pricing_engine.models import (
    AppliedDiscount,
    DiscountRule,
    GlobalSettings,
    Order,
    RuleEvaluation,
)
from pricing_engine.utils import format_indian_currency, format_indian_date, round_money


@dataclass(frozen=True)
class DiscountApplicationResult:
    """Combined output of evaluating and applying discount rules."""

    applied_discounts: tuple[AppliedDiscount, ...]
    total_discount_amount: Decimal
    remaining_amount: Decimal
    exclusive_applied: bool
    evaluations: tuple[RuleEvaluation, ...]


def check_discount_eligibility(
    rule: DiscountRule,
    order: Order,
    original_subtotal: Decimal,
    settings: GlobalSettings,
) -> tuple[bool, str]:
    """Return ``(is_eligible, reason)`` for a single discount rule."""
    if not rule.active:
        return False, "Rule is inactive."

    if rule.start_date is not None and order.order_date < rule.start_date:
        return False, f"Rule starts on {format_indian_date(rule.start_date)}."

    if rule.expiry_date is not None and order.order_date > rule.expiry_date:
        return False, f"Rule expired on {format_indian_date(rule.expiry_date)}."

    if original_subtotal < rule.min_order_amount:
        return (
            False,
            f"Order subtotal {format_indian_currency(original_subtotal, settings.currency_code, settings.locale)} "
            f"is below minimum required {format_indian_currency(rule.min_order_amount, settings.currency_code, settings.locale)}.",
        )

    if order.quantity < rule.min_quantity:
        return (
            False,
            f"Order quantity {order.quantity} is below minimum required {rule.min_quantity}.",
        )

    if rule.eligible_customer_types and order.customer_type.lower() not in rule.eligible_customer_types:
        allowed = ", ".join(rule.eligible_customer_types)
        return (
            False,
            f"Customer type '{order.customer_type}' is not eligible (allowed: {allowed}).",
        )

    if rule.eligible_categories and order.product_category.lower() not in rule.eligible_categories:
        allowed = ", ".join(rule.eligible_categories)
        return (
            False,
            f"Product category '{order.product_category}' is not eligible (allowed: {allowed}).",
        )

    if rule.requires_rural_eligibility and not order.rural_education_eligible:
        return False, "Order is not marked eligible for rural education drives."

    return True, "Eligible."


def _compute_rule_deduction(
    rule: DiscountRule,
    remaining_amount: Decimal,
    settings: GlobalSettings,
) -> Decimal:
    """Compute the exact rounded deduction for a rule without going negative."""
    if rule.calculation_type == "percentage":
        raw_amount = (remaining_amount * rule.value) / Decimal("100")
    else:
        raw_amount = rule.value

    rounded = round_money(raw_amount, settings.decimal_places, settings.rounding_mode)

    if rule.max_discount_amount is not None:
        cap = round_money(rule.max_discount_amount, settings.decimal_places, settings.rounding_mode)
        rounded = min(rounded, cap)

    # Never allow the deduction to push the remaining balance below zero.
    return min(rounded, remaining_amount)


def apply_discounts(
    order: Order,
    original_subtotal: Decimal,
    rules: tuple[DiscountRule, ...],
    settings: GlobalSettings,
) -> DiscountApplicationResult:
    """Evaluate, prioritize, deduplicate, and apply eligible discount rules."""
    zero = round_money(Decimal("0"), settings.decimal_places, settings.rounding_mode)

    # Sort deterministically by (priority ASC, rule_id ASC).
    ordered_rules = sorted(rules, key=lambda r: (r.priority, r.rule_id))

    seen_rule_ids: set[str] = set()
    eligible_rules: list[DiscountRule] = []
    evaluations: list[RuleEvaluation] = []

    for rule in ordered_rules:
        # Guard against duplicate rule application even if called with raw tuples.
        if rule.rule_id in seen_rule_ids:
            evaluations.append(
                RuleEvaluation(
                    rule_id=rule.rule_id,
                    rule_name=rule.name,
                    rule_kind="discount",
                    applied=False,
                    reason="Skipped duplicate rule ID.",
                )
            )
            continue
        seen_rule_ids.add(rule.rule_id)

        is_eligible, reason = check_discount_eligibility(rule, order, original_subtotal, settings)
        if is_eligible:
            eligible_rules.append(rule)
        else:
            evaluations.append(
                RuleEvaluation(
                    rule_id=rule.rule_id,
                    rule_name=rule.name,
                    rule_kind="discount",
                    applied=False,
                    reason=reason,
                )
            )

    # Enforce exclusive-rule policy: if any eligible rule is exclusive, select only the highest priority one.
    eligible_exclusive = [r for r in eligible_rules if r.exclusive]
    selected_rules: list[DiscountRule] = []
    exclusive_applied = False

    if eligible_exclusive:
        winner = eligible_exclusive[0]  # Already sorted by (priority, rule_id)
        selected_rules.append(winner)
        exclusive_applied = True
        for rule in eligible_rules:
            if rule.rule_id != winner.rule_id:
                evaluations.append(
                    RuleEvaluation(
                        rule_id=rule.rule_id,
                        rule_name=rule.name,
                        rule_kind="discount",
                        applied=False,
                        reason=f"Skipped because exclusive rule '{winner.rule_id}' took precedence.",
                    )
                )
    else:
        selected_rules = eligible_rules

    remaining = round_money(original_subtotal, settings.decimal_places, settings.rounding_mode)
    total_deducted = zero
    applied_list: list[AppliedDiscount] = []

    for rule in selected_rules:
        if remaining <= zero:
            evaluations.append(
                RuleEvaluation(
                    rule_id=rule.rule_id,
                    rule_name=rule.name,
                    rule_kind="discount",
                    applied=False,
                    reason="Remaining amount is already ₹0.00.",
                )
            )
            continue

        deduction = _compute_rule_deduction(rule, remaining, settings)
        remaining = round_money(remaining - deduction, settings.decimal_places, settings.rounding_mode)
        total_deducted = round_money(
            total_deducted + deduction, settings.decimal_places, settings.rounding_mode
        )

        applied_list.append(
            AppliedDiscount(
                rule_id=rule.rule_id,
                name=rule.name,
                discount_type=rule.discount_type,
                calculation_type=rule.calculation_type,
                configured_value=rule.value,
                amount=deduction,
                remaining_after=remaining,
                exclusive=rule.exclusive,
            )
        )
        applied_reason = (
            f"Applied exclusive rule (priority {rule.priority})."
            if rule.exclusive
            else f"Applied sequentially (priority {rule.priority})."
        )
        evaluations.append(
            RuleEvaluation(
                rule_id=rule.rule_id,
                rule_name=rule.name,
                rule_kind="discount",
                applied=True,
                reason=applied_reason,
                amount_deducted=deduction,
            )
        )

    return DiscountApplicationResult(
        applied_discounts=tuple(applied_list),
        total_discount_amount=total_deducted,
        remaining_amount=remaining,
        exclusive_applied=exclusive_applied,
        evaluations=tuple(evaluations),
    )
