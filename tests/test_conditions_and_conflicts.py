"""Tests for YAML loading, JSON Schema, declarative conditions, exclusive groups, tiers, and conflicts."""

from __future__ import annotations

import copy
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from pricing_engine.condition_evaluator import compile_conditions, evaluate_conditions, validate_conditions
from pricing_engine.config_loader import (
    DEFAULT_CONFIG_PATH,
    clear_config_cache,
    export_config_text,
    load_config,
    parse_config_text,
    validate_against_json_schema,
)
from pricing_engine.conflict_detector import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING, detect_conflicts
from pricing_engine.engine import PricingEngine
from pricing_engine.exceptions import ConfigurationError, ConfigValidationError, SchemaValidationError
from pricing_engine.models import Order
from pricing_engine.validators import validate_config_dict

YAML_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "pricing_rules.yaml"


def _base_raw() -> dict:
    return json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"), parse_float=str)


def _sample_order(**overrides) -> Order:
    defaults = {
        "product_id": "KIT-1",
        "product_name": "Rural Kit",
        "product_category": "education_kits",
        "unit_price": Decimal("1000.00"),
        "quantity": 1,
        "customer_type": "student",
        "rural_education_eligible": True,
        "order_date": date(2026, 12, 22),
        "coupon_code": None,
        "region": "rural_maharashtra",
        "campaign_id": "winter_2026",
    }
    defaults.update(overrides)
    return Order(**defaults)


def test_yaml_sample_config_loads_and_validates_schema() -> None:
    cfg = load_config(YAML_CONFIG_PATH, validate_schema=True)
    assert cfg.schema_version == "1.1"
    assert cfg.global_settings.supplier_state == "MH"
    assert "EDU200" in cfg.coupons
    assert cfg.coupons["EDU200"].max_uses == 100
    assert cfg.coupons["EDU200"].max_uses_per_user == 1


def test_yaml_float_preserved_as_decimal_string() -> None:
    raw = _base_raw()
    raw["discount_rules"][0]["value"] = 12.75
    yaml_text = export_config_text(raw, fmt="yaml")
    parsed = parse_config_text(yaml_text, fmt="yaml")
    assert isinstance(parsed, dict)
    assert parsed["discount_rules"][0]["value"] == "12.75"
    cfg = validate_config_dict(parsed)
    rule = next(r for r in cfg.discount_rules if r.rule_id == "STUDENT10")
    assert rule.value == Decimal("12.75")


def test_yaml_empty_or_invalid_syntax_rejected() -> None:
    with pytest.raises(ConfigurationError, match="empty"):
        parse_config_text("   ", fmt="yaml")
    with pytest.raises(ConfigurationError, match="Invalid YAML"):
        parse_config_text("key: [unclosed", fmt="yaml")
    with pytest.raises(ConfigurationError, match="Unsupported configuration format"):
        parse_config_text("{}", fmt="xml")


def test_config_cache_reuse_and_clear() -> None:
    clear_config_cache()
    cfg1 = load_config(DEFAULT_CONFIG_PATH, use_cache=True)
    cfg2 = load_config(DEFAULT_CONFIG_PATH, use_cache=True)
    assert cfg1 is cfg2
    clear_config_cache()
    cfg3 = load_config(DEFAULT_CONFIG_PATH, use_cache=True)
    assert cfg3 is not cfg1
    assert cfg3.checksum == cfg1.checksum


def test_unknown_field_rejected_by_validator_and_schema() -> None:
    raw = _base_raw()
    raw["unexpected_key"] = "oops"
    with pytest.raises(ConfigValidationError, match="Unknown field"):
        validate_config_dict(raw)
    with pytest.raises(SchemaValidationError, match="Additional properties"):
        validate_against_json_schema(raw)


def test_unsupported_schema_version_rejected() -> None:
    raw = _base_raw()
    raw["schema_version"] = "9.9"
    with pytest.raises(ConfigValidationError, match="Unsupported schema_version"):
        validate_config_dict(raw)


