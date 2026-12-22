"""Tests for configuration loading, validation, and dynamic rule updates."""

from __future__ import annotations

import copy
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from pricing_engine.config_loader import DEFAULT_CONFIG_PATH, load_config
from pricing_engine.engine import PricingEngine
from pricing_engine.exceptions import ConfigValidationError, ConfigurationError
from pricing_engine.models import Order
from pricing_engine.validators import validate_config_dict


@pytest.fixture
def base_raw_config() -> dict:
    """Load the default rules.json as a mutable dictionary for mutation tests."""
    return json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"), parse_float=str)


def test_default_config_loads_successfully() -> None:
    """The shipped config/rules.json should pass full validation."""
    config = load_config(DEFAULT_CONFIG_PATH)
    assert config.global_settings.currency_code == "INR"
    assert config.global_settings.locale == "en_IN"
    assert config.global_settings.timezone == "Asia/Kolkata"
    assert len(config.discount_rules) >= 5
    assert "EDU50" in config.coupons
    assert len(config.gst_slabs) == 4


def test_missing_config_file_raises_configuration_error(tmp_path: Path) -> None:
    """Scenario 36a: Missing config file should raise ConfigurationError."""
    missing = tmp_path / "does_not_exist.json"
    with pytest.raises(ConfigurationError, match="not found"):
        load_config(missing)


def test_malformed_json_raises_configuration_error(tmp_path: Path) -> None:
    """Scenario 36b: Invalid JSON syntax should raise ConfigurationError."""
    bad_file = tmp_path / "broken.json"
    bad_file.write_text("{ invalid json ", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="Invalid JSON"):
        load_config(bad_file)


def test_missing_required_root_section_rejected(base_raw_config: dict) -> None:
    """Missing required top-level key should raise ConfigValidationError."""
    del base_raw_config["gst_slabs"]
    with pytest.raises(ConfigValidationError, match="gst_slabs"):
        validate_config_dict(base_raw_config)


def test_duplicate_discount_rule_id_rejected(base_raw_config: dict) -> None:
    """Scenario 37: Duplicate discount rule IDs must be rejected."""
    dup = copy.deepcopy(base_raw_config["discount_rules"][0])
    base_raw_config["discount_rules"].append(dup)
    with pytest.raises(ConfigValidationError, match="Duplicate discount rule_id"):
        validate_config_dict(base_raw_config)


def test_duplicate_coupon_code_rejected(base_raw_config: dict) -> None:
    """Duplicate coupon codes (case-insensitive) must be rejected."""
    dup = copy.deepcopy(base_raw_config["coupons"][0])
    dup["coupon_code"] = dup["coupon_code"].lower()
    base_raw_config["coupons"].append(dup)
    with pytest.raises(ConfigValidationError, match="Duplicate coupon_code"):
        validate_config_dict(base_raw_config)


def test_invalid_discount_percentage_rejected(base_raw_config: dict) -> None:
    """Percentage discounts above 100% must fail validation."""
    base_raw_config["discount_rules"][0]["value"] = "120"
    with pytest.raises(ConfigValidationError, match="between 0 and 100"):
        validate_config_dict(base_raw_config)


def test_unsupported_discount_type_rejected(base_raw_config: dict) -> None:
    """Unsupported semantic rule types must fail validation."""
    base_raw_config["discount_rules"][0]["discount_type"] = "mystery_rule"
    with pytest.raises(ConfigValidationError, match="Unsupported discount_type"):
        validate_config_dict(base_raw_config)


def test_invalid_rule_date_range_rejected(base_raw_config: dict) -> None:
    """Start date after expiry date must fail validation."""
    base_raw_config["discount_rules"][0]["start_date"] = "2027-12-31"
    base_raw_config["discount_rules"][0]["expiry_date"] = "2026-01-01"
    with pytest.raises(ConfigValidationError, match="start_date"):
        validate_config_dict(base_raw_config)


def test_invalid_date_format_in_config_rejected(base_raw_config: dict) -> None:
    """Malformed ISO dates in config must fail validation."""
    base_raw_config["coupons"][0]["expiry_date"] = "31-12-2027"
    with pytest.raises(ConfigValidationError, match="YYYY-MM-DD"):
        validate_config_dict(base_raw_config)


def test_overlapping_gst_slabs_rejected(base_raw_config: dict) -> None:
    """Overlapping GST slab boundaries must fail validation."""
    base_raw_config["gst_slabs"][1]["min_amount"] = "400.00"
    with pytest.raises(ConfigValidationError, match="Overlapping GST slabs"):
        validate_config_dict(base_raw_config)


def test_gap_in_gst_slabs_rejected(base_raw_config: dict) -> None:
    """Gaps between consecutive GST slabs must fail validation."""
    base_raw_config["gst_slabs"][1]["min_amount"] = "600.00"
    with pytest.raises(ConfigValidationError, match="Gap detected"):
        validate_config_dict(base_raw_config)


def test_invalid_gst_rate_rejected(base_raw_config: dict) -> None:
    """GST rate > 100% must fail validation."""
    base_raw_config["gst_slabs"][0]["rate_percent"] = "150"
    with pytest.raises(ConfigValidationError, match="between 0 and 100"):
        validate_config_dict(base_raw_config)


def test_add_new_rule_purely_via_config_without_code_change(
    base_raw_config: dict, tmp_path: Path
) -> None:
    """Scenario 35: Adding a new rule in JSON takes effect with zero Python changes."""
    base_raw_config["discount_rules"].append(
        {
            "rule_id": "FESTIVAL_DRIVE_8",
            "name": "Festival Literacy Drive",
            "discount_type": "special_campaign",
            "calculation_type": "percentage",
            "value": "8",
            "priority": 12,
            "active": True,
            "exclusive": False,
            "min_order_amount": "500.00",
            "min_quantity": 1,
            "eligible_customer_types": ["general"],
            "eligible_categories": ["books"],
            "requires_rural_eligibility": False,
            "start_date": "2026-12-01",
            "expiry_date": "2026-12-31",
            "max_discount_amount": None,
        }
    )

    custom_path = tmp_path / "custom_rules.json"
    custom_path.write_text(json.dumps(base_raw_config), encoding="utf-8")

    engine = PricingEngine.from_config_file(custom_path)
    order = Order(
        product_id="BK-101",
        product_name="Hindi Primer Set",
        product_category="books",
        unit_price=Decimal("1000.00"),
        quantity=1,
        customer_type="general",
        rural_education_eligible=False,
        order_date=date(2026, 12, 22),
    )
    breakdown = engine.calculate(order)

    assert len(breakdown.applied_discounts) == 1
    assert breakdown.applied_discounts[0].rule_id == "FESTIVAL_DRIVE_8"
    assert breakdown.applied_discounts[0].amount == Decimal("80.00")
    assert breakdown.final_payable_amount == Decimal("920.00")


def test_float_literal_in_json_loaded_without_float_precision_loss(tmp_path: Path) -> None:
    """Numeric JSON values like 0.1 should be parsed via parse_float=str cleanly."""
    raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"), parse_float=str)
    raw["discount_rules"][0]["value"] = 10.5
    cfg_path = tmp_path / "float_safe.json"
    cfg_path.write_text(json.dumps(raw), encoding="utf-8")

    config = load_config(cfg_path)
    student_rule = next(r for r in config.discount_rules if r.rule_id == "STUDENT10")
    assert student_rule.value == Decimal("10.5")
    assert isinstance(student_rule.value, Decimal)
