"""Validation logic for pricing configuration files and incoming orders.

Centralizing validation keeps rule calculators clean and guarantees that
invalid JSON/YAML structures, bad rates, overlapping GST slabs, duplicate IDs,
and negative prices are rejected immediately with meaningful messages.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from types import MappingProxyType
from typing import Any

from pricing_engine.condition_evaluator import validate_conditions
from pricing_engine.exceptions import ConfigValidationError, OrderValidationError
from pricing_engine.models import (
    CategoryTaxMapping,
    CouponRule,
    DiscountRule,
    DiscountTier,
    GlobalSettings,
    GstSlab,
    Order,
    PricingConfig,
)
from pricing_engine.utils import (
    MAX_MONETARY_AMOUNT,
    get_rounding_mode,
    get_timezone,
    parse_iso_date,
    parse_order_date,
    to_decimal,
)

SUPPORTED_SCHEMA_VERSIONS: frozenset[str] = frozenset({"1.0", "1.1"})
SUPPORTED_DISCOUNT_TYPES: frozenset[str] = frozenset(
    {
        "percentage",
        "fixed",
        "tier",
        "quantity",
        "group_registration",
        "early_registration",
        "student",
        "rural_education",
        "bulk_purchase",
        "seasonal",
        "special_campaign",
        "capped_percentage",
    }
)
SUPPORTED_CALCULATION_TYPES: frozenset[str] = frozenset({"percentage", "fixed", "tiered"})
SUPPORTED_COUPON_CALC_TYPES: frozenset[str] = frozenset({"percentage", "fixed"})
SUPPORTED_TAX_MODES: frozenset[str] = frozenset({"zero_rated", "exempt", "fixed_rate", "slab_based"})
SUPPORTED_STACKING_MODES: frozenset[str] = frozenset({"sequential"})
SUPPORTED_PRIORITY_ORDERS: frozenset[str] = frozenset({"asc", "desc"})

_ROOT_KEYS: frozenset[str] = frozenset(
    {
        "schema_version",
        "metadata",
        "global_settings",
        "discount_rules",
        "coupons",
        "gst_slabs",
        "category_tax_mappings",
    }
)
_GLOBAL_KEYS: frozenset[str] = frozenset(
    {
        "currency_code",
        "locale",
        "timezone",
        "decimal_places",
        "rounding_mode",
        "discount_stacking_mode",
        "allow_coupon_with_exclusive_discount",
        "gst_on_discounted_amount",
        "supplier_state",
        "priority_order",
    }
)
_DISCOUNT_KEYS: frozenset[str] = frozenset(
    {
        "rule_id",
        "name",
        "description",
        "discount_type",
        "calculation_type",
        "value",
        "priority",
        "active",
        "exclusive",
        "stackable",
        "exclusive_group",
        "min_order_amount",
        "min_quantity",
        "eligible_customer_types",
        "eligible_categories",
        "requires_rural_eligibility",
        "start_date",
        "expiry_date",
        "max_discount_amount",
        "conditions",
        "tiers",
    }
)
_COUPON_KEYS: frozenset[str] = frozenset(
    {
        "coupon_code",
        "description",
        "calculation_type",
        "value",
        "min_order_amount",
        "max_discount_amount",
        "start_date",
        "expiry_date",
        "active",
        "eligible_customer_types",
        "eligible_categories",
        "eligible_regions",
        "campaign_id",
        "requires_rural_eligibility",
        "stackable_with_discounts",
        "stackable_with_exclusive",
        "max_uses",
        "max_uses_per_user",
        "conditions",
    }
)
_SLAB_KEYS: frozenset[str] = frozenset(
    {
        "slab_id",
        "min_amount",
        "max_amount",
        "rate_percent",
        "description",
        "effective_from",
        "effective_until",
    }
)
_CAT_KEYS: frozenset[str] = frozenset(
    {
        "category",
        "tax_mode",
        "fixed_rate_percent",
        "description",
        "tax_classification",
        "effective_from",
        "effective_until",
        "exempt_reason",
    }
)


def _require_mapping(obj: object, context: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ConfigValidationError(f"{context} must be a JSON/YAML object.")
    return obj


def _require_keys(data: dict[str, Any], required: tuple[str, ...], context: str) -> None:
    missing = [key for key in required if key not in data]
    if missing:
        raise ConfigValidationError(
            f"Missing required field(s) in {context}: {', '.join(missing)}."
        )


def _reject_unknown_keys(data: dict[str, Any], allowed: frozenset[str], context: str) -> None:
    unknown = sorted(k for k in data if k not in allowed)
    if unknown:
        raise ConfigValidationError(
            f"Unknown field(s) in {context}: {', '.join(unknown)}."
        )


def _require_non_empty_str(value: object, field_name: str, exc_cls=ConfigValidationError) -> str:
    if not isinstance(value, str) or not value.strip():
        raise exc_cls(f"{field_name} must be a non-empty string.")
    return value.strip()


def _require_bool(value: object, field_name: str, exc_cls=ConfigValidationError) -> bool:
    if not isinstance(value, bool):
        raise exc_cls(f"{field_name} must be a boolean (true/false).")
    return value


def _parse_int(value: object, field_name: str, min_value: int | None = None, exc_cls=ConfigValidationError) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise exc_cls(f"{field_name} must be an integer.")
    if min_value is not None and value < min_value:
        raise exc_cls(f"{field_name} must be >= {min_value}, got {value}.")
    return value


def _parse_optional_int(value: object, field_name: str, min_value: int = 1) -> int | None:
    if value is None:
        return None
    return _parse_int(value, field_name, min_value=min_value)


def _parse_decimal_field(value: object, field_name: str, exc_cls=ConfigValidationError) -> Decimal:
    try:
        dec = to_decimal(value, field_name)
    except ValueError as exc:
        raise exc_cls(str(exc)) from exc
    if abs(dec) > MAX_MONETARY_AMOUNT:
        raise exc_cls(
            f"{field_name} ({dec}) exceeds maximum supported amount ({MAX_MONETARY_AMOUNT})."
        )
    return dec


def _parse_optional_decimal(value: object, field_name: str) -> Decimal | None:
    if value is None:
        return None
    dec = _parse_decimal_field(value, field_name)
    if dec < Decimal("0"):
        raise ConfigValidationError(f"{field_name} cannot be negative, got {dec}.")
    return dec


def _parse_optional_date(value: object, field_name: str):
    if value is None:
        return None
    try:
        return parse_iso_date(value, field_name)
    except ValueError as exc:
        raise ConfigValidationError(str(exc)) from exc


def _parse_string_tuple(value: object, field_name: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ConfigValidationError(f"{field_name} must be a list of strings.")
    normalized: list[str] = []
    for idx, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            raise ConfigValidationError(f"{field_name}[{idx}] must be a non-empty string.")
        normalized.append(item.strip().lower())
    return tuple(normalized)


def _validate_percentage(value: Decimal, field_name: str) -> None:
    if value < Decimal("0") or value > Decimal("100"):
        raise ConfigValidationError(
            f"{field_name} must be between 0 and 100 inclusive, got {value}."
        )


def _validate_tiers(raw_tiers: object, rule_id: str, ctx: str) -> tuple[DiscountTier, ...]:
    if raw_tiers is None:
        return ()
    if not isinstance(raw_tiers, list):
        raise ConfigValidationError(f"{ctx}.tiers must be a list.")
    tiers: list[DiscountTier] = []
    for t_idx, entry in enumerate(raw_tiers):
        t_ctx = f"{ctx}.tiers[{t_idx}]"
        data = _require_mapping(entry, t_ctx)
        _require_keys(data, ("min_quantity", "calculation_type", "value"), t_ctx)
        _reject_unknown_keys(
            data,
            frozenset(
                {"min_quantity", "max_quantity", "min_amount", "calculation_type", "value", "max_discount_amount"}
            ),
            t_ctx,
        )
        min_q = _parse_int(data["min_quantity"], f"{t_ctx}.min_quantity", min_value=1)
        max_q = _parse_optional_int(data.get("max_quantity"), f"{t_ctx}.max_quantity", min_value=1)
        if max_q is not None and max_q < min_q:
            raise ConfigValidationError(
                f"Rule '{rule_id}' {t_ctx}.max_quantity ({max_q}) cannot be less than min_quantity ({min_q})."
            )
        ctype = _require_non_empty_str(data["calculation_type"], f"{t_ctx}.calculation_type").lower()
        if ctype not in SUPPORTED_COUPON_CALC_TYPES:
            raise ConfigValidationError(
                f"Unsupported tier calculation_type '{ctype}' in rule '{rule_id}'."
            )
        val = _parse_decimal_field(data["value"], f"{t_ctx}.value")
        if val < Decimal("0"):
            raise ConfigValidationError(f"Rule '{rule_id}' {t_ctx}.value cannot be negative.")
        if ctype == "percentage":
            _validate_percentage(val, f"Rule '{rule_id}' {t_ctx}.value")
        tiers.append(
            DiscountTier(
                min_quantity=min_q,
                max_quantity=max_q,
                min_amount=_parse_optional_decimal(data.get("min_amount"), f"{t_ctx}.min_amount"),
                calculation_type=ctype,
                value=val,
                max_discount_amount=_parse_optional_decimal(
                    data.get("max_discount_amount"), f"{t_ctx}.max_discount_amount"
                ),
            )
        )
    return tuple(sorted(tiers, key=lambda t: t.min_quantity))


def validate_global_settings(raw: object) -> GlobalSettings:
    """Validate and construct ``GlobalSettings``."""
    data = _require_mapping(raw, "global_settings")
    _require_keys(
        data,
        (
            "currency_code",
            "locale",
            "timezone",
            "decimal_places",
            "rounding_mode",
            "discount_stacking_mode",
            "allow_coupon_with_exclusive_discount",
            "gst_on_discounted_amount",
        ),
        "global_settings",
    )
    _reject_unknown_keys(data, _GLOBAL_KEYS, "global_settings")

    currency_code = _require_non_empty_str(data["currency_code"], "global_settings.currency_code")
    locale = _require_non_empty_str(data["locale"], "global_settings.locale")
    tz_name = _require_non_empty_str(data["timezone"], "global_settings.timezone")
    get_timezone(tz_name)

    decimal_places = _parse_int(data["decimal_places"], "global_settings.decimal_places", min_value=0)
    if decimal_places > 4:
        raise ConfigValidationError("global_settings.decimal_places must be between 0 and 4.")

    rounding_mode = _require_non_empty_str(data["rounding_mode"], "global_settings.rounding_mode")
    get_rounding_mode(rounding_mode)

    stacking_mode = _require_non_empty_str(
        data["discount_stacking_mode"], "global_settings.discount_stacking_mode"
    ).lower()
    if stacking_mode not in SUPPORTED_STACKING_MODES:
        supported = ", ".join(sorted(SUPPORTED_STACKING_MODES))
        raise ConfigValidationError(
            f"Unsupported discount_stacking_mode '{stacking_mode}'. Supported: {supported}."
        )

    priority_order = str(data.get("priority_order", "asc")).strip().lower()
    if priority_order not in SUPPORTED_PRIORITY_ORDERS:
        raise ConfigValidationError(
            f"Unsupported priority_order '{priority_order}'. Supported: asc, desc."
        )

    supplier_state_raw = data.get("supplier_state")
    supplier_state = None
    if supplier_state_raw is not None:
        supplier_state = _require_non_empty_str(
            supplier_state_raw, "global_settings.supplier_state"
        ).upper()

    return GlobalSettings(
        currency_code=currency_code.upper(),
        locale=locale,
        timezone=tz_name,
        decimal_places=decimal_places,
        rounding_mode=rounding_mode,
        discount_stacking_mode=stacking_mode,
        allow_coupon_with_exclusive_discount=_require_bool(
            data["allow_coupon_with_exclusive_discount"],
            "global_settings.allow_coupon_with_exclusive_discount",
        ),
        gst_on_discounted_amount=_require_bool(
            data["gst_on_discounted_amount"],
            "global_settings.gst_on_discounted_amount",
        ),
        supplier_state=supplier_state,
        priority_order=priority_order,
    )


def validate_discount_rules(
    raw: object, *, priority_order: str = "asc"
) -> tuple[DiscountRule, ...]:
    """Validate discount rules and reject duplicate IDs or invalid parameters."""
    if not isinstance(raw, list):
        raise ConfigValidationError("discount_rules must be a JSON/YAML list.")

    seen_ids: set[str] = set()
    rules: list[DiscountRule] = []

    for index, entry in enumerate(raw):
        ctx = f"discount_rules[{index}]"
        data = _require_mapping(entry, ctx)
        _require_keys(
            data,
            (
                "rule_id",
                "name",
                "discount_type",
                "calculation_type",
                "value",
                "priority",
                "active",
                "exclusive",
                "min_order_amount",
                "min_quantity",
                "eligible_customer_types",
                "eligible_categories",
                "requires_rural_eligibility",
                "start_date",
                "expiry_date",
            ),
            ctx,
        )
        _reject_unknown_keys(data, _DISCOUNT_KEYS, ctx)

        rule_id = _require_non_empty_str(data["rule_id"], f"{ctx}.rule_id").upper()
        if rule_id in seen_ids:
            raise ConfigValidationError(f"Duplicate discount rule_id detected: '{rule_id}'.")
        seen_ids.add(rule_id)

        name = _require_non_empty_str(data["name"], f"{ctx}.name")
        discount_type = _require_non_empty_str(data["discount_type"], f"{ctx}.discount_type").lower()
        if discount_type not in SUPPORTED_DISCOUNT_TYPES:
            supported = ", ".join(sorted(SUPPORTED_DISCOUNT_TYPES))
            raise ConfigValidationError(
                f"Unsupported discount_type '{discount_type}' in rule '{rule_id}'. "
                f"Supported types: {supported}."
            )

        calc_type = _require_non_empty_str(
            data["calculation_type"], f"{ctx}.calculation_type"
        ).lower()
        if calc_type not in SUPPORTED_CALCULATION_TYPES:
            supported = ", ".join(sorted(SUPPORTED_CALCULATION_TYPES))
            raise ConfigValidationError(
                f"Unsupported calculation_type '{calc_type}' in rule '{rule_id}'. "
                f"Supported types: {supported}."
            )

        value = _parse_decimal_field(data["value"], f"{ctx}.value")
        if value < Decimal("0"):
            raise ConfigValidationError(f"Rule '{rule_id}' value cannot be negative, got {value}.")
        if calc_type == "percentage":
            _validate_percentage(value, f"Rule '{rule_id}' percentage value")

        min_order = _parse_decimal_field(data["min_order_amount"], f"{ctx}.min_order_amount")
        if min_order < Decimal("0"):
            raise ConfigValidationError(
                f"Rule '{rule_id}' min_order_amount cannot be negative, got {min_order}."
            )

        start_date = _parse_optional_date(data["start_date"], f"{ctx}.start_date")
        expiry_date = _parse_optional_date(data["expiry_date"], f"{ctx}.expiry_date")
        if start_date and expiry_date and start_date > expiry_date:
            raise ConfigValidationError(
                f"Rule '{rule_id}' start_date ({start_date}) cannot be after expiry_date ({expiry_date})."
            )

        tiers = _validate_tiers(data.get("tiers"), rule_id, ctx)
        if calc_type == "tiered" and not tiers:
            raise ConfigValidationError(
                f"Rule '{rule_id}' uses calculation_type 'tiered' and requires at least one tier."
            )

        conditions = validate_conditions(data.get("conditions"), f"{ctx}.conditions")
        frozen_conditions = MappingProxyType(dict(conditions)) if conditions is not None else None

        exclusive_flag = _require_bool(data["exclusive"], f"{ctx}.exclusive")
        stackable_flag = (
            _require_bool(data["stackable"], f"{ctx}.stackable")
            if "stackable" in data
            else not exclusive_flag
        )
        egroup_raw = data.get("exclusive_group")
        exclusive_group = (
            _require_non_empty_str(egroup_raw, f"{ctx}.exclusive_group").lower()
            if egroup_raw is not None
            else None
        )

        rules.append(
            DiscountRule(
                rule_id=rule_id,
                name=name,
                discount_type=discount_type,
                calculation_type=calc_type,
                value=value,
                priority=_parse_int(data["priority"], f"{ctx}.priority"),
                active=_require_bool(data["active"], f"{ctx}.active"),
                exclusive=exclusive_flag,
                min_order_amount=min_order,
                min_quantity=_parse_int(data["min_quantity"], f"{ctx}.min_quantity", min_value=1),
                eligible_customer_types=_parse_string_tuple(
                    data["eligible_customer_types"], f"{ctx}.eligible_customer_types"
                ),
                eligible_categories=_parse_string_tuple(
                    data["eligible_categories"], f"{ctx}.eligible_categories"
                ),
                requires_rural_eligibility=_require_bool(
                    data["requires_rural_eligibility"], f"{ctx}.requires_rural_eligibility"
                ),
                start_date=start_date,
                expiry_date=expiry_date,
                max_discount_amount=_parse_optional_decimal(
                    data.get("max_discount_amount"), f"{ctx}.max_discount_amount"
                ),
                stackable=stackable_flag,
                exclusive_group=exclusive_group,
                conditions=frozen_conditions,
                tiers=tiers,
                description=str(data.get("description", "")).strip(),
            )
        )

    # Pre-sort deterministically once at load/validation time.
    if priority_order == "desc":
        rules.sort(key=lambda r: (-r.priority, r.rule_id))
    else:
        rules.sort(key=lambda r: (r.priority, r.rule_id))
    return tuple(rules)


def validate_coupons(raw: object) -> dict[str, CouponRule]:
    """Validate coupon definitions and reject duplicates or invalid fields."""
    if not isinstance(raw, list):
        raise ConfigValidationError("coupons must be a JSON/YAML list.")

    coupons: dict[str, CouponRule] = {}

    for index, entry in enumerate(raw):
        ctx = f"coupons[{index}]"
        data = _require_mapping(entry, ctx)
        _require_keys(
            data,
            (
                "coupon_code",
                "description",
                "calculation_type",
                "value",
                "min_order_amount",
                "max_discount_amount",
                "start_date",
                "expiry_date",
                "active",
                "eligible_customer_types",
                "eligible_categories",
                "requires_rural_eligibility",
                "stackable_with_discounts",
            ),
            ctx,
        )
        _reject_unknown_keys(data, _COUPON_KEYS, ctx)

        code = _require_non_empty_str(data["coupon_code"], f"{ctx}.coupon_code").upper()
        if code in coupons:
            raise ConfigValidationError(f"Duplicate coupon_code detected: '{code}'.")

        calc_type = _require_non_empty_str(
            data["calculation_type"], f"{ctx}.calculation_type"
        ).lower()
        if calc_type not in SUPPORTED_COUPON_CALC_TYPES:
            supported = ", ".join(sorted(SUPPORTED_COUPON_CALC_TYPES))
            raise ConfigValidationError(
                f"Unsupported coupon calculation_type '{calc_type}' in coupon '{code}'. "
                f"Supported types: {supported}."
            )

        value = _parse_decimal_field(data["value"], f"{ctx}.value")
        if value < Decimal("0"):
            raise ConfigValidationError(f"Coupon '{code}' value cannot be negative, got {value}.")
        if calc_type == "percentage":
            _validate_percentage(value, f"Coupon '{code}' percentage value")

        min_order = _parse_decimal_field(data["min_order_amount"], f"{ctx}.min_order_amount")
        if min_order < Decimal("0"):
            raise ConfigValidationError(
                f"Coupon '{code}' min_order_amount cannot be negative, got {min_order}."
            )

        start_date = _parse_optional_date(data["start_date"], f"{ctx}.start_date")
        expiry_date = _parse_optional_date(data["expiry_date"], f"{ctx}.expiry_date")
        if start_date and expiry_date and start_date > expiry_date:
            raise ConfigValidationError(
                f"Coupon '{code}' start_date ({start_date}) cannot be after expiry_date ({expiry_date})."
            )

        stackable_with_exclusive = data.get("stackable_with_exclusive")
        if stackable_with_exclusive is not None:
            stackable_with_exclusive = _require_bool(
                stackable_with_exclusive, f"{ctx}.stackable_with_exclusive"
            )

        eligible_regions = (
            _parse_string_tuple(data["eligible_regions"], f"{ctx}.eligible_regions")
            if "eligible_regions" in data
            else ()
        )
        campaign_raw = data.get("campaign_id")
        campaign_id = (
            _require_non_empty_str(campaign_raw, f"{ctx}.campaign_id").lower()
            if campaign_raw is not None
            else None
        )
        conditions = validate_conditions(data.get("conditions"), f"{ctx}.conditions")
        frozen_conditions = MappingProxyType(dict(conditions)) if conditions is not None else None

        coupons[code] = CouponRule(
            coupon_code=code,
            description=_require_non_empty_str(data["description"], f"{ctx}.description"),
            calculation_type=calc_type,
            value=value,
            min_order_amount=min_order,
            max_discount_amount=_parse_optional_decimal(
                data["max_discount_amount"], f"{ctx}.max_discount_amount"
            ),
            start_date=start_date,
            expiry_date=expiry_date,
            active=_require_bool(data["active"], f"{ctx}.active"),
            eligible_customer_types=_parse_string_tuple(
                data["eligible_customer_types"], f"{ctx}.eligible_customer_types"
            ),
            eligible_categories=_parse_string_tuple(
                data["eligible_categories"], f"{ctx}.eligible_categories"
            ),
            requires_rural_eligibility=_require_bool(
                data["requires_rural_eligibility"], f"{ctx}.requires_rural_eligibility"
            ),
            stackable_with_discounts=_require_bool(
                data["stackable_with_discounts"], f"{ctx}.stackable_with_discounts"
            ),
            stackable_with_exclusive=stackable_with_exclusive,
            eligible_regions=eligible_regions,
            campaign_id=campaign_id,
            max_uses=_parse_optional_int(data.get("max_uses"), f"{ctx}.max_uses", min_value=1),
            max_uses_per_user=_parse_optional_int(
                data.get("max_uses_per_user"), f"{ctx}.max_uses_per_user", min_value=1
            ),
            conditions=frozen_conditions,
        )

    return coupons


def validate_gst_slabs(raw: object) -> tuple[GstSlab, ...]:
    """Validate GST slab bounds, rates, uniqueness, and non-overlapping ranges."""
    if not isinstance(raw, list):
        raise ConfigValidationError("gst_slabs must be a JSON/YAML list.")

    seen_ids: set[str] = set()
    slabs: list[GstSlab] = []

    for index, entry in enumerate(raw):
        ctx = f"gst_slabs[{index}]"
        data = _require_mapping(entry, ctx)
        _require_keys(
            data,
            ("slab_id", "min_amount", "max_amount", "rate_percent", "description"),
            ctx,
        )
        _reject_unknown_keys(data, _SLAB_KEYS, ctx)

        slab_id = _require_non_empty_str(data["slab_id"], f"{ctx}.slab_id").upper()
        if slab_id in seen_ids:
            raise ConfigValidationError(f"Duplicate GST slab_id detected: '{slab_id}'.")
        seen_ids.add(slab_id)

        min_amount = _parse_decimal_field(data["min_amount"], f"{ctx}.min_amount")
        if min_amount < Decimal("0"):
            raise ConfigValidationError(
                f"GST slab '{slab_id}' min_amount cannot be negative, got {min_amount}."
            )

        max_amount: Decimal | None = None
        if data["max_amount"] is not None:
            max_amount = _parse_decimal_field(data["max_amount"], f"{ctx}.max_amount")
            if max_amount <= min_amount:
                raise ConfigValidationError(
                    f"GST slab '{slab_id}' max_amount ({max_amount}) must be greater "
                    f"than min_amount ({min_amount})."
                )

        rate_percent = _parse_decimal_field(data["rate_percent"], f"{ctx}.rate_percent")
        _validate_percentage(rate_percent, f"GST slab '{slab_id}' rate_percent")

        eff_from = _parse_optional_date(data.get("effective_from"), f"{ctx}.effective_from")
        eff_until = _parse_optional_date(data.get("effective_until"), f"{ctx}.effective_until")
        if eff_from and eff_until and eff_from > eff_until:
            raise ConfigValidationError(
                f"GST slab '{slab_id}' effective_from ({eff_from}) cannot be after effective_until ({eff_until})."
            )

        slabs.append(
            GstSlab(
                slab_id=slab_id,
                min_amount=min_amount,
                max_amount=max_amount,
                rate_percent=rate_percent,
                description=_require_non_empty_str(data["description"], f"{ctx}.description"),
                effective_from=eff_from,
                effective_until=eff_until,
            )
        )

    sorted_slabs = sorted(slabs, key=lambda slab: (slab.min_amount, slab.effective_from or parse_iso_date("1900-01-01")))
    for idx in range(len(sorted_slabs) - 1):
        current = sorted_slabs[idx]
        nxt = sorted_slabs[idx + 1]
        # Allow non-overlapping effective date windows on same slab range.
        if (
            current.effective_until
            and nxt.effective_from
            and current.effective_until < nxt.effective_from
        ):
            continue
        if (
            nxt.effective_until
            and current.effective_from
            and nxt.effective_until < current.effective_from
        ):
            continue
        if current.max_amount is None:
            raise ConfigValidationError(
                f"Open-ended GST slab '{current.slab_id}' (max_amount=null) overlaps with "
                f"'{nxt.slab_id}'. Only the highest slab may have max_amount=null."
            )
        if nxt.min_amount < current.max_amount:
            raise ConfigValidationError(
                f"Overlapping GST slabs detected: '{current.slab_id}' "
                f"[{current.min_amount}, {current.max_amount}) overlaps with "
                f"'{nxt.slab_id}' starting at {nxt.min_amount}."
            )
        if nxt.min_amount > current.max_amount:
            raise ConfigValidationError(
                f"Gap detected between GST slabs '{current.slab_id}' "
                f"(ends at {current.max_amount}) and '{nxt.slab_id}' "
                f"(starts at {nxt.min_amount})."
            )

    return tuple(sorted_slabs)


def validate_category_tax_mappings(
    raw: object,
    gst_slabs: tuple[GstSlab, ...],
) -> dict[str, CategoryTaxMapping]:
    """Validate category tax mappings and ensure slab coverage when required."""
    if not isinstance(raw, list) or not raw:
        raise ConfigValidationError("category_tax_mappings must be a non-empty JSON/YAML list.")

    mappings: dict[str, CategoryTaxMapping] = {}
    uses_slabs = False

    for index, entry in enumerate(raw):
        ctx = f"category_tax_mappings[{index}]"
        data = _require_mapping(entry, ctx)
        _require_keys(data, ("category", "tax_mode", "fixed_rate_percent", "description"), ctx)
        _reject_unknown_keys(data, _CAT_KEYS, ctx)

        category = _require_non_empty_str(data["category"], f"{ctx}.category").lower()
        if category in mappings:
            raise ConfigValidationError(
                f"Duplicate category tax mapping detected for '{category}'."
            )

        tax_mode = _require_non_empty_str(data["tax_mode"], f"{ctx}.tax_mode").lower()
        if tax_mode not in SUPPORTED_TAX_MODES:
            supported = ", ".join(sorted(SUPPORTED_TAX_MODES))
            raise ConfigValidationError(
                f"Unsupported tax_mode '{tax_mode}' for category '{category}'. "
                f"Supported modes: {supported}."
            )

        fixed_rate: Decimal | None = None
        if tax_mode == "fixed_rate":
            if data["fixed_rate_percent"] is None:
                raise ConfigValidationError(
                    f"Category '{category}' uses tax_mode 'fixed_rate' and requires fixed_rate_percent."
                )
            fixed_rate = _parse_decimal_field(
                data["fixed_rate_percent"], f"{ctx}.fixed_rate_percent"
            )
            _validate_percentage(fixed_rate, f"Category '{category}' fixed_rate_percent")
        elif tax_mode in {"zero_rated", "exempt"} and data["fixed_rate_percent"] is not None:
            fixed_rate = _parse_decimal_field(
                data["fixed_rate_percent"], f"{ctx}.fixed_rate_percent"
            )
            if fixed_rate != Decimal("0"):
                raise ConfigValidationError(
                    f"{tax_mode} category '{category}' cannot specify a non-zero fixed_rate_percent."
                )
        elif tax_mode == "slab_based":
            uses_slabs = True

        eff_from = _parse_optional_date(data.get("effective_from"), f"{ctx}.effective_from")
        eff_until = _parse_optional_date(data.get("effective_until"), f"{ctx}.effective_until")
        if eff_from and eff_until and eff_from > eff_until:
            raise ConfigValidationError(
                f"Category '{category}' effective_from ({eff_from}) cannot be after effective_until ({eff_until})."
            )

        mappings[category] = CategoryTaxMapping(
            category=category,
            tax_mode=tax_mode,
            fixed_rate_percent=fixed_rate,
            description=_require_non_empty_str(data["description"], f"{ctx}.description"),
            tax_classification=(
                str(data["tax_classification"]).strip() if data.get("tax_classification") else None
            ),
            effective_from=eff_from,
            effective_until=eff_until,
            exempt_reason=(str(data["exempt_reason"]).strip() if data.get("exempt_reason") else None),
        )

    if uses_slabs:
        if not gst_slabs:
            raise ConfigValidationError(
                "At least one GST slab is required when any category uses tax_mode 'slab_based'."
            )
        if gst_slabs[0].min_amount > Decimal("0"):
            raise ConfigValidationError(
                f"GST slabs must start at 0.00 to cover zero/low taxable amounts; "
                f"lowest slab '{gst_slabs[0].slab_id}' starts at {gst_slabs[0].min_amount}."
            )

    return mappings


def validate_config_dict(raw: object) -> PricingConfig:
    """Validate an entire parsed configuration JSON/YAML dictionary."""
    data = _require_mapping(raw, "root configuration")
    _require_keys(
        data,
        (
            "metadata",
            "global_settings",
            "discount_rules",
            "coupons",
            "gst_slabs",
            "category_tax_mappings",
        ),
        "root configuration",
    )
    _reject_unknown_keys(data, _ROOT_KEYS, "root configuration")

    schema_version = str(data.get("schema_version", "1.0")).strip()
    if schema_version not in SUPPORTED_SCHEMA_VERSIONS:
        supported = ", ".join(sorted(SUPPORTED_SCHEMA_VERSIONS))
        raise ConfigValidationError(
            f"Unsupported schema_version '{schema_version}'. Supported: {supported}."
        )

    metadata_raw = _require_mapping(data["metadata"], "metadata")
    metadata = MappingProxyType({str(k): str(v) for k, v in metadata_raw.items()})

    global_settings = validate_global_settings(data["global_settings"])
    discount_rules = validate_discount_rules(
        data["discount_rules"], priority_order=global_settings.priority_order
    )
    coupons = MappingProxyType(validate_coupons(data["coupons"]))
    gst_slabs = validate_gst_slabs(data["gst_slabs"])
    category_tax_mappings = MappingProxyType(
        validate_category_tax_mappings(data["category_tax_mappings"], gst_slabs)
    )

    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    checksum = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    return PricingConfig(
        metadata=metadata,
        global_settings=global_settings,
        discount_rules=discount_rules,
        coupons=coupons,
        gst_slabs=gst_slabs,
        category_tax_mappings=category_tax_mappings,
        schema_version=schema_version,
        checksum=checksum,
    )


def validate_order(order: Order, config: PricingConfig) -> Order:
    """Validate an ``Order`` instance against business invariants and config."""
    product_id = _require_non_empty_str(order.product_id, "product_id", OrderValidationError)
    product_name = _require_non_empty_str(order.product_name, "product_name", OrderValidationError)
    category = _require_non_empty_str(
        order.product_category, "product_category", OrderValidationError
    ).lower()
    if category not in config.category_tax_mappings:
        known = ", ".join(sorted(config.category_tax_mappings))
        raise OrderValidationError(
            f"Unknown product category '{order.product_category}'. "
            f"Configured categories: {known}."
        )

    unit_price = _parse_decimal_field(order.unit_price, "unit_price", OrderValidationError)
    if unit_price < Decimal("0"):
        raise OrderValidationError(f"unit_price cannot be negative, got {unit_price}.")

    quantity = _parse_int(order.quantity, "quantity", min_value=1, exc_cls=OrderValidationError)
    if unit_price * Decimal(quantity) > MAX_MONETARY_AMOUNT:
        raise OrderValidationError(
            f"Order subtotal exceeds maximum supported amount ({MAX_MONETARY_AMOUNT})."
        )

    customer_type = _require_non_empty_str(
        order.customer_type, "customer_type", OrderValidationError
    ).lower()
    rural_eligible = _require_bool(
        order.rural_education_eligible, "rural_education_eligible", OrderValidationError
    )

    try:
        order_date = parse_order_date(order.order_date, "order_date")
    except ValueError as exc:
        raise OrderValidationError(str(exc)) from exc

    coupon_code: str | None = None
    if order.coupon_code is not None:
        if not isinstance(order.coupon_code, str):
            raise OrderValidationError("coupon_code must be a string or null.")
        stripped = order.coupon_code.strip()
        coupon_code = stripped.upper() if stripped else None

    region = order.region.strip().lower() if isinstance(order.region, str) and order.region.strip() else None
    place_of_supply = (
        order.place_of_supply.strip().upper()
        if isinstance(order.place_of_supply, str) and order.place_of_supply.strip()
        else None
    )
    campaign_id = (
        order.campaign_id.strip().lower()
        if isinstance(order.campaign_id, str) and order.campaign_id.strip()
        else None
    )
    user_id = (
        order.user_id.strip() if isinstance(order.user_id, str) and order.user_id.strip() else None
    )
    tax_exempt = _require_bool(order.tax_exempt, "tax_exempt", OrderValidationError)

    return Order(
        product_id=product_id,
        product_name=product_name,
        product_category=category,
        unit_price=unit_price,
        quantity=quantity,
        customer_type=customer_type,
        rural_education_eligible=rural_eligible,
        order_date=order_date,
        coupon_code=coupon_code,
        region=region,
        place_of_supply=place_of_supply,
        campaign_id=campaign_id,
        user_id=user_id,
        tax_exempt=tax_exempt,
        coupon_usage_count=order.coupon_usage_count,
        user_coupon_usage_count=order.user_coupon_usage_count,
    )


def build_order_from_dict(data: object, config: PricingConfig) -> Order:
    """Construct and validate an ``Order`` from a raw dictionary (e.g., JSON file)."""
    if not isinstance(data, dict):
        raise OrderValidationError("Order input must be a JSON object.")

    required = (
        "product_id",
        "product_name",
        "product_category",
        "unit_price",
        "quantity",
        "customer_type",
        "rural_education_eligible",
        "order_date",
    )
    missing = [key for key in required if key not in data]
    if missing:
        raise OrderValidationError(f"Missing required order field(s): {', '.join(missing)}.")

    order = Order(
        product_id=data["product_id"],
        product_name=data["product_name"],
        product_category=data["product_category"],
        unit_price=data["unit_price"],
        quantity=data["quantity"],
        customer_type=data["customer_type"],
        rural_education_eligible=data["rural_education_eligible"],
        order_date=data["order_date"],
        coupon_code=data.get("coupon_code"),
        region=data.get("region"),
        place_of_supply=data.get("place_of_supply"),
        campaign_id=data.get("campaign_id"),
        user_id=data.get("user_id"),
        tax_exempt=bool(data.get("tax_exempt", False)),
        coupon_usage_count=data.get("coupon_usage_count"),
        user_coupon_usage_count=data.get("user_coupon_usage_count"),
    )
    return validate_order(order, config)
