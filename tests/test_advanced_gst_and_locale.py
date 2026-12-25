"""Tests for CGST/SGST/IGST, exempt mode, coupon limits, locale formatting, and error branches."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from pricing_engine.config_loader import load_config
from pricing_engine.coupons import evaluate_coupon
from pricing_engine.engine import PricingEngine
from pricing_engine.exceptions import ConfigurationError, ConfigValidationError, OrderValidationError
from pricing_engine.gst import calculate_gst, select_gst_slab
from pricing_engine.models import CategoryTaxMapping, CouponRule, GlobalSettings, GstSlab, Order
from pricing_engine.utils import (
    format_indian_compact,
    format_indian_currency,
    format_indian_currency_fast,
    format_ist_timestamp,
    format_percent,
    get_rounding_mode,
    get_timezone,
    parse_iso_date,
    parse_order_date,
    round_money,
    to_decimal,
)
from pricing_engine.validators import build_order_from_dict

YAML_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "pricing_rules.yaml"


def _settings(**overrides) -> GlobalSettings:
    defaults = {
        "currency_code": "INR",
        "locale": "en_IN",
        "timezone": "Asia/Kolkata",
        "decimal_places": 2,
        "rounding_mode": "ROUND_HALF_UP",
        "discount_stacking_mode": "sequential",
        "allow_coupon_with_exclusive_discount": True,
        "gst_on_discounted_amount": True,
        "supplier_state": "MH",
    }
    defaults.update(overrides)
    return GlobalSettings(**defaults)


def test_cgst_sgst_intra_state_and_igst_inter_state_split() -> None:
    engine = PricingEngine.from_config_file(YAML_CONFIG_PATH)
    # Intra-state MH -> MH on solar_lamps (5%) -> CGST 2.5% + SGST 2.5%
    intra = Order(
        product_id="SL-1", product_name="Lamp", product_category="solar_lamps",
        unit_price=Decimal("100.01"), quantity=1, customer_type="general",
        rural_education_eligible=False, order_date=date(2026, 12, 22), place_of_supply="MH",
    )
    bd_intra = engine.calculate(intra)
    assert bd_intra.gst_breakdown.supply_type == "intra_state"
    assert bd_intra.gst_breakdown.cgst_amount is not None
    assert bd_intra.gst_breakdown.sgst_amount is not None
    assert bd_intra.gst_breakdown.cgst_amount + bd_intra.gst_breakdown.sgst_amount == bd_intra.gst_breakdown.gst_amount

    # Inter-state MH -> KA -> IGST 5%
    inter = Order(
        product_id="SL-1", product_name="Lamp", product_category="solar_lamps",
        unit_price=Decimal("1000.00"), quantity=1, customer_type="general",
        rural_education_eligible=False, order_date=date(2026, 12, 22), place_of_supply="KA",
    )
    bd_inter = engine.calculate(inter)
    assert bd_inter.gst_breakdown.supply_type == "inter_state"
    assert bd_inter.gst_breakdown.igst_amount == bd_inter.gst_breakdown.gst_amount
    assert bd_inter.gst_breakdown.cgst_amount is None


def test_exempt_category_and_tax_exempt_order_distinct_from_zero_rated() -> None:
    engine = PricingEngine.from_config_file(YAML_CONFIG_PATH)
    donated = Order(
        product_id="D-1", product_name="Donated Kit", product_category="donated_kits",
        unit_price=Decimal("1000.00"), quantity=1, customer_type="general",
        rural_education_eligible=False, order_date=date(2026, 12, 22),
    )
    bd = engine.calculate(donated)
    assert bd.gst_breakdown.tax_mode == "exempt"
    assert bd.gst_breakdown.tax_exempt is True
    assert bd.gst_breakdown.gst_amount == Decimal("0.00")

    exempt_order = Order(
        product_id="ST-1", product_name="Stationery", product_category="stationery",
        unit_price=Decimal("1000.00"), quantity=1, customer_type="general",
        rural_education_eligible=False, order_date=date(2026, 12, 22), tax_exempt=True,
    )
    bd2 = engine.calculate(exempt_order)
    assert bd2.gst_breakdown.tax_exempt is True
    assert bd2.gst_breakdown.gst_amount == Decimal("0.00")


def test_gst_effective_date_selection_and_missing_slab_error() -> None:
    slabs = (
        GstSlab("S1", Decimal("0"), None, Decimal("5"), "Old slab", date(2025, 1, 1), date(2025, 12, 31)),
        GstSlab("S2", Decimal("0"), None, Decimal("12"), "New slab", date(2026, 1, 1), None),
    )
    assert select_gst_slab(Decimal("100"), slabs, effective_date=date(2025, 6, 1)).slab_id == "S1"
    assert select_gst_slab(Decimal("100"), slabs, effective_date=date(2026, 6, 1)).slab_id == "S2"
    with pytest.raises(Exception, match="No configured GST slab"):
        select_gst_slab(Decimal("100"), slabs, effective_date=date(2024, 1, 1))

    bad_map = {"x": CategoryTaxMapping("x", "fixed_rate", None, "Missing rate")}
    with pytest.raises(Exception, match="missing fixed_rate_percent"):
        calculate_gst("x", Decimal("100"), bad_map, (), _settings())


def test_coupon_future_region_campaign_usage_limits_and_non_stackable() -> None:
    settings = _settings()
    catalog = {
        "FUTURE": CouponRule(
            coupon_code="FUTURE", description="Future", calculation_type="fixed", value=Decimal("50"),
            min_order_amount=Decimal("0"), max_discount_amount=None,
            start_date=date(2027, 1, 1), expiry_date=date(2027, 12, 31),
            active=True, eligible_customer_types=(), eligible_categories=(),
            requires_rural_eligibility=False, stackable_with_discounts=True,
        ),
        "LIMITED": CouponRule(
            coupon_code="LIMITED", description="Limited", calculation_type="fixed", value=Decimal("50"),
            min_order_amount=Decimal("0"), max_discount_amount=None,
            start_date=None, expiry_date=None, active=True,
            eligible_customer_types=("student",), eligible_categories=("education_kits",),
            requires_rural_eligibility=True, stackable_with_discounts=False,
            eligible_regions=("rural_odisha",), campaign_id="winter_2026",
            max_uses=10, max_uses_per_user=1,
        ),
    }
    o_base = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", True, date(2026, 12, 22), "FUTURE")
    res, _ = evaluate_coupon(o_base, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "01/01/2027" in res.reason

    o_cust = Order("P", "Kit", "education_kits", Decimal("500"), 1, "general", True, date(2026, 12, 22), "LIMITED")
    res, _ = evaluate_coupon(o_cust, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "Customer type" in res.reason

    o_cat = Order("P", "Kit", "books", Decimal("500"), 1, "student", True, date(2026, 12, 22), "LIMITED")
    res, _ = evaluate_coupon(o_cat, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "Product category" in res.reason

    o_reg = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", True, date(2026, 12, 22), "LIMITED", region="urban")
    res, _ = evaluate_coupon(o_reg, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "Region" in res.reason

    o_camp = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", True, date(2026, 12, 22), "LIMITED", region="rural_odisha", campaign_id="other")
    res, _ = evaluate_coupon(o_camp, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "campaign" in res.reason

    o_rural = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", False, date(2026, 12, 22), "LIMITED", region="rural_odisha", campaign_id="winter_2026")
    res, _ = evaluate_coupon(o_rural, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "rural" in res.reason

    o_max = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", True, date(2026, 12, 22), "LIMITED", region="rural_odisha", campaign_id="winter_2026", coupon_usage_count=10)
    res, _ = evaluate_coupon(o_max, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "total usage limit" in res.reason

    o_user = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", True, date(2026, 12, 22), "LIMITED", region="rural_odisha", campaign_id="winter_2026", user_coupon_usage_count=1)
    res, _ = evaluate_coupon(o_user, Decimal("500"), Decimal("500"), catalog, settings, False, False)
    assert res and not res.applied and "Per-user usage limit" in res.reason

    o_ok = Order("P", "Kit", "education_kits", Decimal("500"), 1, "student", True, date(2026, 12, 22), "LIMITED", region="rural_odisha", campaign_id="winter_2026")
    res, _ = evaluate_coupon(o_ok, Decimal("500"), Decimal("500"), catalog, settings, True, False)
    assert res and not res.applied and "cannot be combined" in res.reason

    res_zero, _ = evaluate_coupon(o_ok, Decimal("500"), Decimal("0.00"), catalog, settings, False, False)
    assert res_zero and not res_zero.applied and "already" in res_zero.reason


def test_compact_lakh_crore_and_fast_currency_parity() -> None:
    assert format_indian_compact(99999) == "99,999"
    assert format_indian_compact(150000) == "1.5 lakh"
    assert format_indian_compact(25000000) == "2.5 crore"
    assert format_indian_compact(Decimal("-125000")) == "-1.25 lakh"

    for amt in ("0", "50", "999.99", "1000.00", "125000.50", "1000000.00", "10000000.00", "-450.25"):
        dec = Decimal(amt)
        assert format_indian_currency_fast(dec) == format_indian_currency(dec)

    assert format_percent(Decimal("10.00")) == "10%"
    assert format_percent(Decimal("2.50")) == "2.5%"


def test_utils_edge_cases_and_date_rollover() -> None:
    # UTC 20:30 on 25/12/2026 rolls over to 02:00 on 26/12/2026 in IST (+05:30)
    utc_dt = datetime(2026, 12, 25, 20, 30, 0, tzinfo=timezone.utc)
    ist_str = format_ist_timestamp(utc_dt)
    assert ist_str.startswith("26/12/2026 02:00:00")
    assert "UTC+05:30" in ist_str

    # Naive datetime interpreted explicitly as UTC rolls over too
    naive_utc = datetime(2026, 12, 25, 20, 30, 0)
    assert format_ist_timestamp(naive_utc, naive_timezone="UTC").startswith("26/12/2026 02:00:00")
    assert format_ist_timestamp(naive_utc).startswith("25/12/2026 20:30:00")

    with pytest.raises(ValueError, match="boolean"):
        to_decimal(True)
    with pytest.raises(ValueError, match="finite"):
        to_decimal(Decimal("NaN"))
    with pytest.raises(ValueError, match="empty"):
        to_decimal("   ")
    with pytest.raises(ValueError, match="not a valid decimal"):
        to_decimal("abc")
    with pytest.raises(ValueError, match="finite"):
        to_decimal("Infinity")
    with pytest.raises(ValueError, match="got list"):
        to_decimal([])
    with pytest.raises(ConfigValidationError, match="Unsupported rounding_mode"):
        get_rounding_mode("BAD_MODE")
    with pytest.raises(ConfigValidationError, match="Unknown timezone"):
        get_timezone("Mars/Olympus_Mons")
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        parse_iso_date("")
    with pytest.raises(ValueError, match="DD/MM/YYYY"):
        parse_order_date("not-a-date")
    assert parse_iso_date(datetime(2026, 12, 25, 10, 0)) == date(2026, 12, 25)
    assert parse_order_date(datetime(2026, 12, 25, 10, 0)) == date(2026, 12, 25)
    assert round_money(Decimal("10.125"), decimal_places=2, rounding_mode="ROUND_HALF_EVEN") == Decimal("10.12")


def test_build_order_from_dict_errors_and_directory_config_error(tmp_path: Path) -> None:
    cfg = load_config()
    with pytest.raises(OrderValidationError, match="JSON object"):
        build_order_from_dict(["bad"], cfg)
    with pytest.raises(OrderValidationError, match="Missing required order field"):
        build_order_from_dict({"product_id": "X"}, cfg)
    with pytest.raises(ConfigurationError, match="not a file"):
        load_config(tmp_path)
