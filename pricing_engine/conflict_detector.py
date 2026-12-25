"""Rule, coupon, and GST conflict detection engine.

Returns structured ``ConflictReport`` findings classified into:
- ``ERROR``: Configuration cannot be safely activated.
- ``WARNING``: Configuration requires human review before activation.
- ``INFO``: Configuration is valid but exhibits noteworthy behaviour.

Detection limitations:
- Condition contradiction analysis handles common structural contradictions
  (e.g., ``min > max`` order amount/quantity, disjoint date windows, direct
  ``rural_education_eligible: true`` vs ``false``, and ``not`` mirroring a
  positive clause). It does NOT perform general SMT/SAT solving over arbitrary
  nested boolean formulas.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from pricing_engine.condition_evaluator import SUPPORTED_CONDITION_KEYS, validate_conditions
from pricing_engine.exceptions import ConfigValidationError
from pricing_engine.utils import parse_iso_date, to_decimal

SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_INFO = "INFO"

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
SUPPORTED_CALC_TYPES: frozenset[str] = frozenset({"percentage", "fixed", "tiered"})
SUPPORTED_COUPON_CALC_TYPES: frozenset[str] = frozenset({"percentage", "fixed"})
SUPPORTED_TAX_MODES: frozenset[str] = frozenset({"zero_rated", "exempt", "fixed_rate", "slab_based"})


@dataclass(frozen=True)
class ConflictItem:
    """A single structured conflict/validation finding."""

    conflict_id: str
    severity: str  # "ERROR", "WARNING", "INFO"
    affected_rules: tuple[str, ...]
    explanation: str
    suggested_resolution: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_id": self.conflict_id,
            "severity": self.severity,
            "affected_rules": list(self.affected_rules),
            "explanation": self.explanation,
            "suggested_resolution": self.suggested_resolution,
        }


@dataclass(frozen=True)
class ConflictReport:
    """Aggregated conflict detection report for a raw configuration dictionary."""

    items: tuple[ConflictItem, ...] = field(default_factory=tuple)

    @property
    def errors(self) -> tuple[ConflictItem, ...]:
        return tuple(i for i in self.items if i.severity == SEVERITY_ERROR)

    @property
    def warnings(self) -> tuple[ConflictItem, ...]:
        return tuple(i for i in self.items if i.severity == SEVERITY_WARNING)

    @property
    def infos(self) -> tuple[ConflictItem, ...]:
        return tuple(i for i in self.items if i.severity == SEVERITY_INFO)

    @property
    def has_errors(self) -> bool:
        return any(i.severity == SEVERITY_ERROR for i in self.items)

    @property
    def can_activate(self) -> bool:
        return not self.has_errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "can_activate": self.can_activate,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "info_count": len(self.infos),
            "findings": [item.to_dict() for item in self.items],
        }


def _safe_dec(value: Any) -> Decimal | None:
    try:
        return to_decimal(value)
    except ValueError:
        return None


def _safe_date(value: Any) -> date | None:
    if value is None:
        return None
    try:
        return parse_iso_date(value)
    except ValueError:
        return None


def _check_condition_contradictions(
    entity_id: str,
    conditions: dict[str, Any],
    items: list[ConflictItem],
    counter: list[int],
) -> None:
    """Detect common structural contradictions inside a condition dictionary."""
    def _add(severity: str, msg: str, resolution: str) -> None:
        counter[0] += 1
        items.append(
            ConflictItem(
                conflict_id=f"COND-{counter[0]:03d}",
                severity=severity,
                affected_rules=(entity_id,),
                explanation=msg,
                suggested_resolution=resolution,
            )
        )

    min_q = conditions.get("minimum_quantity")
    max_q = conditions.get("maximum_quantity")
    if isinstance(min_q, int) and isinstance(max_q, int) and not isinstance(min_q, bool) and not isinstance(max_q, bool):
        if min_q > max_q:
            _add(
                SEVERITY_ERROR,
                f"Rule '{entity_id}' has contradictory quantity bounds: minimum_quantity ({min_q}) > maximum_quantity ({max_q}).",
                "Set minimum_quantity <= maximum_quantity.",
            )

    min_amt = _safe_dec(conditions["minimum_order_amount"]) if "minimum_order_amount" in conditions else None
    max_amt = _safe_dec(conditions["maximum_order_amount"]) if "maximum_order_amount" in conditions else None
    if min_amt is not None and max_amt is not None and min_amt > max_amt:
        _add(
            SEVERITY_ERROR,
            f"Rule '{entity_id}' has contradictory order amount bounds: minimum_order_amount ({min_amt}) > maximum_order_amount ({max_amt}).",
            "Set minimum_order_amount <= maximum_order_amount.",
        )

    d_from = _safe_date(conditions.get("registration_date_from"))
    d_until = _safe_date(conditions.get("registration_date_until"))
    if d_from and d_until and d_from > d_until:
        _add(
            SEVERITY_ERROR,
            f"Rule '{entity_id}' has contradictory registration date window: {d_from} > {d_until}.",
            "Set registration_date_from <= registration_date_until.",
        )

    if "requires_rural_eligibility" in conditions and "rural_education_eligible" in conditions:
        if conditions["requires_rural_eligibility"] != conditions["rural_education_eligible"]:
            _add(
                SEVERITY_ERROR,
                f"Rule '{entity_id}' has contradictory rural eligibility flags in conditions.",
                "Use a single consistent rural_education_eligible value.",
            )

    if "has_coupon" in conditions and conditions["has_coupon"] is False and "coupon_code" in conditions:
        _add(
            SEVERITY_ERROR,
            f"Rule '{entity_id}' requires has_coupon=false while also requiring a specific coupon_code.",
            "Remove either has_coupon=false or coupon_code from conditions.",
        )

    # Check direct contradiction inside `all` sub-clauses.
    all_clauses = conditions.get("all")
    if isinstance(all_clauses, list):
        rural_vals = set()
        for sub in all_clauses:
            if isinstance(sub, dict):
                _check_condition_contradictions(entity_id, sub, items, counter)
                for rk in ("requires_rural_eligibility", "rural_education_eligible"):
                    if rk in sub and isinstance(sub[rk], bool):
                        rural_vals.add(sub[rk])
        if len(rural_vals) > 1:
            _add(
                SEVERITY_ERROR,
                f"Rule '{entity_id}' has conflicting rural_education_eligible values inside 'all' conditions.",
                "Ensure every clause in 'all' agrees on rural_education_eligible.",
            )

    not_clause = conditions.get("not")
    if isinstance(not_clause, dict):
        for k, v in not_clause.items():
            if k in conditions and k not in {"all", "any", "not"} and conditions[k] == v:
                _add(
                    SEVERITY_ERROR,
                    f"Rule '{entity_id}' directly contradicts itself on condition '{k}' (required and negated).",
                    f"Remove the conflicting '{k}' condition from either the rule or its 'not' block.",
                )


def detect_conflicts(raw_config: object) -> ConflictReport:
    """Analyze a raw configuration mapping and return structured conflict findings."""
    items: list[ConflictItem] = []
    counter = [0]

    def _add(severity: str, prefix: str, affected: tuple[str, ...], explanation: str, resolution: str) -> None:
        counter[0] += 1
        items.append(
            ConflictItem(
                conflict_id=f"{prefix}-{counter[0]:03d}",
                severity=severity,
                affected_rules=affected,
                explanation=explanation,
                suggested_resolution=resolution,
            )
        )

    if not isinstance(raw_config, dict):
        _add(
            SEVERITY_ERROR,
            "ROOT",
            ("root",),
            "Root configuration must be a JSON/YAML object.",
            "Wrap configuration sections in a top-level mapping/object.",
        )
        return ConflictReport(tuple(items))

    required_root = (
        "metadata",
        "global_settings",
        "discount_rules",
        "coupons",
        "gst_slabs",
        "category_tax_mappings",
    )
    missing_root = [k for k in required_root if k not in raw_config]
    if missing_root:
        _add(
            SEVERITY_ERROR,
            "SCHEMA",
            tuple(missing_root),
            f"Missing mandatory top-level section(s): {', '.join(missing_root)}.",
            "Add all required sections to the configuration file.",
        )

    # Discount rule checks
    raw_rules = raw_config.get("discount_rules", [])
    seen_rule_ids: set[str] = set()
    group_members: dict[str, list[dict[str, Any]]] = defaultdict(list)
    active_exclusive_rules: list[str] = []
    priority_buckets: dict[int, list[str]] = defaultdict(list)

    if not isinstance(raw_rules, list):
        _add(
            SEVERITY_ERROR,
            "RULE",
            ("discount_rules",),
            "'discount_rules' must be a list.",
            "Define discount_rules as an array of rule objects.",
        )
        raw_rules = []

    req_rule_fields = (
        "rule_id", "name", "discount_type", "calculation_type", "value",
        "priority", "active", "exclusive", "min_order_amount", "min_quantity",
        "eligible_customer_types", "eligible_categories",
        "requires_rural_eligibility", "start_date", "expiry_date",
    )

    for idx, entry in enumerate(raw_rules):
        if not isinstance(entry, dict):
            _add(
                SEVERITY_ERROR,
                "RULE",
                (f"discount_rules[{idx}]",),
                f"discount_rules[{idx}] must be an object.",
                "Replace with a valid rule mapping.",
            )
            continue

        rid = str(entry.get("rule_id") or f"discount_rules[{idx}]").strip().upper()
        missing = [f for f in req_rule_fields if f not in entry]
        if missing:
            _add(
                SEVERITY_ERROR,
                "FIELD",
                (rid,),
                f"Rule '{rid}' is missing required field(s): {', '.join(missing)}.",
                "Add the missing mandatory fields to this rule.",
            )

        if rid in seen_rule_ids:
            _add(
                SEVERITY_ERROR,
                "DUP",
                (rid,),
                f"Duplicate discount rule_id '{rid}' detected.",
                "Rename one of the duplicate rules to a unique identifier.",
            )
        seen_rule_ids.add(rid)

        dtype = str(entry.get("discount_type", "")).strip().lower()
        if dtype and dtype not in SUPPORTED_DISCOUNT_TYPES:
            _add(
                SEVERITY_ERROR,
                "TYPE",
                (rid,),
                f"Unsupported discount_type '{dtype}' in rule '{rid}'.",
                f"Use one of: {', '.join(sorted(SUPPORTED_DISCOUNT_TYPES))}.",
            )

        ctype = str(entry.get("calculation_type", "")).strip().lower()
        if ctype and ctype not in SUPPORTED_CALC_TYPES:
            _add(
                SEVERITY_ERROR,
                "TYPE",
                (rid,),
                f"Unsupported calculation_type '{ctype}' in rule '{rid}'.",
                f"Use one of: {', '.join(sorted(SUPPORTED_CALC_TYPES))}.",
            )

        prio = entry.get("priority")
        if "priority" in entry:
            if isinstance(prio, bool) or not isinstance(prio, int):
                _add(
                    SEVERITY_ERROR,
                    "PRIO",
                    (rid,),
                    f"Rule '{rid}' has non-integer priority ({prio!r}).",
                    "Set priority to an integer value (e.g., 10, 20, 30).",
                )
            else:
                if prio < 0:
                    _add(
                        SEVERITY_WARNING,
                        "PRIO",
                        (rid,),
                        f"Rule '{rid}' uses a negative priority ({prio}).",
                        "Prefer non-negative priority integers for clarity.",
                    )
                if entry.get("active", False):
                    priority_buckets[prio].append(rid)

        val = _safe_dec(entry.get("value")) if "value" in entry else None
        if "value" in entry:
            if val is None:
                _add(
                    SEVERITY_ERROR,
                    "VAL",
                    (rid,),
                    f"Rule '{rid}' value ({entry.get('value')!r}) is not a valid decimal.",
                    "Provide an exact numeric string (e.g., '10' or '50.00').",
                )
            elif val < Decimal("0"):
                _add(
                    SEVERITY_ERROR,
                    "VAL",
                    (rid,),
                    f"Rule '{rid}' has negative discount value ({val}).",
                    "Discount values must be >= 0.",
                )
            elif ctype == "percentage" and val > Decimal("100"):
                _add(
                    SEVERITY_ERROR,
                    "VAL",
                    (rid,),
                    f"Rule '{rid}' has percentage value {val}% exceeding 100%.",
                    "Set percentage discount value between 0 and 100.",
                )

        if "max_discount_amount" in entry and entry["max_discount_amount"] is not None:
            max_disc = _safe_dec(entry["max_discount_amount"])
            if max_disc is None or max_disc < Decimal("0"):
                _add(
                    SEVERITY_ERROR,
                    "CAP",
                    (rid,),
                    f"Rule '{rid}' has invalid max_discount_amount ({entry['max_discount_amount']!r}).",
                    "Set max_discount_amount to null or a non-negative decimal string.",
                )
            elif ctype == "fixed" and val is not None and max_disc < val:
                _add(
                    SEVERITY_WARNING,
                    "CAP",
                    (rid,),
                    f"Rule '{rid}' is a fixed discount of {val} capped lower at max_discount_amount {max_disc}.",
                    "Lower the fixed value or increase max_discount_amount so the cap matches intent.",
                )

        s_date = _safe_date(entry.get("start_date"))
        e_date = _safe_date(entry.get("expiry_date"))
        if entry.get("start_date") is not None and s_date is None:
            _add(
                SEVERITY_ERROR,
                "DATE",
                (rid,),
                f"Rule '{rid}' has invalid start_date format ({entry.get('start_date')!r}).",
                "Use ISO date format YYYY-MM-DD.",
            )
        if entry.get("expiry_date") is not None and e_date is None:
            _add(
                SEVERITY_ERROR,
                "DATE",
                (rid,),
                f"Rule '{rid}' has invalid expiry_date format ({entry.get('expiry_date')!r}).",
                "Use ISO date format YYYY-MM-DD.",
            )
        if s_date and e_date and s_date > e_date:
            _add(
                SEVERITY_ERROR,
                "DATE",
                (rid,),
                f"Rule '{rid}' start_date ({s_date}) is after expiry_date ({e_date}).",
                "Set start_date <= expiry_date.",
            )

        is_excl = entry.get("exclusive") is True
        is_stackable = entry.get("stackable", True)
        if is_excl and is_stackable is True and "stackable" in entry:
            _add(
                SEVERITY_WARNING,
                "EXCL",
                (rid,),
                f"Rule '{rid}' sets both exclusive=true and stackable=true, which is contradictory.",
                "Set stackable=false for exclusive rules, or exclusive=false for stackable rules.",
            )

        if entry.get("active", False) and (is_excl or is_stackable is False):
            active_exclusive_rules.append(rid)

        egroup = entry.get("exclusive_group")
        if isinstance(egroup, str) and egroup.strip():
            norm_group = egroup.strip().lower()
            if entry.get("active", False):
                group_members[norm_group].append(entry)
            if is_excl:
                _add(
                    SEVERITY_INFO,
                    "EXCL",
                    (rid,),
                    f"Rule '{rid}' is both globally exclusive and inside exclusive_group '{norm_group}'.",
                    "Use exclusive_group alone if it should only exclude sibling group rules.",
                )

        if "conditions" in entry and entry["conditions"] is not None:
            cond = entry["conditions"]
            if not isinstance(cond, dict):
                _add(
                    SEVERITY_ERROR,
                    "COND",
                    (rid,),
                    f"Rule '{rid}' conditions must be an object/mapping.",
                    "Provide a declarative conditions dictionary.",
                )
            else:
                bad_keys = [k for k in cond if k not in SUPPORTED_CONDITION_KEYS]
                if bad_keys:
                    _add(
                        SEVERITY_ERROR,
                        "COND",
                        (rid,),
                        f"Rule '{rid}' uses unsupported condition key(s): {', '.join(bad_keys)}.",
                        f"Use supported keys: {', '.join(sorted(SUPPORTED_CONDITION_KEYS))}.",
                    )
                else:
                    try:
                        validate_conditions(cond, f"rule '{rid}'")
                    except ConfigValidationError as exc:
                        _add(
                            SEVERITY_ERROR,
                            "COND",
                            (rid,),
                            str(exc),
                            "Fix the invalid condition value or structure.",
                        )
                    _check_condition_contradictions(rid, cond, items, counter)

    for prio, members in sorted(priority_buckets.items()):
        if len(members) > 1:
            _add(
                SEVERITY_INFO,
                "PRIO",
                tuple(sorted(members)),
                f"Active rules share priority {prio}: {', '.join(sorted(members))}. Ties break deterministically by ascending rule_id.",
                "Assign distinct priorities if a specific business evaluation order is required.",
            )

    if len(active_exclusive_rules) > 1:
        _add(
            SEVERITY_INFO,
            "EXCL",
            tuple(sorted(active_exclusive_rules)),
            f"Multiple active globally exclusive rules exist ({', '.join(sorted(active_exclusive_rules))}). Only the highest-priority eligible one will apply.",
            "Confirm priority ordering or assign distinct exclusive_group values if they should compete per group.",
        )

    for group_name, grp_members in sorted(group_members.items()):
        if len(grp_members) > 1:
            member_ids = tuple(sorted(str(m.get("rule_id", "")).upper() for m in grp_members))
            _add(
                SEVERITY_WARNING,
                "GROUP",
                member_ids,
                f"Exclusive group '{group_name}' contains {len(grp_members)} active competing rules ({', '.join(member_ids)}). Only the highest-priority eligible member will apply.",
                "Review priority order inside this group to ensure intended winner precedence.",
            )

    # Coupon checks
    raw_coupons_obj: Any = raw_config.get("coupons", [])
    raw_coupons: list[Any] = raw_coupons_obj if isinstance(raw_coupons_obj, list) else []
    seen_coupons: set[str] = set()
    if raw_coupons:
        for idx, entry in enumerate(raw_coupons):
            if not isinstance(entry, dict):
                _add(
                    SEVERITY_ERROR,
                    "COUPON",
                    (f"coupons[{idx}]",),
                    f"coupons[{idx}] must be an object.",
                    "Replace with a valid coupon mapping.",
                )
                continue
            code = str(entry.get("coupon_code") or f"coupons[{idx}]").strip().upper()
            if code in seen_coupons:
                _add(
                    SEVERITY_ERROR,
                    "DUP",
                    (code,),
                    f"Duplicate coupon_code '{code}' detected.",
                    "Ensure every coupon code is unique (case-insensitive).",
                )
            seen_coupons.add(code)

            ctype = str(entry.get("calculation_type", "")).strip().lower()
            if ctype and ctype not in SUPPORTED_COUPON_CALC_TYPES:
                _add(
                    SEVERITY_ERROR,
                    "COUPON",
                    (code,),
                    f"Unsupported coupon calculation_type '{ctype}' in coupon '{code}'.",
                    "Use 'percentage' or 'fixed'.",
                )
            val = _safe_dec(entry.get("value")) if "value" in entry else None
            if val is not None:
                if val < Decimal("0"):
                    _add(
                        SEVERITY_ERROR,
                        "COUPON",
                        (code,),
                        f"Coupon '{code}' has negative value ({val}).",
                        "Coupon values must be >= 0.",
                    )
                elif ctype == "percentage" and val > Decimal("100"):
                    _add(
                        SEVERITY_ERROR,
                        "COUPON",
                        (code,),
                        f"Coupon '{code}' percentage {val}% exceeds 100%.",
                        "Set coupon percentage between 0 and 100.",
                    )

            s_date = _safe_date(entry.get("start_date"))
            e_date = _safe_date(entry.get("expiry_date"))
            if s_date and e_date and s_date > e_date:
                _add(
                    SEVERITY_ERROR,
                    "DATE",
                    (code,),
                    f"Coupon '{code}' start_date ({s_date}) is after expiry_date ({e_date}).",
                    "Set start_date <= expiry_date.",
                )

            max_uses = entry.get("max_uses")
            per_user = entry.get("max_uses_per_user")
            if isinstance(max_uses, int) and isinstance(per_user, int) and per_user > max_uses:
                _add(
                    SEVERITY_WARNING,
                    "COUPON",
                    (code,),
                    f"Coupon '{code}' has max_uses_per_user ({per_user}) > total max_uses ({max_uses}).",
                    "Set max_uses_per_user <= max_uses.",
                )

            if "conditions" in entry and isinstance(entry["conditions"], dict):
                _check_condition_contradictions(code, entry["conditions"], items, counter)

    # GST slab checks
    raw_slabs = raw_config.get("gst_slabs", [])
    parsed_slabs: list[tuple[str, Decimal, Decimal | None]] = []
    seen_slabs: set[str] = set()
    if isinstance(raw_slabs, list):
        for idx, entry in enumerate(raw_slabs):
            if not isinstance(entry, dict):
                continue
            sid = str(entry.get("slab_id") or f"gst_slabs[{idx}]").strip().upper()
            if sid in seen_slabs:
                _add(
                    SEVERITY_ERROR,
                    "GST",
                    (sid,),
                    f"Duplicate GST slab_id '{sid}'.",
                    "Use unique slab IDs.",
                )
            seen_slabs.add(sid)
            lo = _safe_dec(entry.get("min_amount"))
            hi = _safe_dec(entry.get("max_amount")) if entry.get("max_amount") is not None else None
            rate = _safe_dec(entry.get("rate_percent"))
            if rate is not None and (rate < Decimal("0") or rate > Decimal("100")):
                _add(
                    SEVERITY_ERROR,
                    "GST",
                    (sid,),
                    f"GST slab '{sid}' rate_percent ({rate}) must be between 0 and 100.",
                    "Set a valid GST rate between 0 and 100.",
                )
            if lo is not None:
                if lo < Decimal("0"):
                    _add(
                        SEVERITY_ERROR,
                        "GST",
                        (sid,),
                        f"GST slab '{sid}' min_amount ({lo}) cannot be negative.",
                        "Set min_amount >= 0.00.",
                    )
                if hi is not None and hi <= lo:
                    _add(
                        SEVERITY_ERROR,
                        "GST",
                        (sid,),
                        f"GST slab '{sid}' max_amount ({hi}) must be greater than min_amount ({lo}).",
                        "Ensure max_amount > min_amount.",
                    )
                parsed_slabs.append((sid, lo, hi))

    parsed_slabs.sort(key=lambda t: t[1])
    for i in range(len(parsed_slabs) - 1):
        sid1, _, hi1 = parsed_slabs[i]
        sid2, lo2, _ = parsed_slabs[i + 1]
        if hi1 is None:
            _add(
                SEVERITY_ERROR,
                "GST",
                (sid1, sid2),
                f"Open-ended GST slab '{sid1}' overlaps with '{sid2}'.",
                "Only the highest GST slab may have max_amount = null.",
            )
        elif lo2 < hi1:
            _add(
                SEVERITY_ERROR,
                "GST",
                (sid1, sid2),
                f"Overlapping GST slabs: '{sid1}' ends at {hi1} while '{sid2}' starts at {lo2}.",
                "Adjust slab boundaries to form non-overlapping half-open intervals [min, max).",
            )
        elif lo2 > hi1:
            _add(
                SEVERITY_ERROR,
                "GST",
                (sid1, sid2),
                f"Gap between GST slabs: '{sid1}' ends at {hi1} and '{sid2}' starts at {lo2}.",
                "Align next slab min_amount with previous slab max_amount.",
            )

    # Category mapping checks
    raw_mappings = raw_config.get("category_tax_mappings", [])
    seen_cats: set[str] = set()
    if isinstance(raw_mappings, list):
        for entry in raw_mappings:
            if not isinstance(entry, dict):
                continue
            cat = str(entry.get("category", "")).strip().lower()
            if not cat:
                continue
            if cat in seen_cats:
                _add(
                    SEVERITY_ERROR,
                    "GST",
                    (cat,),
                    f"Duplicate category_tax_mappings entry for '{cat}'.",
                    "Keep a single tax mapping per product category.",
                )
            seen_cats.add(cat)
            mode = str(entry.get("tax_mode", "")).strip().lower()
            if mode and mode not in SUPPORTED_TAX_MODES:
                _add(
                    SEVERITY_ERROR,
                    "GST",
                    (cat,),
                    f"Unsupported tax_mode '{mode}' for category '{cat}'.",
                    f"Use one of: {', '.join(sorted(SUPPORTED_TAX_MODES))}.",
                )

    return ConflictReport(tuple(items))
