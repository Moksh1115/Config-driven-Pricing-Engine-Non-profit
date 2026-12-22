"""Command-line interface for the NGO Config-Driven Pricing Engine.

Supports:
1. Loading an order from a JSON file:
       python main.py --order examples/sample_order.json
2. Entering order details interactively:
       python main.py
3. Using an alternate configuration file:
       python main.py --config path/to/rules.json --order path/to/order.json
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pricing_engine.config_loader import DEFAULT_CONFIG_PATH, load_config, load_json_exact
from pricing_engine.engine import PricingEngine
from pricing_engine.exceptions import PricingEngineError
from pricing_engine.models import Order, PricingBreakdown, PricingConfig
from pricing_engine.utils import (
    current_ist_datetime,
    format_indian_currency,
    format_indian_date,
    format_indian_number,
    format_ist_timestamp,
    format_percent,
    parse_order_date,
    to_decimal,
)
from pricing_engine.validators import build_order_from_dict, validate_order

WIDTH = 48


def _format_money_line(label: str, amount_str: str, width: int = WIDTH) -> str:
    """Align a label on the left and a formatted currency string on the right."""
    spacing = max(width - len(label) - len(amount_str), 2)
    return f"{label}{' ' * spacing}{amount_str}"


def format_receipt(breakdown: PricingBreakdown) -> str:
    """Render a detailed, beginner-friendly receipt in Indian locale format."""
    cur = breakdown.currency_code
    loc = breakdown.locale
    order = breakdown.order

    def money(val) -> str:
        return format_indian_currency(val, currency_code=cur, locale=loc)

    def neg_money(val) -> str:
        return f"-{money(val)}"

    lines: list[str] = [
        "=" * WIDTH,
        "NGO PRICING ENGINE".center(WIDTH),
        "=" * WIDTH,
        "",
        f"Product: {order.product_name} ({order.product_id})",
        f"Category: {order.product_category}",
        f"Customer Type: {order.customer_type}",
        f"Rural Drive Eligible: {'Yes' if order.rural_education_eligible else 'No'}",
        f"Quantity: {format_indian_number(order.quantity, locale=loc)}",
        f"Unit Price: {money(order.unit_price)}",
        f"Order Date: {format_indian_date(order.order_date)}",
        f"Generated At: {format_ist_timestamp(current_ist_datetime(breakdown.timezone), breakdown.timezone)}",
        "",
        _format_money_line("Original Amount:", money(breakdown.subtotal)),
    ]

    for disc in breakdown.applied_discounts:
        if disc.calculation_type == "percentage":
            detail = f"{disc.name} ({format_percent(disc.configured_value)})"
        else:
            detail = f"{disc.name} (Fixed)"
        lines.append(_format_money_line(f"{detail}:", neg_money(disc.amount)))

    if breakdown.coupon_result is not None and breakdown.coupon_result.applied:
        lines.append(
            _format_money_line(
                f"Coupon {breakdown.coupon_result.coupon_code}:",
                neg_money(breakdown.coupon_result.amount),
            )
        )

    gst = breakdown.gst_breakdown
    gst_label = f"GST ({format_percent(gst.rate_percent)}):"
    if gst.slab_id:
        gst_label = f"GST ({format_percent(gst.rate_percent)}, {gst.slab_id}):"

    lines.extend(
        [
            "",
            _format_money_line("Taxable Amount:", money(breakdown.taxable_amount)),
            _format_money_line(gst_label, money(gst.gst_amount)),
            "",
            "-" * WIDTH,
            _format_money_line("Final Payable Amount:", money(breakdown.final_payable_amount)),
            _format_money_line("Total Discount Savings:", money(breakdown.total_discount_savings)),
            "=" * WIDTH,
        ]
    )

    if breakdown.coupon_result is not None and not breakdown.coupon_result.applied:
        lines.extend(
            [
                "",
                f"Coupon Notice: {breakdown.coupon_result.reason}",
            ]
        )

    applied_evals = [ev for ev in breakdown.evaluations if ev.applied]
    rejected_evals = [ev for ev in breakdown.evaluations if not ev.applied]

    lines.append("")
    lines.append("Applied Rules:")
    if applied_evals:
        for ev in applied_evals:
            lines.append(f"  [APPLIED]  {ev.rule_id} - {ev.rule_name}: -{money(ev.amount_deducted)} | {ev.reason}")
    else:
        lines.append("  (None)")

    lines.append("")
    lines.append("Rejected / Skipped Rules:")
    if rejected_evals:
        for ev in rejected_evals:
            lines.append(f"  [SKIPPED]  {ev.rule_id} - {ev.rule_name}: {ev.reason}")
    else:
        lines.append("  (None)")

    lines.extend(
        [
            "",
            f"GST Note: {gst.note}",
        ]
    )
    if breakdown.tax_disclaimer:
        lines.append(f"Disclaimer: {breakdown.tax_disclaimer}")

    return "\n".join(lines)


def _prompt_non_empty(label: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    while True:
        raw = input(f"{label}{suffix}: ").strip()
        if raw:
            return raw
        if default is not None:
            return default
        print("  Input cannot be empty. Please try again.")


def _prompt_yes_no(label: str, default: bool = True) -> bool:
    hint = "Y/n" if default else "y/N"
    while True:
        raw = input(f"{label} ({hint}): ").strip().lower()
        if not raw:
            return default
        if raw in {"y", "yes"}:
            return True
        if raw in {"n", "no"}:
            return False
        print("  Please enter 'y' or 'n'.")


def prompt_for_order(config: PricingConfig) -> Order:
    """Interactively gather order details from the terminal."""
    categories = ", ".join(sorted(config.category_tax_mappings))
    print("\nEnter Order Details (press Enter to accept defaults in brackets):")

    product_id = _prompt_non_empty("Product ID", "KIT-001")
    product_name = _prompt_non_empty("Product Name", "Rural Education Kit")
    product_category = _prompt_non_empty(f"Product Category ({categories})", "education_kits")
    unit_price_str = _prompt_non_empty("Unit Price in INR", "1000.00")
    quantity_str = _prompt_non_empty("Quantity", "1")
    customer_type = _prompt_non_empty(
        "Customer Type (e.g., student, school, ngo_partner, general)", "student"
    )
    rural_eligible = _prompt_yes_no("Eligible for rural education drive?", default=True)
    default_date = format_indian_date(current_ist_datetime(config.global_settings.timezone))
    order_date_str = _prompt_non_empty("Order Date (DD/MM/YYYY or YYYY-MM-DD)", default_date)
    coupon_raw = input("Coupon Code (optional, press Enter to skip): ").strip()
    coupon_code = coupon_raw if coupon_raw else None

    try:
        unit_price = to_decimal(unit_price_str, "unit_price")
        quantity = int(quantity_str)
        order_date = parse_order_date(order_date_str, "order_date")
    except ValueError as exc:
        raise PricingEngineError(f"Invalid input: {exc}") from exc

    raw_order = Order(
        product_id=product_id,
        product_name=product_name,
        product_category=product_category,
        unit_price=unit_price,
        quantity=quantity,
        customer_type=customer_type,
        rural_education_eligible=rural_eligible,
        order_date=order_date,
        coupon_code=coupon_code,
    )
    return validate_order(raw_order, config)


def build_parser() -> argparse.ArgumentParser:
    """Create the CLI argument parser."""
    parser = argparse.ArgumentParser(
        description="Config-Driven Pricing Engine for NGO Rural Education Drives"
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to pricing rules JSON configuration file (default: config/rules.json)",
    )
    parser.add_argument(
        "--order",
        type=Path,
        default=None,
        help="Path to an order JSON file (if omitted, runs interactive prompt)",
    )
    return parser


def _configure_windows_utf8() -> None:
    """Ensure the ₹ symbol prints cleanly in Windows PowerShell / CMD terminals."""
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    """Entry point for CLI execution."""
    _configure_windows_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        config = load_config(args.config)
        engine = PricingEngine(config)

        if args.order is not None:
            raw_order_data = load_json_exact(args.order)
            order = build_order_from_dict(raw_order_data, config)
        else:
            order = prompt_for_order(config)

        breakdown = engine.calculate(order)
        print()
        print(format_receipt(breakdown))
        return 0
    except PricingEngineError as exc:
        print(f"\n[ERROR] {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nOperation cancelled by user.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
