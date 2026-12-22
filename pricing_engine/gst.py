"""Configurable GST slab selection and tax calculation module.

All rates and slab boundaries come strictly from ``config/rules.json``.
No GST rates are hardcoded in Python source code.
"""

from __future__ import annotations

from decimal import Decimal

from pricing_engine.exceptions import CalculationError, OrderValidationError
from pricing_engine.models import (
    CategoryTaxMapping,
    GlobalSettings,
    GstBreakdown,
    GstSlab,
)
from pricing_engine.utils import round_money


def select_gst_slab(taxable_amount: Decimal, slabs: tuple[GstSlab, ...]) -> GstSlab:
    """Select the configured GST slab matching ``[min_amount, max_amount)``."""
    for slab in slabs:
        lower_ok = taxable_amount >= slab.min_amount
        upper_ok = slab.max_amount is None or taxable_amount < slab.max_amount
        if lower_ok and upper_ok:
            return slab

    raise CalculationError(
        f"No configured GST slab matches taxable amount {taxable_amount}."
    )


def calculate_gst(
    category: str,
    taxable_amount: Decimal,
    category_mappings: dict[str, CategoryTaxMapping],
    gst_slabs: tuple[GstSlab, ...],
    settings: GlobalSettings,
) -> GstBreakdown:
    """Calculate GST for the given category and taxable amount."""
    normalized_category = category.strip().lower()
    mapping = category_mappings.get(normalized_category)
    if mapping is None:
        known = ", ".join(sorted(category_mappings))
        raise OrderValidationError(
            f"Unknown product category '{category}'. Configured categories: {known}."
        )

    safe_taxable = max(
        round_money(taxable_amount, settings.decimal_places, settings.rounding_mode),
        round_money(Decimal("0"), settings.decimal_places, settings.rounding_mode),
    )

    if mapping.tax_mode == "zero_rated":
        rate = Decimal("0")
        slab_id = None
        note = "Zero-rated category (illustrative demo config)."
    elif mapping.tax_mode == "fixed_rate":
        if mapping.fixed_rate_percent is None:
            raise CalculationError(
                f"Category '{normalized_category}' missing fixed_rate_percent."
            )
        rate = mapping.fixed_rate_percent
        slab_id = None
        note = f"Fixed category rate (illustrative demo config): {mapping.description}"
    elif mapping.tax_mode == "slab_based":
        slab = select_gst_slab(safe_taxable, gst_slabs)
        rate = slab.rate_percent
        slab_id = slab.slab_id
        note = f"Matched slab {slab.slab_id}: {slab.description}"
    else:
        raise CalculationError(
            f"Unsupported tax_mode '{mapping.tax_mode}' for category '{normalized_category}'."
        )

    gst_amount = round_money(
        (safe_taxable * rate) / Decimal("100"),
        settings.decimal_places,
        settings.rounding_mode,
    )

    return GstBreakdown(
        category=normalized_category,
        tax_mode=mapping.tax_mode,
        slab_id=slab_id,
        rate_percent=rate,
        taxable_amount=safe_taxable,
        gst_amount=gst_amount,
        note=note,
    )