def test_declarative_conditions_all_any_not() -> None:
    cond = {
        "all": [
            {"student_category": "rural"},
            {"any": [{"region": ["rural_maharashtra", "rural_odisha"]}, {"campaign_id": "special"}]},
            {"minimum_quantity": 2},
            {"maximum_quantity": 50},
            {"minimum_order_amount": "500.00"},
            {"maximum_order_amount": "50000.00"},
            {"registration_date_from": "2026-12-01"},
            {"registration_date_until": "2027-01-31"},
            {"not": {"has_coupon": True}},
        ]
    }
    pred = compile_conditions(cond)
    assert pred is not None
    ok, _ = pred(_sample_order(quantity=5), Decimal("5000.00"))
    assert ok is True

    ok_fail_coupon, reason = pred(_sample_order(quantity=5, coupon_code="EDU50"), Decimal("5000.00"))
    assert ok_fail_coupon is False
    assert "negated" in reason

    ok_fail_region, _ = pred(_sample_order(quantity=5, region="urban_delhi", campaign_id="other"), Decimal("5000.00"))
    assert ok_fail_region is False


def test_invalid_condition_key_and_types_rejected() -> None:
    with pytest.raises(ConfigValidationError, match="Unsupported condition key"):
        validate_conditions({"eval": "1+1"})
    with pytest.raises(ConfigValidationError, match="boolean"):
        validate_conditions({"has_coupon": "yes"})
    with pytest.raises(ConfigValidationError, match="integer >= 1"):
        validate_conditions({"minimum_quantity": 0})
    with pytest.raises(ConfigValidationError, match="cannot be negative"):
        validate_conditions({"minimum_order_amount": "-10"})
    ok, _ = evaluate_conditions(None, _sample_order(), Decimal("100.00"))
    assert ok is True


def test_exclusive_group_and_tiered_discount_yaml_engine() -> None:
    engine = PricingEngine.from_config_file(YAML_CONFIG_PATH)
    # School ordering 30 kits at 500 each -> subtotal 15,000, rural=False so GROUP_REG_500 won't match?
    # Actually region=rural_maharashtra matches GROUP_REG_500 (prio 30) AND TIERED_SCHOOL_BULK (prio 35)
    # in exclusive_group='registration_offer'. GROUP_REG_500 wins the group!
    order = _sample_order(
        unit_price=Decimal("500.00"),
        quantity=30,
        customer_type="school",
        rural_education_eligible=False,
        region="rural_maharashtra",
    )
    bd = engine.calculate(order)
    applied_ids = [d.rule_id for d in bd.applied_discounts]
    assert "GROUP_REG_500" in applied_ids
    assert "TIERED_SCHOOL_BULK" not in applied_ids
    skipped = {ev.rule_id: ev for ev in bd.evaluations if not ev.applied}
    assert "registration_offer" in skipped["TIERED_SCHOOL_BULK"].reason

    # Urban school ordering 30 kits -> GROUP_REG_500 fails region condition; TIERED_SCHOOL_BULK (12%) wins!
    order2 = _sample_order(
        unit_price=Decimal("500.00"),
        quantity=30,
        customer_type="school",
        rural_education_eligible=False,
        region="urban_pune",
    )
    bd2 = engine.calculate(order2)
    applied_map = {d.rule_id: d for d in bd2.applied_discounts}
    assert "TIERED_SCHOOL_BULK" in applied_map
    assert applied_map["TIERED_SCHOOL_BULK"].calculation_type == "percentage"
    assert applied_map["TIERED_SCHOOL_BULK"].configured_value == Decimal("12")


