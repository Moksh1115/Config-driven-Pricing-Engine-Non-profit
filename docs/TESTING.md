# Testing & Coverage Guide

## Running the Test Suite

```powershell
cd ngo-pricing-engine
.\.venv\Scripts\python.exe -m pytest -v `
  --cov=pricing_engine `
  --cov-report=term-missing `
  --cov-report=html:reports/htmlcov `
  --cov-report=xml:reports/coverage.xml `
  --junitxml=reports/junit.xml `
  --html=reports/test_report.html --self-contained-html `
  --cov-fail-under=90
```

## Actual Results (Latest Verified Run)

- **Environment:** `Windows-11-10.0.26300-SP0`, `CPython 3.14.11`, `pytest 9.2.0`, `hypothesis 6.179.0`
- **Collected & Passed:** **`102 passed, 0 failed, 1 warning in 17.68s`**
- **Core Engine Coverage (`pricing_engine`):** **`93.97%`** (1,759 statements, 106 missed — exceeds 90% target)
- **Generated Reports:** `reports/test_report.html`, `reports/htmlcov/index.html`, `reports/coverage.xml`, `reports/junit.xml`

| Module | Stmts | Miss | Cover |
|---|---:|---:|---:|
| `pricing_engine/__init__.py` | 7 | 0 | 100% |
| `pricing_engine/condition_evaluator.py` | 206 | 2 | 99% |
| `pricing_engine/config_loader.py` | 132 | 24 | 82% |
| `pricing_engine/conflict_detector.py` | 277 | 9 | 97% |
| `pricing_engine/coupons.py` | 84 | 7 | 92% |
| `pricing_engine/discounts.py` | 149 | 5 | 97% |
| `pricing_engine/engine.py` | 88 | 4 | 95% |
| `pricing_engine/exceptions.py` | 7 | 0 | 100% |
| `pricing_engine/gst.py` | 87 | 3 | 97% |
| `pricing_engine/models.py` | 192 | 0 | 100% |
| `pricing_engine/utils.py` | 164 | 9 | 95% |
| `pricing_engine/validators.py` | 366 | 43 | 88% |
| **TOTAL (`pricing_engine`)** | **1,759** | **106** | **93.97%** |

## Test Categories

- **Original Stage 1 regression tests (72 tests):** `test_config.py`, `test_coupons.py`, `test_discounts.py`, `test_engine.py`, `test_gst.py`, `test_utils.py` (100% preserved).
- **YAML, schema, conditions, groups, tiers & conflicts (15 tests):** `test_conditions_and_conflicts.py`.
- **CGST/SGST/IGST, exempt mode, coupon limits & India-locale edge cases (7 tests):** `test_advanced_gst_and_locale.py`.
- **Property-based invariants via Hypothesis (1 property test × 80 generated examples):** `test_properties.py`.
- **API integration, RBAC, versioning, rollback, concurrency & idempotency (7 tests):** `test_api_integration.py`.

## Static Analysis

- `ruff check pricing_engine app tests` → **`All checks passed!`**
- `mypy pricing_engine app` → **`Success: no issues found in 21 source files`**
