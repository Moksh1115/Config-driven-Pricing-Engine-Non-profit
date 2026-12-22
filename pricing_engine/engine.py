"""Main orchestration engine combining discounts, coupons, and GST."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from pricing_engine.config_loader import load_config
from pricing_engine.coupons import evaluate_coupon
from pricing_engine.discounts import apply_discounts
from pricing_engine.exceptions import CalculationError
from pricing_engine.gst import calculate_gst
from pricing_engine.models import Order, PricingBreakdown, PricingConfig, RuleEvaluation
from pricing_engine.utils import round_money
from pricing_engine.validators import validate_order


class PricingEngine:
    """Deterministic, configuration-driven pricing engine for NGO orders."""

    def __init__(self, config: PricingConfig) -> None:
        self.config = config

    @classmethod
    def from_config_file(cls, config_path: str | Path | None = None) -> PricingEngine:
        """Create a ``PricingEngine`` directly from a JSON configuration file."""
        return cls(load_config(config_path))

    def calculate(self, order: Order) -> PricingBreakdown:
        """Calculate the complete itemized pricing breakdown for a single order."""
        settings = self.config.global_settings
        validated_order = validate_order(order, self.config)

        # Step 1: Original subtotal using exact Decimal arithmetic.
        subtotal = round_money(
            validated_order.unit_price * Decimal(validated_order.quantity),
            settings.decimal_places,
            settings.rounding_mode,
        )

        # Step 2: Evaluate and apply discount rules using priority & exclusivity policy.
        discount_result = apply_discounts(
            order=validated_order,
            original_subtotal=subtotal,
            rules=self.config.discount_rules,
            settings=settings,
        )

        # Step 3: Validate and apply optional coupon code.
        coupon_result, coupon_eval = evaluate_coupon(
            order=validated_order,
            original_subtotal=subtotal,
            remaining_amount=discount_result.remaining_amount,
            coupons=self.config.coupons,
            settings=settings,
            has_applied_discounts=bool(discount_result.applied_discounts),
            exclusive_discount_applied=discount_result.exclusive_applied,
        )

        coupon_deduction = coupon_result.amount if coupon_result and coupon_result.applied else Decimal("0")
        coupon_deduction = round_money(
            coupon_deduction, settings.decimal_places, settings.rounding_mode
        )

        # Step 4: Compute total savings and taxable amount (never negative).
        zero = round_money(Decimal("0"), settings.decimal_places, settings.rounding_mode)
        total_savings = round_money(
            discount_result.total_discount_amount + coupon_deduction,
            settings.decimal_places,
            settings.rounding_mode,
        )
        post_discount_amount = max(
            round_money(subtotal - total_savings, settings.decimal_places, settings.rounding_mode),
            zero,
        )

        taxable_amount = post_discount_amount if settings.gst_on_discounted_amount else subtotal

        # Step 5: Compute GST using configured category mapping / slabs.
        gst_breakdown = calculate_gst(
            category=validated_order.product_category,
            taxable_amount=taxable_amount,
            category_mappings=self.config.category_tax_mappings,
            gst_slabs=self.config.gst_slabs,
            settings=settings,
        )

        # Step 6: Compute final payable amount and verify exact reconciliation.
        final_payable = round_money(
            post_discount_amount + gst_breakdown.gst_amount,
            settings.decimal_places,
            settings.rounding_mode,
        )

        # Defensive invariant checks so silent rounding drift can never slip through.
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
            tax_disclaimer=self.config.metadata.get("tax_disclaimer", ""),
        )