def test_capped_percentage_discount_enforced() -> None:
    engine = PricingEngine.from_config_file(YAML_CONFIG_PATH)
    # 20% of 20,000 = 4,000, but RURAL_STUDENT_20 has max_discount_amount = 2,000.00
    order = _sample_order(unit_price=Decimal("20000.00"), quantity=1)
    bd = engine.calculate(order)
    rural_disc = next(d for d in bd.applied_discounts if d.rule_id == "RURAL_STUDENT_20")
    assert rural_disc.amount == Decimal("2000.00")


def test_conflict_detector_catches_errors_warnings_and_infos() -> None:
    raw = _base_raw()
    dup = copy.deepcopy(raw["discount_rules"][0])
    dup["exclusive"] = True
    dup["stackable"] = True
    dup["exclusive_group"] = "grp_a"
    dup["priority"] = -5
    dup["conditions"] = {"minimum_quantity": 10, "maximum_quantity": 2}
    raw["discount_rules"].append(dup)

    raw["discount_rules"].append(
        {
            **copy.deepcopy(raw["discount_rules"][1]),
            "rule_id": "BAD_RULE",
            "discount_type": "unknown_type",
            "value": "150",
            "start_date": "2027-12-31",
            "expiry_date": "2026-01-01",
            "exclusive_group": "grp_a",
            "conditions": {"minimum_order_amount": "500", "maximum_order_amount": "100", "has_coupon": False, "coupon_code": "X"},
        }
    )
    raw["coupons"].append(copy.deepcopy(raw["coupons"][0]))
    raw["gst_slabs"][1]["min_amount"] = "400.00"

    report = detect_conflicts(raw)
    assert report.has_errors is True
    assert report.can_activate is False
    severities = {item.severity for item in report.items}
    assert SEVERITY_ERROR in severities
    assert SEVERITY_WARNING in severities
    assert SEVERITY_INFO in severities
    as_dict = report.to_dict()
    assert as_dict["error_count"] >= 5


def test_conflict_detector_clean_default_config_can_activate() -> None:
    report = detect_conflicts(_base_raw())
    assert report.can_activate is True
    assert report.has_errors is False


def test_conflict_detector_additional_edge_cases() -> None:
    # Non-dict root
    r_root = detect_conflicts(["not-a-dict"])
    assert r_root.has_errors is True

    # Missing root sections + invalid rule/coupon/gst structures
    r_miss = detect_conflicts(
        {
            "discount_rules": [
                "bad-entry",
                {
                    "rule_id": "X1",
                    "calculation_type": "invalid",
                    "priority": "high",
                    "value": "notnum",
                    "max_discount_amount": "-5",
                    "start_date": "bad-date",
                    "expiry_date": "bad-date",
                    "conditions": "not-a-dict",
                },
                {
                    "rule_id": "X2",
                    "calculation_type": "fixed",
                    "value": "50",
                    "max_discount_amount": "5",
                    "conditions": {"bad_key": 1},
                },
                {
                    "rule_id": "X2_NEG",
                    "calculation_type": "fixed",
                    "value": "-10",
                },
                {
                    "rule_id": "X3",
                    "calculation_type": "percentage",
                    "value": "10",
                    "conditions": {
                        "all": [
                            {"rural_education_eligible": True},
                            {"rural_education_eligible": False},
                        ],
                        "student_category": "rural",
                        "not": {"student_category": "rural"},
                    },
                },
                {
                    "rule_id": "X4",
                    "calculation_type": "percentage",
                    "value": "10",
                    "conditions": {"registration_date_from": "2027-01-01", "registration_date_until": "2026-01-01"},
                },
            ],
            "coupons": [
                "bad-coupon",
                {
                    "coupon_code": "C1",
                    "calculation_type": "tiered",
                    "value": "-1",
                    "max_uses": 5,
                    "max_uses_per_user": 10,
                    "start_date": "2027-01-01",
                    "expiry_date": "2026-01-01",
                    "conditions": {"minimum_quantity": 9, "maximum_quantity": 2},
                },
                {
                    "coupon_code": "C2",
                    "calculation_type": "percentage",
                    "value": "150",
                },
            ],
            "gst_slabs": [
                {"slab_id": "S1", "min_amount": "-5", "max_amount": "10", "rate_percent": "120"},
                {"slab_id": "S1", "min_amount": "10", "max_amount": "5", "rate_percent": "5"},
                {"slab_id": "S_OPEN", "min_amount": "20", "max_amount": None, "rate_percent": "12"},
                {"slab_id": "S_AFTER", "min_amount": "50", "max_amount": "100", "rate_percent": "18"},
                {"slab_id": "S_GAP", "min_amount": "200", "max_amount": None, "rate_percent": "28"},
            ],
            "category_tax_mappings": [
                {"category": "cat1", "tax_mode": "mystery"},
                {"category": "cat1", "tax_mode": "fixed_rate"},
            ],
        }
    )
    assert r_miss.has_errors is True
    assert len(r_miss.errors) >= 10
    assert len(r_miss.warnings) >= 2


