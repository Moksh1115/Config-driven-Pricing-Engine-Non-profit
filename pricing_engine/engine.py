"""Main orchestration engine combining discounts, coupons, and GST."""

from __future__ import annotations

import threading
import uuid
from decimal import Decimal
from pathlib import Path

from pricing_engine.condition_evaluator import PredicateFn, compile_conditions
from pricing_engine.config_loader import load_config
from pricing_engine.coupons import evaluate_coupon
from pricing_engine.discounts import apply_discounts
from pricing_engine.exceptions import CalculationError
from pricing_engine.gst import calculate_gst
from pricing_engine.models import Order, PricingBreakdown, PricingConfig, RuleEvaluation
from pricing_engine.utils import (
    current_ist_datetime,
    get_quantum,
    get_rounding_mode,
    round_money_fast,
)
from pricing_engine.validators import validate_order


class PricingEngine:
    """Deterministic, thread-safe, configuration-driven pricing engine."""

    def __init__(self, config: PricingConfig) -> None:
        self._lock = threading.RLock()
        self._config: PricingConfig = config
        self._quantum: Decimal = get_quantum(config.global_settings.decimal_places)
        self._rounding_const: str = get_rounding_mode(config.global_settings.rounding_mode)
        self._zero: Decimal = round_money_fast(Decimal("0"), self._quantum, self._rounding_const)
        self._compiled_conditions: dict[str, PredicateFn | None] = self._compile_rule_conditions(config)
        self._sorted_rules = self._sort_rules(config)

    @staticmethod
    def _compile_rule_conditions(config: PricingConfig) -> dict[str, PredicateFn | None]:
        compiled: dict[str, PredicateFn | None] = {}
        for rule in config.discount_rules:
            compiled[rule.rule_id] = compile_conditions(dict(rule.conditions)) if rule.conditions else None
        return compiled

    @staticmethod
    def _sort_rules(config: PricingConfig):
        desc = config.global_settings.priority_order == "desc"
        key_fn = (lambda r: (-r.priority, r.rule_id)) if desc else (lambda r: (r.priority, r.rule_id))
        return tuple(sorted(config.discount_rules, key=key_fn))

    @property
    def config(self) -> PricingConfig:
        """Current immutable pricing configuration snapshot."""
        return self._config

    def swap_config(self, new_config: PricingConfig) -> None:
        """Atomically replace the active configuration snapshot."""
        new_quantum = get_quantum(new_config.global_settings.decimal_places)
        new_rounding = get_rounding_mode(new_config.global_settings.rounding_mode)
        new_zero = round_money_fast(Decimal("0"), new_quantum, new_rounding)
        new_compiled = self._compile_rule_conditions(new_config)
        new_sorted = self._sort_rules(new_config)
        with self._lock:
            self._config = new_config
            self._quantum = new_quantum
            self._rounding_const = new_rounding
            self._zero = new_zero
            self._compiled_conditions = new_compiled
            self._sorted_rules = new_sorted

    @classmethod
    def from_config_file(
        cls,
        config_path: str | Path | None = None,
        *,
        use_cache: bool = False,
        validate_schema: bool = False,
    ) -> PricingEngine:
        """Create a ``PricingEngine`` directly from a JSON or YAML configuration file."""
        return cls(
            load_config(config_path, use_cache=use_cache, validate_schema=validate_schema)
        )

    def calculate(self, order: Order) -> PricingBreakdown:
        """Calculate the complete itemized pricing breakdown for a single order."""
        # Capture an atomic snapshot so concurrent swap_config calls never tear a calculation.
        with self._lock:
            config = self._config
            quantum = self._quantum
            rounding_const = self._rounding_const
            zero = self._zero
            compiled_conditions = self._compiled_conditions
            sorted_rules = self._sorted_rules

        settings = config.global_settings
        validated_order = validate_order(order, config)

        # Step 1: Original subtotal using exact Decimal arithmetic.
        subtotal = round_money_fast(
            validated_order.unit_price * Decimal(validated_order.quantity),
            quantum,
            rounding_const,
        )

        # Step 2: Evaluate and apply discount rules using priority & exclusivity policy.
        discount_result = apply_discounts(
            order=validated_order,
            original_subtotal=subtotal,
            rules=sorted_rules,
            settings=settings,
            rules_presorted=True,
            compiled_conditions=compiled_conditions,
            quantum=quantum,
            rounding_const=rounding_const,
        )

        # Step 3: Validate and apply optional coupon code (quotation only).
        coupon_result, coupon_eval = evaluate_coupon(
            order=validated_order,
            original_subtotal=subtotal,
            remaining_amount=discount_result.remaining_amount,
            coupons=config.coupons,
            settings=settings,
            has_applied_discounts=bool(discount_result.applied_discounts),
            exclusive_discount_applied=discount_result.exclusive_applied,
            quantum=quantum,
            rounding_const=rounding_const,
        )

        coupon_deduction = (
            coupon_result.amount if coupon_result and coupon_result.applied else zero
        )
        coupon_deduction = round_money_fast(coupon_deduction, quantum, rounding_const)

        # Step 4: Compute total savings and taxable amount (never negative).
        total_savings = round_money_fast(
            discount_result.total_discount_amount + coupon_deduction,
            quantum,
            rounding_const,
        )
        post_discount_amount = round_money_fast(
            subtotal - total_savings, quantum, rounding_const
        )
        if post_discount_amount < zero:
            post_discount_amount = zero

        taxable_amount = post_discount_amount if settings.gst_on_discounted_amount else subtotal

        # Step 5: Compute GST using configured category mapping / slabs.
        gst_breakdown = calculate_gst(
            category=validated_order.product_category,
            taxable_amount=taxable_amount,
            category_mappings=config.category_tax_mappings,
            gst_slabs=config.gst_slabs,
            settings=settings,
            effective_date=validated_order.order_date,
            place_of_supply=validated_order.place_of_supply,
            tax_exempt=validated_order.tax_exempt,
            quantum=quantum,
            rounding_const=rounding_const,
        )

        # Step 6: Compute final payable amount and verify exact reconciliation.
        final_payable = round_money_fast(
            post_discount_amount + gst_breakdown.gst_amount,
            quantum,
            rounding_const,
        )

        if settings.gst_on_discounted_amount:
            if subtotal - total_savings != taxable_amount:
                raise CalculationError(
                    "Pricing reconciliation failed: subtotal - total_savings != taxable_amount."
                )
        if post_discount_amount + gst_breakdown.gst_amount != final_payable:
            raise CalculationError(
                "Pricing reconciliation failed: post_discount + GST != final_payable."
            )
        if final_payable < zero or taxable_amount < zero or total_savings < zero:
            raise CalculationError("Pricing engine produced a negative monetary value.")

        evaluations: list[RuleEvaluation] = list(discount_result.evaluations)
        if coupon_eval is not None:
            evaluations.append(coupon_eval)

        calc_id = f"calc_{uuid.uuid4().hex[:16]}"
        calc_ts = current_ist_datetime(settings.timezone).isoformat()

        return PricingBreakdown(
            order=validated_order,
            subtotal=subtotal,
            applied_discounts=discount_result.applied_discounts,
            coupon_result=coupon_result,
            taxable_amount=taxable_amount,
            gst_breakdown=gst_breakdown,
            total_discount_savings=total_savings,
            final_payable_amount=final_payable,
            evaluations=tuple(evaluations),
            currency_code=settings.currency_code,
            locale=settings.locale,
            timezone=settings.timezone,
            tax_disclaimer=config.metadata.get("tax_disclaimer", ""),
            calculation_id=calc_id,
            calculated_at=calc_ts,
            config_version=config.metadata.get("version", "1.0.0"),
            config_checksum=config.checksum,
        )
