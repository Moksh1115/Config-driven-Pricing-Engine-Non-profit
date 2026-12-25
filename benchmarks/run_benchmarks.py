"""Reproducible performance benchmark suite for the NGO Pricing Engine.

Measures:
- Cold-start configuration loading latency
- Single calculation latency
- Batch calculations (100, 1,000, 10,000 orders)
- Small (7 rules), Medium (50 rules), and Large (250 rules) configurations
- Stacked discounts & coupon validation workload
- Warm-engine vs reload-per-call comparison
- Peak Python memory allocation via ``tracemalloc``
- Latency statistics: average, median, p95, p99 (where sample size allows), throughput (ops/sec)

Usage:
    python benchmarks/run_benchmarks.py --phase baseline
    python benchmarks/run_benchmarks.py --phase improved
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import platform
import statistics
import sys
import time
import tracemalloc
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from pricing_engine.config_loader import DEFAULT_CONFIG_PATH, load_config  # noqa: E402
from pricing_engine.engine import PricingEngine  # noqa: E402
from pricing_engine.models import Order  # noqa: E402
from pricing_engine.validators import validate_config_dict  # noqa: E402


def _percentile(sorted_values: list[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    k = (len(sorted_values) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_values) - 1)
    if f == c:
        return sorted_values[f]
    return sorted_values[f] + (k - f) * (sorted_values[c] - sorted_values[f])


def _summarize_ms(samples_ns: list[int], total_s: float | None = None) -> dict[str, float | int | None]:
    samples_ms = sorted(ns / 1_000_000.0 for ns in samples_ns)
    n = len(samples_ms)
    total_sec = total_s if total_s is not None else (sum(samples_ns) / 1_000_000_000.0)
    avg_ms = statistics.fmean(samples_ms) if n else 0.0
    med_ms = statistics.median(samples_ms) if n else 0.0
    p95_ms = _percentile(samples_ms, 95.0) if n >= 20 else None
    p99_ms = _percentile(samples_ms, 99.0) if n >= 100 else None
    throughput = (n / total_sec) if total_sec > 0 else 0.0
    return {
        "count": n,
        "total_ms": round(total_sec * 1000.0, 4),
        "avg_ms": round(avg_ms, 6),
        "median_ms": round(med_ms, 6),
        "p95_ms": round(p95_ms, 6) if p95_ms is not None else None,
        "p99_ms": round(p99_ms, 6) if p99_ms is not None else None,
        "min_ms": round(samples_ms[0], 6) if n else 0.0,
        "max_ms": round(samples_ms[-1], 6) if n else 0.0,
        "throughput_ops_per_sec": round(throughput, 2),
    }


def _build_scaled_raw_config(base_raw: dict, total_rules: int) -> dict:
    raw = copy.deepcopy(base_raw)
    existing = raw["discount_rules"]
    if total_rules <= len(existing):
        raw["discount_rules"] = existing[:total_rules]
        return raw

    idx = 0
    while len(raw["discount_rules"]) < total_rules:
        idx += 1
        is_pct = (idx % 2 == 0)
        is_active = (idx % 5 != 0)
        raw["discount_rules"].append(
            {
                "rule_id": f"SYNTH_{idx:04d}",
                "name": f"Synthetic Rule {idx}",
                "discount_type": "seasonal" if idx % 3 == 0 else "percentage" if is_pct else "fixed",
                "calculation_type": "percentage" if is_pct else "fixed",
                "value": "1" if is_pct else "5.00",
                "priority": 10 + (idx % 200),
                "active": is_active,
                "exclusive": False,
                "min_order_amount": "100.00" if idx % 4 == 0 else "50000.00",
                "min_quantity": 1,
                "eligible_customer_types": ["student", "school"] if idx % 2 == 0 else ["ngo_partner"],
                "eligible_categories": ["education_kits"] if idx % 3 == 0 else [],
                "requires_rural_eligibility": (idx % 6 == 0),
                "start_date": "2026-01-01",
                "expiry_date": "2027-12-31",
                "max_discount_amount": "100.00" if is_pct else None,
            }
        )
    return raw


def _sample_order(coupon: str | None = "EDU50") -> Order:
    return Order(
        product_id="KIT-001",
        product_name="Rural Education Kit",
        product_category="education_kits",
        unit_price=Decimal("2500.00"),
        quantity=2,
        customer_type="student",
        rural_education_eligible=True,
        order_date=date(2026, 12, 22),
        coupon_code=coupon,
    )


def _bench_config_loading(config_path: Path, repetitions: int = 50, warmup: int = 5) -> dict:
    # Cold start (first load in this function)
    t0 = time.perf_counter_ns()
    _ = load_config(config_path)
    cold_ns = time.perf_counter_ns() - t0

    for _ in range(warmup):
        load_config(config_path)

    tracemalloc.start()
    samples: list[int] = []
    t_start = time.perf_counter()
    for _ in range(repetitions):
        s = time.perf_counter_ns()
        load_config(config_path)
        samples.append(time.perf_counter_ns() - s)
    total_s = time.perf_counter() - t_start
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    res = _summarize_ms(samples, total_s)
    res["cold_start_ms"] = round(cold_ns / 1_000_000.0, 4)
    res["peak_memory_kb"] = round(peak_bytes / 1024.0, 2)
    return res


def _bench_calculations(
    engine: PricingEngine,
    order: Order,
    iterations: int,
    warmup: int,
) -> dict:
    for _ in range(warmup):
        engine.calculate(order)

    tracemalloc.start()
    samples: list[int] = []
    t_start = time.perf_counter()
    for _ in range(iterations):
        s = time.perf_counter_ns()
        engine.calculate(order)
        samples.append(time.perf_counter_ns() - s)
    total_s = time.perf_counter() - t_start
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    res = _summarize_ms(samples, total_s)
    res["peak_memory_kb"] = round(peak_bytes / 1024.0, 2)
    return res


def _bench_reload_per_call(config_path: Path, order: Order, iterations: int = 100) -> dict:
    samples: list[int] = []
    t_start = time.perf_counter()
    for _ in range(iterations):
        s = time.perf_counter_ns()
        eng = PricingEngine.from_config_file(config_path)
        eng.calculate(order)
        samples.append(time.perf_counter_ns() - s)
    total_s = time.perf_counter() - t_start
    return _summarize_ms(samples, total_s)


def run_all(phase: str, config_path: Path) -> dict:
    base_raw = json.loads(config_path.read_text(encoding="utf-8"), parse_float=str)
    small_cfg = validate_config_dict(_build_scaled_raw_config(base_raw, 7))
    medium_cfg = validate_config_dict(_build_scaled_raw_config(base_raw, 50))
    large_cfg = validate_config_dict(_build_scaled_raw_config(base_raw, 250))

    small_engine = PricingEngine(small_cfg)
    medium_engine = PricingEngine(medium_cfg)
    large_engine = PricingEngine(large_cfg)

    order_with_coupon = _sample_order(coupon="EDU50")
    order_no_coupon = _sample_order(coupon=None)

    # Single calculation (measure 1 un-warmed call + check deterministic result)
    t0 = time.perf_counter_ns()
    single_breakdown = small_engine.calculate(order_with_coupon)
    single_ns = time.perf_counter_ns() - t0

    results = {
        "phase": phase,
        "timestamp_ist": datetime.now(tz=timezone.utc)
        .astimezone(ZoneInfo("Asia/Kolkata"))
        .isoformat(),
        "environment": {
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "os": platform.platform(),
            "machine": platform.machine(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
        },
        "benchmark_config": {
            "config_path": str(config_path),
            "default_rule_count": len(small_cfg.discount_rules),
            "medium_rule_count": len(medium_cfg.discount_rules),
            "large_rule_count": len(large_cfg.discount_rules),
            "coupon_count": len(small_cfg.coupons),
            "gst_slab_count": len(small_cfg.gst_slabs),
            "command": f"python benchmarks/run_benchmarks.py --phase {phase}",
            "warmup_iterations": {"batch_100": 10, "batch_1000": 50, "batch_10000": 100, "config_load": 5},
        },
        "reference_calculation_checksum": {
            "subtotal": str(single_breakdown.subtotal),
            "total_discount_savings": str(single_breakdown.total_discount_savings),
            "taxable_amount": str(single_breakdown.taxable_amount),
            "gst_amount": str(single_breakdown.gst_breakdown.gst_amount),
            "final_payable_amount": str(single_breakdown.final_payable_amount),
            "applied_rules": [d.rule_id for d in single_breakdown.applied_discounts],
            "coupon_applied": single_breakdown.coupon_result.applied if single_breakdown.coupon_result else False,
        },
        "workloads": {
            "single_calculation_cold_ms": round(single_ns / 1_000_000.0, 6),
            "config_loading_50x": _bench_config_loading(config_path, repetitions=50, warmup=5),
            "reload_per_call_100x": _bench_reload_per_call(config_path, order_with_coupon, iterations=100),
            "calc_small_7rules_100x": _bench_calculations(small_engine, order_with_coupon, 100, 10),
            "calc_small_7rules_1000x": _bench_calculations(small_engine, order_with_coupon, 1000, 50),
            "calc_small_7rules_10000x": _bench_calculations(small_engine, order_with_coupon, 10000, 100),
            "calc_small_no_coupon_1000x": _bench_calculations(small_engine, order_no_coupon, 1000, 50),
            "calc_medium_50rules_1000x": _bench_calculations(medium_engine, order_with_coupon, 1000, 50),
            "calc_large_250rules_1000x": _bench_calculations(large_engine, order_with_coupon, 1000, 50),
        },
    }
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Run NGO Pricing Engine benchmarks.")
    parser.add_argument("--phase", choices=["baseline", "improved"], default="baseline")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    args = parser.parse_args()

    out_dir = ROOT_DIR / "benchmarks" / args.phase
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / "benchmark_results.json"

    data = run_all(args.phase, args.config)
    out_json.write_text(json.dumps(data, indent=2), encoding="utf-8")

    print(f"Saved {args.phase} benchmark results to: {out_json}")
    print(json.dumps(data["workloads"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
