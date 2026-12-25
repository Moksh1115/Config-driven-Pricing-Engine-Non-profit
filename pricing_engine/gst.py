"""Configurable GST slab selection and tax calculation module.

All rates and slab boundaries come strictly from configuration files.
Illustrative demonstration rates are NOT legally verified tax advice.
Supports:
- ``zero_rated``, ``exempt``, ``fixed_rate``, and ``slab_based`` modes
- Effective date filtering when slabs/mappings define ``effective_from`` / ``effective_until``
- CGST / SGST (intra-state) and IGST (inter-state) breakdown when
  ``supplier_state`` and ``place_of_supply`` are provided.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from pricing_engine.exceptions import CalculationError, OrderValidationError
from pricing_engine.models import (
    CategoryTaxMapping,
    GlobalSettings,
    GstBreakdown,
    GstSlab,
)
from pricing_engine.utils import get_quantum, get_rounding_mode, round_money_fast

_HUNDRED = Decimal("100")
_TWO = Decimal("2")


def _date_in_window(target: date | None, start: date | None, end: date | None) -> bool:
    if target is None:
        return True
    if start is not None and target < start:
        return False
    if end is not None and target > end:
        return False
    return True


def select_gst_slab(
    taxable_amount: Decimal,
    slabs: tuple[GstSlab, ...],
    *,
    effective_date: date | None = None,
) -> GstSlab:
    """Select the configured GST slab matching ``[min_amount, max_amount)``."""
    for slab in slabs:
        if not _date_in_window(effective_date, slab.effective_from, slab.effective_until):
            continue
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
    category_mappings: Mapping[str, CategoryTaxMapping],
    gst_slabs: tuple[GstSlab, ...],
    settings: GlobalSettings,
    *,
    effective_date: date | None = None,
    place_of_supply: str | None = None,
    tax_exempt: bool = False,
    quantum: Decimal | None = None,
    rounding_const: str | None = None,
) -> GstBreakdown:
    """Calculate GST (and optional CGST/SGST/IGST split) for a category."""
    q = quantum if quantum is not None else get_quantum(settings.decimal_places)
    r_const = rounding_const if rounding_const is not None else get_rounding_mode(settings.rounding_mode)
    zero = round_money_fast(Decimal("0"), q, r_const)

    normalized_category = category.strip().lower()
    mapping = category_mappings.get(normalized_category)
    if mapping is None:
        known = ", ".join(sorted(category_mappings))
        raise OrderValidationError(
            f"Unknown product category '{category}'. Configured categories: {known}."
        )

    if not _date_in_window(effective_date, mapping.effective_from, mapping.effective_until):
        raise CalculationError(
            f"Tax mapping for category '{normalized_category}' is not effective on {effective_date}."
        )

    safe_taxable = round_money_fast(taxable_amount, q, r_const)
    if safe_taxable < zero:
        safe_taxable = zero

    effective_exempt = tax_exempt or mapping.tax_mode == "exempt"

    if tax_exempt:
        rate = Decimal("0")
        slab_id = None
        note = "Order marked tax-exempt (illustrative configuration)."
    elif mapping.tax_mode == "exempt":
        rate = Decimal("0")
        slab_id = None
        extra = f": {mapping.exempt_reason}" if mapping.exempt_reason else ""
        note = f"Exempt category (illustrative demo config){extra}."
    elif mapping.tax_mode == "zero_rated":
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
        slab = select_gst_slab(safe_taxable, gst_slabs, effective_date=effective_date)
        rate = slab.rate_percent
        slab_id = slab.slab_id
        note = f"Matched slab {slab.slab_id}: {slab.description}"
    else:
        raise CalculationError(
            f"Unsupported tax_mode '{mapping.tax_mode}' for category '{normalized_category}'."
        )

    gst_amount = round_money_fast((safe_taxable * rate) / _HUNDRED, q, r_const)

    # Optional CGST/SGST vs IGST split when supplier_state and place_of_supply are known.
    cgst_rate: Decimal | None = None
    sgst_rate: Decimal | None = None
    igst_rate: Decimal | None = None
    cgst_amount: Decimal | None = None
    sgst_amount: Decimal | None = None
    igst_amount: Decimal | None = None
    supply_type: str | None = None
    norm_pos = place_of_supply.strip().upper() if place_of_supply and place_of_supply.strip() else None

    if settings.supplier_state and norm_pos:
        if norm_pos == settings.supplier_state.strip().upper():
            supply_type = "intra_state"
            half_rate = rate / _TWO
            cgst_rate = half_rate
            sgst_rate = rate - half_rate
            cgst_amount = round_money_fast(gst_amount / _TWO, q, r_const)
            sgst_amount = round_money_fast(gst_amount - cgst_amount, q, r_const)
        else:
            supply_type = "inter_state"
            igst_rate = rate
            igst_amount = gst_amount

    return GstBreakdown(
        category=normalized_category,
        tax_mode=mapping.tax_mode,
        slab_id=slab_id,
        rate_percent=rate,
        taxable_amount=safe_taxable,
        gst_amount=gst_amount,
        note=note,
        cgst_rate_percent=cgst_rate,
        sgst_rate_percent=sgst_rate,
        igst_rate_percent=igst_rate,
        cgst_amount=cgst_amount,
        sgst_amount=sgst_amount,
        igst_amount=igst_amount,
        place_of_supply=norm_pos,
        supply_type=supply_type,
        tax_exempt=effective_exempt,
    )
