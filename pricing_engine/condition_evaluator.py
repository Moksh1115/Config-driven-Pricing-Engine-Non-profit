"""Safe declarative condition evaluator for pricing rules and coupons.

Security guarantee:
- NEVER uses ``eval()``, ``exec()``, dynamic imports, or arbitrary Python code.
- Only explicitly allow-listed keys and logical combinators (``all``, ``any``,
  ``not``) are accepted.
- Conditions are validated at configuration load time and compiled into lightweight
  predicate callables for fast runtime evaluation.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Callable

from pricing_engine.exceptions import ConfigValidationError
from pricing_engine.models import Order
from pricing_engine.utils import parse_iso_date, to_decimal

SUPPORTED_CONDITION_KEYS: frozenset[str] = frozenset(
    {
        "all",
        "any",
        "not",
        "student_category",
        "customer_type",
        "customer_types",
        "course_category",
        "product_category",
        "product_categories",
        "region",
        "regions",
        "campaign_id",
        "campaign_ids",
        "requires_rural_eligibility",
        "rural_education_eligible",
        "minimum_quantity",
        "maximum_quantity",
        "minimum_order_amount",
        "maximum_order_amount",
        "registration_date_from",
        "registration_date_until",
        "has_coupon",
        "coupon_code",
    }
)

PredicateFn = Callable[[Order, Decimal], tuple[bool, str]]


def _normalize_str_set(value: object, field_name: str) -> frozenset[str]:
    if isinstance(value, str) and value.strip():
        return frozenset({value.strip().lower()})
    if isinstance(value, list) and value:
        items: set[str] = set()
        for idx, item in enumerate(value):
            if not isinstance(item, str) or not item.strip():
                raise ConfigValidationError(f"{field_name}[{idx}] must be a non-empty string.")
            items.add(item.strip().lower())
        return frozenset(items)
    raise ConfigValidationError(
        f"Condition '{field_name}' must be a non-empty string or non-empty list of strings."
    )


def validate_conditions(raw: object, context: str = "conditions") -> dict[str, Any] | None:
    """Validate a declarative condition dictionary recursively."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ConfigValidationError(f"{context} must be an object/mapping.")

    for key, value in raw.items():
        if key not in SUPPORTED_CONDITION_KEYS:
            supported = ", ".join(sorted(SUPPORTED_CONDITION_KEYS))
            raise ConfigValidationError(
                f"Unsupported condition key '{key}' in {context}. Supported: {supported}."
            )

        if key in {"all", "any"}:
            if not isinstance(value, list) or not value:
                raise ConfigValidationError(f"{context}.{key} must be a non-empty list of conditions.")
            for idx, sub in enumerate(value):
                validate_conditions(sub, f"{context}.{key}[{idx}]")
        elif key == "not":
            if not isinstance(value, dict) or not value:
                raise ConfigValidationError(f"{context}.not must be a non-empty condition object.")
            validate_conditions(value, f"{context}.not")
        elif key in {
            "student_category",
            "customer_type",
            "customer_types",
            "course_category",
            "product_category",
            "product_categories",
            "region",
            "regions",
            "campaign_id",
            "campaign_ids",
            "coupon_code",
        }:
            _normalize_str_set(value, f"{context}.{key}")
        elif key in {"requires_rural_eligibility", "rural_education_eligible", "has_coupon"}:
            if not isinstance(value, bool):
                raise ConfigValidationError(f"{context}.{key} must be a boolean.")
        elif key in {"minimum_quantity", "maximum_quantity"}:
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ConfigValidationError(f"{context}.{key} must be an integer >= 1.")
        elif key in {"minimum_order_amount", "maximum_order_amount"}:
            try:
                dec = to_decimal(value, f"{context}.{key}")
            except ValueError as exc:
                raise ConfigValidationError(str(exc)) from exc
            if dec < Decimal("0"):
                raise ConfigValidationError(f"{context}.{key} cannot be negative.")
        elif key in {"registration_date_from", "registration_date_until"}:
            try:
                parse_iso_date(value, f"{context}.{key}")
            except ValueError as exc:
                raise ConfigValidationError(str(exc)) from exc

    return raw