def test_condition_evaluator_extra_leaves_and_validation_errors() -> None:
    pred = compile_conditions(
        {
            "customer_type": "student",
            "course_category": "education_kits",
            "coupon_code": "EDU50",
            "rural_education_eligible": True,
        }
    )
    assert pred is not None
    ok, _ = pred(_sample_order(coupon_code="EDU50"), Decimal("1000.00"))
    assert ok is True
    ok_bad, _ = pred(_sample_order(coupon_code="OTHER"), Decimal("1000.00"))
    assert ok_bad is False

    for bad_cond in (
        "not-a-dict",
        {"all": []},
        {"not": {}},
        {"region": []},
        {"minimum_order_amount": "abc"},
        {"registration_date_from": "bad-date"},
        {"customer_type": [""]},
    ):
        with pytest.raises(ConfigValidationError):
            validate_conditions(bad_cond)


def test_validators_tiered_and_config_edge_cases() -> None:
    raw = _base_raw()
    raw["discount_rules"][0]["calculation_type"] = "tiered"
    raw["discount_rules"][0]["tiers"] = []
    with pytest.raises(ConfigValidationError, match="at least one tier"):
        validate_config_dict(raw)

    raw["discount_rules"][0]["tiers"] = [
        {"min_quantity": 5, "max_quantity": 2, "calculation_type": "percentage", "value": "10"}
    ]
    with pytest.raises(ConfigValidationError, match="max_quantity"):
        validate_config_dict(raw)

    raw["discount_rules"][0]["tiers"] = [
        {"min_quantity": 5, "calculation_type": "mystery", "value": "10"}
    ]
    with pytest.raises(ConfigValidationError, match="Unsupported tier calculation_type"):
        validate_config_dict(raw)

    raw2 = _base_raw()
    raw2["global_settings"]["priority_order"] = "sideways"
    with pytest.raises(ConfigValidationError, match="priority_order"):
        validate_config_dict(raw2)

    raw3 = _base_raw()
    raw3["category_tax_mappings"][0]["tax_mode"] = "fixed_rate"
    raw3["category_tax_mappings"][0]["fixed_rate_percent"] = None
    with pytest.raises(ConfigValidationError, match="requires fixed_rate_percent"):
        validate_config_dict(raw3)

    raw4 = _base_raw()
    raw4["category_tax_mappings"][1]["fixed_rate_percent"] = "5"
    with pytest.raises(ConfigValidationError, match="non-zero fixed_rate_percent"):
        validate_config_dict(raw4)

    raw5 = _base_raw()
    raw5["category_tax_mappings"] = []
    with pytest.raises(ConfigValidationError, match="non-empty"):
        validate_config_dict(raw5)

    # Descending priority order config executes cleanly
    raw6 = _base_raw()
    raw6["global_settings"]["priority_order"] = "desc"
    cfg_desc = validate_config_dict(raw6)
    assert cfg_desc.discount_rules[0].priority >= cfg_desc.discount_rules[-1].priority
