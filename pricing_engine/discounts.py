"""Generic configuration-driven discount evaluator, priority sorter, and stacker.

Design highlights:
- No discount names or values are hardcoded here.
- Default priority order (``"asc"``): lower numeric priority runs first (e.g., 5 beats 10).
  Configs may opt into ``priority_order: "desc"`` for higher-number-first ordering.
- Ties are resolved deterministically by ascending ``rule_id``.
- Global exclusivity: if any eligible rule is marked ``exclusive=True`` (or
  ``stackable=False`` without an ``exclusive_group``), only the single
  highest-priority eligible globally-exclusive rule is applied.
- Group exclusivity: within each named ``exclusive_group``, only the single
  highest-priority eligible member applies; winners across distinct groups
  stack normally with other compatible stackable rules.
- Sequential stacking deducts from the remaining balance and never drops below ``0.00``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Mapping

from pricing_engine.condition_evaluator import PredicateFn, compile_conditions
from pricing_engine.models import (
    AppliedDiscount,
    DiscountRule,
    DiscountTier,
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


@dataclass(frozen=True)
class DiscountApplicationResult:
    """Combined output of evaluating and applying discount rules."""

    applied_discounts: tuple[AppliedDiscount, ...]
    total_discount_amount: Decimal
    remaining_amount: Decimal
    exclusive_applied: bool
    evaluations: tuple[RuleEvaluation, ...]


def _select_matching_tier(
    tiers: tuple[DiscountTier, ...],
    quantity: int,
    subtotal: Decimal,
) -> DiscountTier | None:
    """Select the highest qualifying tier matching quantity and optional min_amount."""
    best: DiscountTier | None = None
    for tier in tiers:
        if quantity < tier.min_quantity:
            continue
        if tier.max_quantity is not None and quantity > tier.max_quantity:
            continue
        if tier.min_amount is not None and subtotal < tier.min_amount:
            continue
        best = tier
    return best


def check_discount_eligibility(
    rule: DiscountRule,
    order: Order,
    original_subtotal: Decimal,
    settings: GlobalSettings,
    compiled_predicate: PredicateFn | None = None,
) -> tuple[bool, str]:
    """Return ``(is_eligible, reason)`` for a single discount rule."""
    if not rule.active:
        return False, "Rule is inactive."

    if rule.start_date is not None and order.order_date < rule.start_date:
        return False, f"Rule starts on {format_indian_date(rule.start_date)}."

    if rule.expiry_date is not None and order.order_date > rule.expiry_date:
        return False, f"Rule expired on {format_indian_date(rule.expiry_date)}."

    if original_subtotal < rule.min_order_amount:
        sub_txt = format_indian_currency_fast(
            original_subtotal,
            settings.currency_code,
            settings.locale,
            settings.decimal_places,
            settings.rounding_mode,
        )
        min_txt = format_indian_currency_fast(
            rule.min_order_amount,
            settings.currency_code,
            settings.locale,
            settings.decimal_places,
            settings.rounding_mode,
        )
        return (
            False,
            f"Order subtotal {sub_txt} is below minimum required {min_txt}.",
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

    if rule.calculation_type == "tiered" and _select_matching_tier(
        rule.tiers, order.quantity, original_subtotal
    ) is None:
        return False, f"No discount tier matched quantity {order.quantity}."

    pred = compiled_predicate
    if pred is None and rule.conditions:
        pred = compile_conditions(dict(rule.conditions))
    if pred is not None:
        ok, cond_reason = pred(order, original_subtotal)
        if not ok:
            return False, cond_reason

    return True, "Eligible."


def _compute_rule_deduction(
    rule: DiscountRule,
    remaining_amount: Decimal,
    order: Order,
    original_subtotal: Decimal,
    quantum: Decimal,
    rounding_const: str,
) -> tuple[Decimal, str, Decimal]:
    """Compute exact rounded deduction plus effective ``(calc_type, configured_value)``."""
    calc_type = rule.calculation_type
    cfg_val = rule.value
    cap_val = rule.max_discount_amount

    if calc_type == "tiered":
        tier = _select_matching_tier(rule.tiers, order.quantity, original_subtotal)
        if tier is None:
            return Decimal("0"), "fixed", Decimal("0")
        calc_type = tier.calculation_type
        cfg_val = tier.value
        if tier.max_discount_amount is not None:
            cap_val = tier.max_discount_amount

    if calc_type == "percentage":
        raw_amount = (remaining_amount * cfg_val) / _HUNDRED
    else:
        raw_amount = cfg_val

    rounded = round_money_fast(raw_amount, quantum, rounding_const)

    if cap_val is not None:
        cap = round_money_fast(cap_val, quantum, rounding_const)
        if rounded > cap:
            rounded = cap

    if rounded > remaining_amount:
        rounded = remaining_amount
    return rounded, calc_type, cfg_val


def _is_sorted(rules: tuple[DiscountRule, ...], desc: bool) -> bool:
    if len(rules) < 2:
        return True
    prev_k = (-rules[0].priority, rules[0].rule_id) if desc else (rules[0].priority, rules[0].rule_id)
    for r in rules[1:]:
        cur_k = (-r.priority, r.rule_id) if desc else (r.priority, r.rule_id)
        if cur_k < prev_k:
            return False
        prev_k = cur_k
    return True


def apply_discounts(
    order: Order,
    original_subtotal: Decimal,
    rules: tuple[DiscountRule, ...],
    settings: GlobalSettings,
    *,
    rules_presorted: bool = False,
    compiled_conditions: Mapping[str, PredicateFn | None] | None = None,
    quantum: Decimal | None = None,
    rounding_const: str | None = None,
) -> DiscountApplicationResult:
    """Evaluate, prioritize, deduplicate, and apply eligible discount rules."""
    q = quantum if quantum is not None else get_quantum(settings.decimal_places)
    r_const = rounding_const if rounding_const is not None else get_rounding_mode(settings.rounding_mode)
    zero = round_money_fast(Decimal("0"), q, r_const)

    desc = settings.priority_order == "desc"
    if rules_presorted or _is_sorted(rules, desc):
        ordered_rules: tuple[DiscountRule, ...] | list[DiscountRule] = rules
    else:
        ordered_rules = sorted(
            rules,
            key=(lambda r: (-r.priority, r.rule_id)) if desc else (lambda r: (r.priority, r.rule_id)),
        )

    seen_rule_ids: set[str] = set()
    eligible_rules: list[DiscountRule] = []
    evaluations: list[RuleEvaluation] = []

    for rule in ordered_rules:
        if rule.rule_id in seen_rule_ids:
            evaluations.append(
                RuleEvaluation(
                    rule_id=rule.rule_id,
                    rule_name=rule.name,
                    rule_kind="discount",
                    applied=False,
                    reason="Skipped duplicate rule ID.",
                    priority=rule.priority,
                )
            )
            continue
        seen_rule_ids.add(rule.rule_id)

        pred = compiled_conditions.get(rule.rule_id) if compiled_conditions is not None else None
        is_eligible, reason = check_discount_eligibility(
            rule, order, original_subtotal, settings, compiled_predicate=pred
        )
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
                    priority=rule.priority,
                )
            )

    # Step A: Global exclusivity (exclusive=True OR stackable=False without exclusive_group).
    eligible_global_exclusive = [
        r for r in eligible_rules if r.exclusive or (not r.stackable and not r.exclusive_group)
    ]
    selected_rules: list[DiscountRule] = []
    exclusive_applied = False

    if eligible_global_exclusive:
        winner = eligible_global_exclusive[0]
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
                        priority=rule.priority,
                    )
                )
    else:
        # Step B: Named exclusive_group competition (highest-priority eligible per group).
        group_winners: dict[str, str] = {}
        for rule in eligible_rules:
            if rule.exclusive_group:
                existing_winner = group_winners.get(rule.exclusive_group)
                if existing_winner is None:
                    group_winners[rule.exclusive_group] = rule.rule_id
                    selected_rules.append(rule)
                else:
                    evaluations.append(
                        RuleEvaluation(
                            rule_id=rule.rule_id,
                            rule_name=rule.name,
                            rule_kind="discount",
                            applied=False,
                            reason=(
                                f"Skipped because '{existing_winner}' won exclusive group "
                                f"'{rule.exclusive_group}'."
                            ),
                            priority=rule.priority,
                        )
                    )
            else:
                selected_rules.append(rule)

    remaining = round_money_fast(original_subtotal, q, r_const)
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
                    priority=rule.priority,
                )
            )
            continue

        calc_base = remaining
        deduction, eff_calc_type, eff_cfg_val = _compute_rule_deduction(
            rule, remaining, order, original_subtotal, q, r_const
        )
        remaining = round_money_fast(remaining - deduction, q, r_const)
        total_deducted = round_money_fast(total_deducted + deduction, q, r_const)

        applied_list.append(
            AppliedDiscount(
                rule_id=rule.rule_id,
                name=rule.name,
                discount_type=rule.discount_type,
                calculation_type=eff_calc_type,
                configured_value=eff_cfg_val,
                amount=deduction,
                remaining_after=remaining,
                exclusive=rule.exclusive,
                priority=rule.priority,
                calculation_base=calc_base,
                exclusive_group=rule.exclusive_group,
            )
        )
        if rule.exclusive:
            applied_reason = f"Applied exclusive rule (priority {rule.priority})."
        elif rule.exclusive_group:
            applied_reason = (
                f"Applied winner of group '{rule.exclusive_group}' (priority {rule.priority})."
            )
        else:
            applied_reason = f"Applied sequentially (priority {rule.priority})."

        evaluations.append(
            RuleEvaluation(
                rule_id=rule.rule_id,
                rule_name=rule.name,
                rule_kind="discount",
                applied=True,
                reason=applied_reason,
                amount_deducted=deduction,
                priority=rule.priority,
            )
        )

    return DiscountApplicationResult(
        applied_discounts=tuple(applied_list),
        total_discount_amount=total_deducted,
        remaining_amount=remaining,
        exclusive_applied=exclusive_applied,
        evaluations=tuple(evaluations),
    )