def _compile_leaf(key: str, value: Any) -> PredicateFn:
    if key in {"customer_type", "customer_types"}:
        allowed = _normalize_str_set(value, key)
        allowed_txt = ", ".join(sorted(allowed))

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.customer_type.lower() in allowed
            return ok, "" if ok else f"Condition failed: customer_type '{order.customer_type}' not in ({allowed_txt})."

        return _pred

    if key == "student_category":
        allowed = _normalize_str_set(value, key)
        allowed_txt = ", ".join(sorted(allowed))

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            is_rural = "rural" in allowed and order.rural_education_eligible
            ok = is_rural or (order.customer_type.lower() in allowed)
            return ok, "" if ok else f"Condition failed: student_category not in ({allowed_txt})."

        return _pred

    if key in {"course_category", "product_category", "product_categories"}:
        allowed = _normalize_str_set(value, key)
        allowed_txt = ", ".join(sorted(allowed))

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.product_category.lower() in allowed
            return ok, "" if ok else f"Condition failed: category '{order.product_category}' not in ({allowed_txt})."

        return _pred

    if key in {"region", "regions"}:
        allowed = _normalize_str_set(value, key)
        allowed_txt = ", ".join(sorted(allowed))

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            reg = (order.region or "").strip().lower()
            ok = bool(reg) and reg in allowed
            return ok, "" if ok else f"Condition failed: region '{order.region or 'unspecified'}' not in ({allowed_txt})."

        return _pred

    if key in {"campaign_id", "campaign_ids"}:
        allowed = _normalize_str_set(value, key)
        allowed_txt = ", ".join(sorted(allowed))

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            camp = (order.campaign_id or "").strip().lower()
            ok = bool(camp) and camp in allowed
            return ok, "" if ok else f"Condition failed: campaign_id '{order.campaign_id or 'unspecified'}' not in ({allowed_txt})."

        return _pred

    if key in {"requires_rural_eligibility", "rural_education_eligible"}:
        expected = bool(value)

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.rural_education_eligible is expected
            return ok, "" if ok else f"Condition failed: rural_education_eligible must be {expected}."

        return _pred

    if key == "minimum_quantity":
        min_qty = int(value)

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.quantity >= min_qty
            return ok, "" if ok else f"Condition failed: quantity {order.quantity} < minimum {min_qty}."

        return _pred

    if key == "maximum_quantity":
        max_qty = int(value)

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.quantity <= max_qty
            return ok, "" if ok else f"Condition failed: quantity {order.quantity} > maximum {max_qty}."

        return _pred

    if key == "minimum_order_amount":
        min_amt = to_decimal(value, key)

        def _pred_min_amt(order: Order, subtotal: Decimal) -> tuple[bool, str]:
            ok = subtotal >= min_amt
            return ok, "" if ok else f"Condition failed: subtotal {subtotal} < minimum {min_amt}."

        return _pred_min_amt

    if key == "maximum_order_amount":
        max_amt = to_decimal(value, key)

        def _pred_max_amt(order: Order, subtotal: Decimal) -> tuple[bool, str]:
            ok = subtotal <= max_amt
            return ok, "" if ok else f"Condition failed: subtotal {subtotal} > maximum {max_amt}."

        return _pred_max_amt

    if key == "registration_date_from":
        start_d: date = parse_iso_date(value, key)

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.order_date >= start_d
            return ok, "" if ok else f"Condition failed: order_date before {start_d.isoformat()}."

        return _pred

    if key == "registration_date_until":
        end_d: date = parse_iso_date(value, key)

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            ok = order.order_date <= end_d
            return ok, "" if ok else f"Condition failed: order_date after {end_d.isoformat()}."

        return _pred

    if key == "has_coupon":
        expected = bool(value)

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            present = bool(order.coupon_code and order.coupon_code.strip())
            ok = present is expected
            return ok, "" if ok else f"Condition failed: has_coupon must be {expected}."

        return _pred

    if key == "coupon_code":
        allowed = _normalize_str_set(value, key)
        allowed_txt = ", ".join(sorted(allowed))

        def _pred(order: Order, _subtotal: Decimal) -> tuple[bool, str]:
            code = (order.coupon_code or "").strip().lower()
            ok = bool(code) and code in allowed
            return ok, "" if ok else f"Condition failed: coupon_code '{order.coupon_code or ''}' not in ({allowed_txt})."

        return _pred

    raise ConfigValidationError(f"Unsupported condition key '{key}'.")


def compile_conditions(conditions: dict[str, Any] | None) -> PredicateFn | None:
    """Compile a validated condition dictionary into a reusable predicate."""
    if not conditions:
        return None
    validate_conditions(conditions)

    predicates: list[PredicateFn] = []
    for key, value in conditions.items():
        if key == "all":
            sub_preds = [p for sub in value if (p := compile_conditions(sub)) is not None]

            def _all_pred(order: Order, subtotal: Decimal, _subs=sub_preds) -> tuple[bool, str]:
                for sp in _subs:
                    ok, reason = sp(order, subtotal)
                    if not ok:
                        return False, reason
                return True, ""

            predicates.append(_all_pred)
        elif key == "any":
            sub_preds = [p for sub in value if (p := compile_conditions(sub)) is not None]

            def _any_pred(order: Order, subtotal: Decimal, _subs=sub_preds) -> tuple[bool, str]:
                reasons: list[str] = []
                for sp in _subs:
                    ok, reason = sp(order, subtotal)
                    if ok:
                        return True, ""
                    reasons.append(reason)
                return False, f"None of 'any' conditions matched ({'; '.join(reasons[:2])})."

            predicates.append(_any_pred)
        elif key == "not":
            inner = compile_conditions(value)
            if inner is not None:

                def _not_pred(order: Order, subtotal: Decimal, _inner=inner) -> tuple[bool, str]:
                    ok, _ = _inner(order, subtotal)
                    if ok:
                        return False, "Condition failed: negated 'not' condition matched."
                    return True, ""

                predicates.append(_not_pred)
        else:
            predicates.append(_compile_leaf(key, value))

    if len(predicates) == 1:
        return predicates[0]

    def _combined(order: Order, subtotal: Decimal, _preds=tuple(predicates)) -> tuple[bool, str]:
        for pred in _preds:
            ok, reason = pred(order, subtotal)
            if not ok:
                return False, reason
        return True, ""

    return _combined


def evaluate_conditions(
    conditions: dict[str, Any] | None,
    order: Order,
    subtotal: Decimal,
) -> tuple[bool, str]:
    """Evaluate a condition dict directly against an order and subtotal."""
    pred = compile_conditions(conditions)
    if pred is None:
        return True, "No extra conditions."
    return pred(order, subtotal)
