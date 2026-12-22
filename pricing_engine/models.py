"""Typed dataclass models used across the NGO pricing engine.

All monetary values strictly use ``decimal.Decimal`` so calculations remain
exact down to the paisa without binary floating-point rounding errors.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal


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


@dataclass(frozen=True)
class DiscountRule:
    """A single configurable discount rule loaded from JSON."""

    rule_id: str
    name: str
    discount_type: str
    calculation_type: str  # "percentage" or "fixed"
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


@dataclass(frozen=True)
class CouponRule:
    """A single configurable coupon rule loaded from JSON."""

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


@dataclass(frozen=True)
class GstSlab:
    """A price-based GST slab using half-open range ``[min_amount, max_amount)``."""

    slab_id: str
    min_amount: Decimal
    max_amount: Decimal | None
    rate_percent: Decimal
    description: str


@dataclass(frozen=True)
class CategoryTaxMapping:
    """Maps a product category to its configured GST calculation strategy."""

    category: str
    tax_mode: str  # "zero_rated", "fixed_rate", or "slab_based"
    fixed_rate_percent: Decimal | None
    description: str


@dataclass(frozen=True)
class PricingConfig:
    """Validated root configuration object consumed by the pricing engine."""

    metadata: dict[str, str]
    global_settings: GlobalSettings
    discount_rules: tuple[DiscountRule, ...]
    coupons: dict[str, CouponRule]  # Keyed by normalized uppercase coupon_code
    gst_slabs: tuple[GstSlab, ...]
    category_tax_mappings: dict[str, CategoryTaxMapping]  # Keyed by lowercase category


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


@dataclass(frozen=True)
class RuleEvaluation:
    """Audit record explaining why a discount or coupon was applied or rejected."""

    rule_id: str
    rule_name: str
    rule_kind: str  # "discount" or "coupon"
    applied: bool
    reason: str
    amount_deducted: Decimal = Decimal("0.00")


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


@dataclass(frozen=True)
class CouponResult:
    """Outcome of attempting to validate and apply a coupon code."""

    coupon_code: str | None
    applied: bool
    amount: Decimal
    reason: str
    calculation_type: str | None = None
    configured_value: Decimal | None = None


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
