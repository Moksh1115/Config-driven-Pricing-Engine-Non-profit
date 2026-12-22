# Config-Driven Pricing Engine — Non-profit

A lightweight, deterministic, configuration-driven pricing engine built in Python for an NGO running rural education drives.

All discounts, coupons, GST slabs, category tax mappings, rounding rules, and Indian locale settings live in an external JSON file (`config/rules.json`). Administrators can add, remove, activate, deactivate, or modify pricing rules **without editing Python source code**.

---

## Table of Contents

1. [Project Overview](#project-overview)
2. [Problem Statement](#problem-statement)
3. [Features](#features)
4. [Technology Stack](#technology-stack)
5. [System Architecture](#system-architecture)
6. [Project Folder Structure](#project-folder-structure)
7. [Prerequisites](#prerequisites)
8. [Installation & Setup (Windows PowerShell)](#installation--setup-windows-powershell)
9. [Running the Application](#running-the-application)
10. [Sample Input and Output](#sample-input-and-output)
11. [Configuration File Guide (`config/rules.json`)](#configuration-file-guide-configrulesjson)
12. [How to Add a New Pricing Rule (No Code Changes)](#how-to-add-a-new-pricing-rule-no-code-changes)
13. [Discount Priority & Exclusivity Policy](#discount-priority--exclusivity-policy)
14. [Monetary Precision & Rounding Strategy](#monetary-precision--rounding-strategy)
15. [Indian Locale Support](#indian-locale-support)
16. [Automated Testing & Reports](#automated-testing--reports)
17. [Actual Test Results](#actual-test-results)
18. [How to Capture a Screenshot of the Passing Test Report](#how-to-capture-a-screenshot-of-the-passing-test-report)
19. [Known Limitations](#known-limitations)
20. [Future Improvements](#future-improvements)
21. [Git & GitHub Submission Guide](#git--github-submission-guide)

---

## Project Overview

This internship project calculates the exact final payable amount for rural education supply orders (education kits, books, stationery, solar study lamps, learning devices, and uniforms) by evaluating:

- Stacked non-exclusive discounts
- Priority-based exclusive campaign discounts
- Validated fixed and percentage coupons
- Category-based and slab-based GST rules (illustrative demo rates)
- Exact `Decimal` arithmetic rounded with `ROUND_HALF_UP`
- Indian currency (`₹`), lakh/crore grouping, `DD/MM/YYYY` dates, and `IST (UTC+05:30)` timestamps

See [docs/design_note.md](docs/design_note.md) for the complete architectural design note, algorithms, edge cases, and Mermaid flowchart.

---

## Problem Statement

When pricing rules are hardcoded inside `if/else` statements in Python, every seasonal campaign, donor discount, bulk tier update, or tax change requires a developer to edit code, re-test, and redeploy. This project solves that problem by separating **business rules** (`config/rules.json`) from **calculation logic** (`pricing_engine/`).

---

## Features

- **Zero-code rule updates:** Change discounts, coupons, or GST slabs purely in JSON.
- **Generic discount engine:** Supports `percentage`, `fixed`, `student`, `rural_education`, `bulk_purchase`, `seasonal`, and `special_campaign` rule types.
- **Sequential discount stacking:** Multiple eligible non-exclusive discounts apply sequentially to the remaining amount (e.g., ₹1,000.00 − 10% = ₹900.00 − 5% = ₹855.00).
- **Deterministic priority & exclusivity:** Lower priority number = higher priority; ties break deterministically by ascending `rule_id`.
- **Full coupon validation:** Minimum order, maximum discount cap, active flag, start/expiry dates, customer/category/rural eligibility, and compatibility with exclusive discounts.
- **Configurable GST:** Zero-rated, fixed-rate, and half-open price slabs `[min_amount, max_amount)` with strict overlap/gap validation.
- **Exact monetary arithmetic:** Strictly uses Python `Decimal` (rejects `float`) with `ROUND_HALF_UP` rounding and exact reconciliation checks.
- **Audit trail:** Prints every applied rule, skipped rule, and human-readable rejection reason.
- **Indian locale formatting:** Powered by `Babel` (`en_IN`) and Python `zoneinfo` (`Asia/Kolkata`).

---

## Technology Stack

| Technology | Purpose |
|---|---|
| Python 3.11+ | Core language, dataclasses, type hints, `decimal`, `zoneinfo` |
| JSON | External rule configuration (`config/rules.json`) |
| `Decimal` | Exact monetary calculations (no binary `float`) |
| `Babel` | Indian currency (`₹`) and lakh/crore number formatting |
| `datetime` + `zoneinfo` + `tzdata` | Date validation and `Asia/Kolkata` (`IST`) timestamps |
| `pytest` | Automated test framework |
| `pytest-cov` | Code coverage reporting |
| `pytest-html` | Self-contained HTML test report generation |
| Git & GitHub Actions | Version control and automated CI testing |
| Markdown | Design note and project documentation |

---

## System Architecture

```text
config/rules.json ──► config_loader.py ──► validators.py ──► PricingConfig
                                                                  │
examples/sample_order.json / CLI input ──► Order ─────────────────┤
                                                                  ▼
                                                             engine.py
                                               ┌──────────────────┼──────────────────┐
                                               ▼                  ▼                  ▼
                                          discounts.py       coupons.py           gst.py
                                               │                  │                  │
                                               └──────────────────┼──────────────────┘
                                                                  ▼
                                                          PricingBreakdown
                                                                  │
                                                                  ▼
                                                       utils.py (en_IN / IST)
                                                                  │
                                                                  ▼
                                                          main.py (CLI Output)
```

---

## Project Folder Structure

```text
ngo-pricing-engine/
├── config/
│   └── rules.json              # External pricing rules, coupons, GST slabs & global policy
├── pricing_engine/
│   ├── __init__.py             # Public package exports
│   ├── config_loader.py        # Safe JSON loader using parse_float=str
│   ├── coupons.py              # Coupon validation, caps & stacking compatibility
│   ├── discounts.py            # Generic rule evaluator, priority sorter & stacker
│   ├── engine.py               # Main PricingEngine orchestrator + reconciliation checks
│   ├── exceptions.py           # Custom exception hierarchy
│   ├── gst.py                  # Configurable GST slab & category tax calculator
│   ├── models.py               # Immutable Decimal-based dataclass models
│   ├── utils.py                # Decimal helpers, rounding, Babel en_IN & IST formatters
│   └── validators.py           # Full config and order validation logic
├── tests/
│   ├── __init__.py
│   ├── test_config.py          # Config loading, validation & no-code rule addition tests
│   ├── test_coupons.py         # Coupon eligibility, expiry, caps & conflict tests
│   ├── test_discounts.py       # Stacking, priority, exclusivity & boundary tests
│   ├── test_engine.py          # End-to-end integration & order validation tests
│   ├── test_gst.py             # Zero-rated, fixed, and slab boundary GST tests
│   └── test_utils.py           # Rounding, lakh/crore, currency & IST date tests
├── docs/
│   └── design_note.md          # Complete design note with Mermaid flowchart
├── examples/
│   └── sample_order.json       # Ready-to-run sample order
├── .github/
│   └── workflows/
│       └── tests.yml           # GitHub Actions CI workflow
├── main.py                     # Interactive & file-based CLI entry point
├── pytest.ini                  # Pytest configuration
├── requirements.txt            # Python package dependencies
├── .gitignore                  # Ignored files (venv, caches, generated reports)
└── README.md                   # Project documentation
```

---

## Prerequisites

- **Python 3.11 or later** installed and accessible in PowerShell (tested on Python 3.14.11)
- **Git** (optional, for version control and GitHub upload)

Check your Python version:

```powershell
python --version
```

---

## Installation & Setup (Windows PowerShell)

1. Open PowerShell and navigate into the project folder:

```powershell
cd ngo-pricing-engine
```

2. Create a virtual environment named `.venv`:

```powershell
python -m venv .venv
```

3. Activate the virtual environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

*(If PowerShell blocks script execution, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once and retry.)*

4. Upgrade `pip` and install dependencies:

```powershell
python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

## Running the Application

### Option 1: Run with the sample order JSON file

```powershell
python main.py --order examples/sample_order.json
```

### Option 2: Run interactively (enter order details in the terminal)

```powershell
python main.py
```

### Option 3: Use a custom configuration file

```powershell
python main.py --config path\to\custom_rules.json --order path\to\order.json
```

---

## Sample Input and Output

### Sample Input (`examples/sample_order.json`)

```json
{
  "product_id": "KIT-001",
  "product_name": "Rural Education Kit",
  "product_category": "education_kits",
  "unit_price": "1000.00",
  "quantity": 1,
  "customer_type": "student",
  "rural_education_eligible": true,
  "order_date": "2026-12-22",
  "coupon_code": "EDU50"
}
```

### Actual Sample Output

```text
================================================
               NGO PRICING ENGINE
================================================

Product: Rural Education Kit (KIT-001)
Category: education_kits
Customer Type: student
Rural Drive Eligible: Yes
Quantity: 1
Unit Price: ₹1,000.00
Order Date: 22/12/2026
Generated At: 22/12/2026 12:00:55 IST (UTC+05:30)

Original Amount:                       ₹1,000.00
Student Discount (10%):                 -₹100.00
Rural Discount (5%):                     -₹45.00
Coupon EDU50:                            -₹50.00

Taxable Amount:                          ₹805.00
GST (5%, SLAB_5):                         ₹40.25

------------------------------------------------
Final Payable Amount:                    ₹845.25
Total Discount Savings:                  ₹195.00
================================================

Applied Rules:
  [APPLIED]  STUDENT10 - Student Discount: -₹100.00 | Applied sequentially (priority 10).
  [APPLIED]  RURAL5 - Rural Discount: -₹45.00 | Applied sequentially (priority 20).
  [APPLIED]  EDU50 - Coupon EDU50: -₹50.00 | Applied coupon 'EDU50'.

Rejected / Skipped Rules:
  [SKIPPED]  CAMPAIGN25 - Special Donor Campaign Discount: Order subtotal ₹1,000.00 is below minimum required ₹5,000.00.
  [SKIPPED]  BULK15 - Bulk Purchase Discount: Order quantity 1 is below minimum required 20.
  [SKIPPED]  STATIONERY50 - Stationery Flat Discount: Product category 'education_kits' is not eligible (allowed: stationery).
  [SKIPPED]  WINTER100 - Winter Drive Seasonal Discount: Order subtotal ₹1,000.00 is below minimum required ₹1,500.00.
  [SKIPPED]  SUMMER_OLD - Expired Summer Campaign: Rule is inactive.

GST Note: Matched slab SLAB_5: Illustrative 5% slab for taxable amounts from ₹500.00 up to ₹999.99
Disclaimer: All GST rates and slab boundaries in this file are illustrative demonstration values only and do not represent legally applicable GST rates for educational products in India.
```

---

## Configuration File Guide (`config/rules.json`)

The configuration file has six top-level sections:

1. **`metadata`:** Human-readable title, version, description, and illustrative tax disclaimer.
2. **`global_settings`:** Currency (`INR`), locale (`en_IN`), timezone (`Asia/Kolkata`), rounding (`ROUND_HALF_UP`, 2 decimal places), stacking mode (`sequential`), `allow_coupon_with_exclusive_discount`, and `gst_on_discounted_amount`.
3. **`discount_rules`:** List of discount definitions with ID, name, type, calculation method (`percentage`/`fixed`), value, priority, active/exclusive flags, minimum amount/quantity, customer/category filters, rural eligibility flag, and optional start/expiry dates.
4. **`coupons`:** List of coupon definitions with code, description, calculation method, value, min order amount, optional `max_discount_amount`, dates, eligibility filters, and compatibility flags.
5. **`gst_slabs`:** Non-overlapping half-open price slabs `[min_amount, max_amount)` with an optional open-ended top slab (`max_amount: null`).
6. **`category_tax_mappings`:** Maps each product category to `zero_rated`, `fixed_rate`, or `slab_based`.

> **Disclaimer:** All GST rates and slab boundaries in `config/rules.json` are illustrative demonstration values only and do **not** represent legally applicable GST rates for educational products in India.

---

## How to Add a New Pricing Rule (No Code Changes)

To add a new seasonal festival discount, simply append an object to the `"discount_rules"` array in `config/rules.json`:

```json
{
  "rule_id": "FESTIVAL_DRIVE_8",
  "name": "Festival Literacy Drive",
  "discount_type": "special_campaign",
  "calculation_type": "percentage",
  "value": "8",
  "priority": 12,
  "active": true,
  "exclusive": false,
  "min_order_amount": "500.00",
  "min_quantity": 1,
  "eligible_customer_types": ["general"],
  "eligible_categories": ["books"],
  "requires_rural_eligibility": false,
  "start_date": "2026-12-01",
  "expiry_date": "2026-12-31",
  "max_discount_amount": null
}
```

Save `config/rules.json` and run `python main.py`—no Python file needs to be edited. This behavior is also verified automatically in `tests/test_config.py::test_add_new_rule_purely_via_config_without_code_change`.

---

## Discount Priority & Exclusivity Policy

- **Lower priority number = higher priority** (e.g., priority `5` runs before priority `10`).
- **Tie-breaker:** Rules with equal priority are sorted deterministically by ascending `rule_id`.
- **Eligibility first:** Every rule is checked against the original order subtotal, quantity, customer type, category, rural flag, active flag, and date range before any discount is applied.
- **Exclusive precedence:** If one or more eligible rules have `"exclusive": true`, only the single highest-priority eligible exclusive rule is applied; all other discounts are skipped with a clear explanation.
- **Non-exclusive stacking:** Otherwise, all eligible non-exclusive rules apply sequentially to the remaining balance.
- **No duplicates, no negative totals:** Duplicate rule IDs are rejected at config load and guarded at runtime. Every deduction is capped at the remaining balance so totals never drop below `₹0.00`.

To switch policies in the future (e.g., best-discount-wins or additive percentage stacking), update the selection/application helper in `pricing_engine/discounts.py` and extend `discount_stacking_mode` validation in `pricing_engine/validators.py`.

---

## Monetary Precision & Rounding Strategy

- All monetary values use Python's `decimal.Decimal` internally.
- `config_loader.py` calls `json.loads(..., parse_float=str)` so even unquoted JSON numbers never pass through binary `float`.
- `utils.to_decimal()` explicitly rejects `float` inputs.
- All deductions, tax amounts, and totals round to 2 decimal places using `ROUND_HALF_UP`.
- Negative zeros (`-0.00`) are normalized to `0.00`.
- `engine.py` runs reconciliation assertions to confirm:
  - `subtotal - total_discount_savings == taxable_amount` (when GST applies after discounts)
  - `post_discount_amount + gst_amount == final_payable_amount`

---

## Indian Locale Support

All formatting is isolated inside `pricing_engine/utils.py` and used only for presentation:

| Item | Example Output | Implementation |
|---|---|---|
| Currency | `₹1,250.50` | `babel.numbers.format_currency(..., "INR", locale="en_IN")` |
| Thousand / Lakh / Crore | `10,000` / `1,00,000` / `1,00,00,000` | `babel.numbers.format_decimal(..., locale="en_IN")` |
| Date | `22/12/2026` | `date.strftime("%d/%m/%Y")` |
| Timezone & label | `22/12/2026 12:00:55 IST (UTC+05:30)` | `zoneinfo.ZoneInfo("Asia/Kolkata")` + `tzdata` |

---

## Automated Testing & Reports

Run the basic test suite:

```powershell
python -m pytest -v
```

Run with coverage and generate the self-contained HTML test report:

```powershell
python -m pytest -v --cov=pricing_engine --cov-report=term-missing --html=reports/test_report.html --self-contained-html
```

Open the HTML report in your default browser:

```powershell
start reports/test_report.html
```

---

## Actual Test Results

Executed locally on Windows 11 with **Python 3.14.11**, **pytest 9.2.0**, **pytest-cov 7.1.0**, **pytest-html 4.2.0**:

- **Collected & Passed:** **72 passed in 2.43s** (0 failed, 0 skipped)
- **HTML Report Generated:** `reports/test_report.html`
- **Coverage Summary:**

```text
Name                              Stmts   Miss  Cover   Missing
---------------------------------------------------------------
pricing_engine\__init__.py            6      0   100%
pricing_engine\config_loader.py      25      3    88%   27, 31-32
pricing_engine\coupons.py            55     10    82%   75, 95-96, 102-103, 109, 125, 130, 153-154
pricing_engine\discounts.py          81      4    95%   50, 53, 102-103
pricing_engine\engine.py             42      3    93%   98, 102, 106
pricing_engine\exceptions.py          5      0   100%
pricing_engine\gst.py                37      3    92%   29, 61, 73
pricing_engine\models.py            130      0   100%
pricing_engine\utils.py             111     28    75%   46, 54, 59, 62-63, 65, 67, 75-76, 99, 101, 103, 116, 120, 132-133, 142-143, 150, 175, 186, 188, 194, 207-211
pricing_engine\validators.py        261     49    81%   42, 56, 62, 86, 92, 101, 105, 142, 151-152, 177, 225-226, 233, 239, 285, 320-321, 328, 334, 341, 384, 400, 405, 413, 437, 463, 475, 481-482, 490, 498-502, 517, 521, 574-575, 595-596, 601, 620-648
---------------------------------------------------------------
TOTAL                               753    100    87%
```

*(Note: Individual test files include parameterized boundary tests, producing 72 passing test cases covering all 38 required scenarios.)*

---

## How to Capture a Screenshot of the Passing Test Report

1. Run the test command with HTML report generation:
   ```powershell
   python -m pytest -v --cov=pricing_engine --cov-report=term-missing --html=reports/test_report.html --self-contained-html
   ```
2. Open the report in your browser:
   ```powershell
   start reports/test_report.html
   ```
3. Press **`Win + Shift + S`** to open the Windows Snipping Tool.
4. Capture the summary banner showing **`72 passed`** and the test results table.
5. Save the screenshot as `docs/test_report_screenshot.png` (or attach it to your internship submission portal).

---

## Known Limitations

- Calculates pricing for a single product SKU per order (no multi-item cart yet).
- Stateless execution: no database, order history, or per-user coupon redemption counter.
- Supports INR currency only.
- CLI interface only (no web dashboard or REST API).
- Illustrative GST rates only; not intended for statutory tax filing.

---

## Future Improvements

- Multi-line shopping cart support with mixed-category GST calculation.
- Optional YAML configuration loader alongside JSON.
- Coupon usage limits and campaign budget caps backed by SQLite.
- Export receipts to PDF or JSON invoice format.
- Lightweight FastAPI REST endpoint or Streamlit admin dashboard for editing rules safely.
- Add tests for the remaining error-branch lines in `validators.py`, `coupons.py`, and `utils.py` to push coverage above 95%.

---

## Git & GitHub Submission Guide

Follow these steps to initialize Git and push this project to your own GitHub repository:

### 1. Initialize Git locally

```powershell
cd ngo-pricing-engine
git init
git add .
git commit -m "docs: add design note and architecture flowchart"
```

Or use meaningful phased commits if you prefer to commit incrementally:

- `docs: add design note and system flowchart`
- `chore: set up project structure, pytest config, and CI workflow`
- `feat: add JSON pricing rules, models, config loader, and validators`
- `feat: implement discount engine, coupon validation, and GST slabs`
- `feat: integrate pricing engine, Indian locale formatting, and CLI`
- `test: add 72 automated pytest cases with coverage and HTML report`
- `docs: add comprehensive README and GitHub setup guide`

### 2. Create a new repository on GitHub

1. Log in to [GitHub](https://github.com) and click **New repository**.
2. Name it `ngo-pricing-engine` (do **not** initialize with README or `.gitignore` since they already exist locally).
3. Copy the HTTPS repository URL shown on the page (e.g., `https://github.com/<your-username>/ngo-pricing-engine.git`).

### 3. Push your project

```powershell
git branch -M main
git remote add origin https://github.com/<your-username>/ngo-pricing-engine.git
git push -u origin main
```

Once pushed, open the **Actions** tab on GitHub to confirm the automated `Run Automated Tests` workflow passes on Python 3.11, 3.12, and 3.13.
