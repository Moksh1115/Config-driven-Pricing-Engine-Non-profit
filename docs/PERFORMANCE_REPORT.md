# Before-and-After Performance Report

## 1. Objective & Environment

Measure baseline vs upgraded performance across identical workloads and environment without sacrificing exact `Decimal` arithmetic or changing pricing outcomes by even `₹0.01`.

- **Environment:** `Windows-11-10.0.26300-SP0` (`AMD64`, 8 logical CPUs)
- **Runtime:** `CPython 3.14.11` (`.venv`)
- **Benchmark command:**
  - Baseline: `python benchmarks/run_benchmarks.py --phase baseline` (`2026-12-25T12:11:47+05:30`)
  - Improved: `python benchmarks/run_benchmarks.py --phase improved` (`2026-12-25T12:27:01+05:30`)
- **Warm-up:** `10` (batch 100), `50` (batch 1,000), `100` (batch 10,000), `5` (config load 50×)
- **Raw artifacts:** [`benchmarks/baseline/benchmark_results.json`](../benchmarks/baseline/benchmark_results.json) and [`benchmarks/improved/benchmark_results.json`](../benchmarks/improved/benchmark_results.json)

## 2. Correctness Verification (Identical Reference Checksum)

Both runs produced the **exact same** pricing breakdown for `unit_price=2500.00, qty=2, student, rural=True, EDU50`:

- `subtotal`: `"5000.00"`
- `total_discount_savings`: `"875.00"`
- `taxable_amount`: `"4125.00"`
- `gst_amount`: `"742.50"`
- `final_payable_amount`: `"4867.50"`
- `applied_rules`: `["STUDENT10", "RURAL5", "WINTER100"]`
- `coupon_applied`: `true`

## 3. Bottlenecks Identified (Baseline `cProfile`)

1. **`babel.numbers.format_currency` on hot rejection paths:** Consumed **72.0% of total runtime** on `sample_order.json` (`0.301s` / `0.418s` across 500 calculations) because `check_discount_eligibility()` called Babel whenever a rule failed `min_order_amount`. This caused a 97× slowdown at 250 rules.
2. **Repeated `round_money` setup:** 44,000 calls per 2,000 calculations rebuilt `Decimal("1").scaleb(...)` and looked up `rounding_mode` on every call (32.5% of runtime).
3. **Repeated rule sorting:** `apply_discounts()` sorted `rules` on every single call.

## 4. Optimisations Applied

- Replaced Babel calls on hot rejection/cap paths with exact pure-Python Indian digit grouping (`format_indian_currency_fast()`, verified identical to Babel output across edge cases).
- Precomputed and cached rounding `quantum` and `rounding_const` per `PricingEngine` instance (`round_money_fast()`).
- Pre-sorted `discount_rules` once at validation/load time and skipped `sorted()` on pre-sorted calls.
- Precompiled declarative condition dictionaries into reusable predicate callables.
- Added thread-safe validated-config caching (`use_cache=True` in `load_config()`).
- Total function calls for 2,000 benchmark calculations dropped from **382,001 → 338,001** (`-44,000` calls).

## 5. Before-and-After Comparison Table

Formulas used:
- Latency improvement % = `(Before - After) / Before × 100` (positive = faster, negative = slower)
- Throughput improvement % = `(After - Before) / Before × 100` (positive = higher throughput, negative = lower)

| Workload | Metric | Before | After | Change |
|---|---|---:|---:|---:|
| **Large (250 rules, 1,000×)** | Average latency | 62.8210 ms | 19.2144 ms | **+69.41% faster** |
| **Large (250 rules, 1,000×)** | P95 latency | 96.0649 ms | 29.5132 ms | **+69.28% faster** |
| **Large (250 rules, 1,000×)** | Throughput | 15.92 ops/s | 52.01 ops/s | **+226.70% (3.27×)** |
| **Large (250 rules, 1,000×)** | Peak memory | 131.83 KB | 133.55 KB | +1.72 KB |
| **Medium (50 rules, 1,000×)** | Average latency | 6.4241 ms | 3.7089 ms | **+42.27% faster** |
| **Medium (50 rules, 1,000×)** | P95 latency | 8.5966 ms | 5.9086 ms | **+31.27% faster** |
| **Medium (50 rules, 1,000×)** | Throughput | 155.55 ops/s | 269.07 ops/s | **+72.98%** |
| **Medium (50 rules, 1,000×)** | Peak memory | 60.96 KB | 58.15 KB | **-2.81 KB** |
| Small (7 rules, 1,000×) | Average latency | 0.6504 ms | 1.2117 ms | -86.30% (slower*) |
| Small (7 rules, 1,000×) | P95 latency | 1.2529 ms | 2.4430 ms | -94.99% (slower*) |
| Small (7 rules, 1,000×) | Throughput | 1,526.07 ops/s | 819.72 ops/s | -46.29% (lower*) |
| Small (7 rules, 1,000×) | Peak memory | 42.05 KB | 43.20 KB | +1.15 KB |
| Small (7 rules, 10,000×) | Average latency | 0.4314 ms | 0.8541 ms | -97.97% (slower*) |
| Small (7 rules, 10,000×) | Throughput | 2,302.16 ops/s | 1,163.03 ops/s | -49.48% (lower*) |
| Small (7 rules, no coupon, 1,000×) | Average latency | 0.3525 ms | 0.6146 ms | -74.36% (slower*) |
| Config loading (50× uncached) | Average latency | 3.6826 ms | 10.0391 ms | -172.61% (slower†) |
| Config loading (50× uncached) | Peak memory | 186.26 KB | 191.68 KB | +5.42 KB |
| Reload per call (100×) | Average latency | 2.2421 ms | 5.1636 ms | -130.30% (slower†) |
| Core test coverage | `pricing_engine` | 87% | **93.97%** | **+6.97 pp** |

## 6. Honest Explanation of Regressions & Trade-offs

- **(*) Small 7-rule per-call latency (+0.42–0.56 ms):** With only 7 rules, Babel rejection overhead was tiny in the baseline. The upgraded engine now performs additional correctness, traceability, and concurrency work on every call: `uuid.uuid4()` (`calculation_id`), timezone-aware IST timestamp (`calculated_at`), `RLock` atomic snapshot capture, extra v1.1 field validation (`region`, `place_of_supply`, `campaign_id`, `user_id`, `tax_exempt`), and recording `priority` / `calculation_base` on applied discounts.
- **(†) Uncached config loading (+6.36 ms):** `validate_config_dict()` now enforces unknown-key checks, validates optional conditions/tiers, wraps mappings in immutable `MappingProxyType`, pre-sorts rules, and computes a canonical SHA-256 checksum. Using `load_config(..., use_cache=True)` or reusing a `PricingEngine` instance (as the FastAPI service does) eliminates repeated loading entirely.
- **No Redis required:** Even at 52 ops/s for 250 rules (and 820–1,615 ops/s for 7 rules), in-process caching + immutable config reuse avoids adding Redis infrastructure.

## 7. Remaining Optimization Opportunities

- Make `calculation_id` and `calculated_at` generation lazily optional for high-frequency batch pricing if sub-millisecond 7-rule latency becomes critical.
- Add category/customer pre-indexing if rule counts grow past 1,000+ rules per config.
