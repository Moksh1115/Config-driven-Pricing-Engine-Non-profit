"""Typed dataclass models used across the NGO pricing engine.

All monetary values strictly use ``decimal.Decimal`` so calculations remain
exact down to the paisa without binary floating-point rounding errors.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class GlobalSettings:
    """Global pricing, locale, rounding, and policy configuration."""

    currency_code: str
    locale: str
    timezone: str
    decimal_places: int
    rounding_mode: str
    discount_stacking_mode: str
    allow_coupon_with_exclusive_discount: bool
    gst_on_discounted_amount: bool
    supplier_state: str | None = None
    priority_order: str = "asc"  # "asc" = lower number first (Stage 1 default); "desc" = higher first


@dataclass(frozen=True)
class DiscountTier:
    """A quantity or amount tier for tiered discount rules."""

    min_quantity: int
    calculation_type: str  # "percentage" or "fixed"
    value: Decimal
    max_quantity: int | None = None
    min_amount: Decimal | None = None
    max_discount_amount: Decimal | None = None


@dataclass(frozen=True)
class DiscountRule:
    """A single configurable discount rule loaded from JSON or YAML."""

    rule_id: str
    name: str
    discount_type: str
    calculation_type: str  # "percentage", "fixed", or "tiered"
    value: Decimal
    priority: int
    active: bool
    exclusive: bool
    min_order_amount: Decimal
    min_quantity: int
    eligible_customer_types: tuple[str, ...]
    eligible_categories: tuple[str, ...]
    requires_rural_eligibility: bool
    start_date: date | None
    expiry_date: date | None
    max_discount_amount: Decimal | None = None
    stackable: bool = True
    exclusive_group: str | None = None
    conditions: Mapping[str, Any] | None = None
    tiers: tuple[DiscountTier, ...] = ()
    description: str = ""


@dataclass(frozen=True)
class CouponRule:
    """A single configurable coupon rule loaded from JSON or YAML."""

    coupon_code: str
    description: str
    calculation_type: str  # "percentage" or "fixed"
    value: Decimal
    min_order_amount: Decimal
    max_discount_amount: Decimal | None
    start_date: date | None
    expiry_date: date | None
    active: bool
    eligible_customer_types: tuple[str, ...]
    eligible_categories: tuple[str, ...]
    requires_rural_eligibility: bool
    stackable_with_discounts: bool
    stackable_with_exclusive: bool | None = None
    eligible_regions: tuple[str, ...] = ()
    campaign_id: str | None = None
    max_uses: int | None = None
    max_uses_per_user: int | None = None
    conditions: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class GstSlab:
    """A price-based GST slab using half-open range ``[min_amount, max_amount)``."""

    slab_id: str
    min_amount: Decimal
    max_amount: Decimal | None
    rate_percent: Decimal
    description: str
    effective_from: date | None = None
    effective_until: date | None = None


@dataclass(frozen=True)
class CategoryTaxMapping:
    """Maps a product category to its configured GST calculation strategy."""

    category: str
    tax_mode: str  # "zero_rated", "exempt", "fixed_rate", or "slab_based"
    fixed_rate_percent: Decimal | None
    description: str
    tax_classification: str | None = None
    effective_from: date | None = None
    effective_until: date | None = None
    exempt_reason: str | None = None


@dataclass(frozen=True)
class PricingConfig:
    """Validated root configuration object consumed by the pricing engine."""

    metadata: Mapping[str, str]
    global_settings: GlobalSettings
    discount_rules: tuple[DiscountRule, ...]
    coupons: Mapping[str, CouponRule]  # Keyed by normalized uppercase coupon_code
    gst_slabs: tuple[GstSlab, ...]
    category_tax_mappings: Mapping[str, CategoryTaxMapping]  # Keyed by lowercase category
    schema_version: str = "1.0"
    checksum: str = ""


@dataclass(frozen=True)
class Order:
    """Input order for pricing calculation."""

    product_id: str
    product_name: str
    product_category: str
    unit_price: Decimal
    quantity: int
    customer_type: str
    rural_education_eligible: bool
    order_date: date
    coupon_code: str | None = None
    region: str | None = None
    place_of_supply: str | None = None
    campaign_id: str | None = None
    user_id: str | None = None
    tax_exempt: bool = False
    coupon_usage_count: int | None = None
    user_coupon_usage_count: int | None = None


@dataclass(frozen=True)
class RuleEvaluation:
    """Audit record explaining why a discount or coupon was applied or rejected."""

    rule_id: str
    rule_name: str
    rule_kind: str  # "discount" or "coupon"
    applied: bool
    reason: str
    amount_deducted: Decimal = Decimal("0.00")
    priority: int | None = None


@dataclass(frozen=True)
class AppliedDiscount:
    """Details of a single discount deduction applied to an order."""

    rule_id: str
    name: str
    discount_type: str
    calculation_type: str
    configured_value: Decimal
    amount: Decimal
    remaining_after: Decimal
    exclusive: bool
    priority: int = 0
    calculation_base: Decimal = Decimal("0.00")
    exclusive_group: str | None = None


@dataclass(frozen=True)
class CouponResult:
    """Outcome of attempting to validate and apply a coupon code."""

    coupon_code: str | None
    applied: bool
    amount: Decimal
    reason: str
    calculation_type: str | None = None
    configured_value: Decimal | None = None
    calculation_base: Decimal = Decimal("0.00")


@dataclass(frozen=True)
class GstBreakdown:
    """Separate breakdown of GST calculation for transparency."""

    category: str
    tax_mode: str
    slab_id: str | None
    rate_percent: Decimal
    taxable_amount: Decimal
    gst_amount: Decimal
    note: str
    cgst_rate_percent: Decimal | None = None
    sgst_rate_percent: Decimal | None = None
    igst_rate_percent: Decimal | None = None
    cgst_amount: Decimal | None = None
    sgst_amount: Decimal | None = None
    igst_amount: Decimal | None = None
    place_of_supply: str | None = None
    supply_type: str | None = None  # "intra_state" or "inter_state"
    tax_exempt: bool = False


@dataclass(frozen=True)
class PricingBreakdown:
    """Final itemized pricing result returned by ``PricingEngine.calculate``."""

    order: Order
    subtotal: Decimal
    applied_discounts: tuple[AppliedDiscount, ...]
    coupon_result: CouponResult | None
    taxable_amount: Decimal
    gst_breakdown: GstBreakdown
    total_discount_savings: Decimal
    final_payable_amount: Decimal
    evaluations: tuple[RuleEvaluation, ...] = field(default_factory=tuple)
    currency_code: str = "INR"
    locale: str = "en_IN"
    timezone: str = "Asia/Kolkata"
    tax_disclaimer: str = ""
    calculation_id: str = ""
    calculated_at: str = ""
    config_version: str = ""
    config_checksum: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize breakdown using exact decimal strings (never binary floats)."""
        coupon_data = None
        if self.coupon_result is not None:
            cr = self.coupon_result
            coupon_data = {
                "coupon_code": cr.coupon_code,
                "applied": cr.applied,
                "amount": str(cr.amount),
                "reason": cr.reason,
                "calculation_type": cr.calculation_type,
                "configured_value": str(cr.configured_value) if cr.configured_value is not None else None,
                "calculation_base": str(cr.calculation_base),
            }

        gst = self.gst_breakdown
        return {
            "calculation_id": self.calculation_id,
            "calculated_at": self.calculated_at,
            "config_version": self.config_version,
            "config_checksum": self.config_checksum,
            "currency_code": self.currency_code,
            "locale": self.locale,
            "timezone": self.timezone,
            "order": {
                "product_id": self.order.product_id,
                "product_name": self.order.product_name,
                "product_category": self.order.product_category,
                "unit_price": str(self.order.unit_price),
                "quantity": self.order.quantity,
                "customer_type": self.order.customer_type,
                "rural_education_eligible": self.order.rural_education_eligible,
                "order_date": self.order.order_date.isoformat(),
                "coupon_code": self.order.coupon_code,
                "region": self.order.region,
                "place_of_supply": self.order.place_of_supply,
                "campaign_id": self.order.campaign_id,
                "user_id": self.order.user_id,
                "tax_exempt": self.order.tax_exempt,
            },
            "original_unit_price": str(self.order.unit_price),
            "quantity": self.order.quantity,
            "subtotal": str(self.subtotal),
            "applied_discounts": [
                {
                    "rule_id": d.rule_id,
                    "name": d.name,
                    "discount_type": d.discount_type,
                    "calculation_type": d.calculation_type,
                    "configured_value": str(d.configured_value),
                    "priority": d.priority,
                    "calculation_base": str(d.calculation_base),
                    "amount": str(d.amount),
                    "remaining_after": str(d.remaining_after),
                    "exclusive": d.exclusive,
                    "exclusive_group": d.exclusive_group,
                }
                for d in self.applied_discounts
            ],
            "coupon_result": coupon_data,
            "total_discount_savings": str(self.total_discount_savings),
            "taxable_amount": str(self.taxable_amount),
            "gst_breakdown": {
                "category": gst.category,
                "tax_mode": gst.tax_mode,
                "slab_id": gst.slab_id,
                "rate_percent": str(gst.rate_percent),
                "taxable_amount": str(gst.taxable_amount),
                "gst_amount": str(gst.gst_amount),
                "cgst_rate_percent": str(gst.cgst_rate_percent) if gst.cgst_rate_percent is not None else None,
                "sgst_rate_percent": str(gst.sgst_rate_percent) if gst.sgst_rate_percent is not None else None,
                "igst_rate_percent": str(gst.igst_rate_percent) if gst.igst_rate_percent is not None else None,
                "cgst_amount": str(gst.cgst_amount) if gst.cgst_amount is not None else None,
                "sgst_amount": str(gst.sgst_amount) if gst.sgst_amount is not None else None,
                "igst_amount": str(gst.igst_amount) if gst.igst_amount is not None else None,
                "place_of_supply": gst.place_of_supply,
                "supply_type": gst.supply_type,
                "tax_exempt": gst.tax_exempt,
                "note": gst.note,
            },
            "final_payable_amount": str(self.final_payable_amount),
            "evaluations": [
                {
                    "rule_id": ev.rule_id,
                    "rule_name": ev.rule_name,
                    "rule_kind": ev.rule_kind,
                    "applied": ev.applied,
                    "reason": ev.reason,
                    "amount_deducted": str(ev.amount_deducted),
                    "priority": ev.priority,
                }
                for ev in self.evaluations
            ],
            "tax_disclaimer": self.tax_disclaimer,
        }
