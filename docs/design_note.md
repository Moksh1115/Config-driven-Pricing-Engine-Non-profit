# Design Note: Config-Driven Pricing Engine — Non-profit

**Project:** NGO Rural Education Drive Pricing Engine (`ngo-pricing-engine`)  
**Author:** Internship Engineering Submission  
**Version:** 1.0.0  
**Date:** 22/12/2026 (IST, UTC+05:30)  
**Locale:** `en_IN` | **Currency:** INR (`₹`) | **Timezone:** `Asia/Kolkata`

---

## 1. Project Overview and Objectives

An NGO running rural education drives distributes kits, textbooks, solar study lamps, stationery, and digital learning tablets to students, schools, and community centers. Pricing changes frequently as donors sponsor special campaigns, bulk purchase tiers evolve, seasonal drives start and expire, and tax categories change.

Historically, hardcoding pricing rules inside Python `if/else` blocks forces developers to edit source code and redeploy the application whenever an administrator wants to change a discount percentage, launch a coupon, or adjust a GST slab.

**Core objective:** Build a lightweight, deterministic, **configuration-driven pricing engine** in Python that calculates the final payable amount for an order by reading all discounts, coupons, GST slabs, category tax mappings, and global policies from an external JSON configuration file (`config/rules.json`).

**Key principle:** Administrators can add, remove, activate, deactivate, or modify pricing rules purely by editing `config/rules.json`—without touching any Python source code—provided the rules use supported rule types and condition fields.

---

## 2. Functional Requirements

| ID | Requirement | Description |
|---|---|---|
| FR-01 | Order Input & Subtotal | Accept product ID, name, category, unit price, quantity, customer type, rural education eligibility flag, order date, and optional coupon code. Automatically compute `subtotal = unit_price × quantity`. |
| FR-02 | Config-Driven Discounts | Evaluate generic discount rules loaded from JSON supporting `percentage` and `fixed` calculation methods across semantic types (`percentage`, `fixed`, `student`, `rural_education`, `bulk_purchase`, `seasonal`, `special_campaign`). |
| FR-03 | Discount Stacking | Apply multiple eligible non-exclusive discounts sequentially to the remaining balance. |
| FR-04 | Priority & Exclusivity | Sort eligible rules deterministically by `(priority ASC, rule_id ASC)`. If any eligible rule is exclusive, select only the highest-priority exclusive rule. |
| FR-05 | Coupon Engine | Support fixed and percentage coupons with minimum order value, maximum discount cap, active/expiry checks, customer/category eligibility, and exclusive-discount compatibility. Return explicit rejection reasons. |
| FR-06 | GST Calculation | Apply configurable category-based GST rates and price-based slabs (including zero-rated categories). Validate slabs for overlaps or invalid bounds. Provide a separate GST breakdown. |
| FR-07 | Exact Monetary Arithmetic | Perform all internal calculations using Python's `Decimal` parsed from strings/exact representations. Never use `float`. Round consistently using `ROUND_HALF_UP` to 2 decimal places. |
| FR-08 | Indian Locale Display | Format currency (`₹1,00,000.50`), numbers (Indian lakh/crore grouping), dates (`DD/MM/YYYY`), and timestamps (`IST (UTC+05:30)`) using `Babel` and `zoneinfo` strictly at the presentation layer. |
| FR-09 | CLI Presentation | Provide a command-line interface accepting either interactive input or a JSON order file, displaying a clear itemized breakdown plus applied rules, rejected rules, and rejection reasons. |
| FR-10 | Configuration Validation | Validate JSON schema, types, ranges, dates, uniqueness, and GST slab integrity before calculating any order. Fail loudly with specific custom exceptions. |

---

## 3. Non-Functional Requirements

- **Maintainability:** Modular architecture adhering to Single Responsibility Principle (SRP), PEP 8, type hints, and clear docstrings.
- **Determinism:** Given identical `rules.json` and `Order` input, the engine must always produce the exact same numeric breakdown and rule evaluation order.
- **Zero External Infrastructure:** No database, web server, external API, or heavy framework required.
- **Safety Against Invalid Data:** Strict input and configuration validation with domain-specific exceptions; no silent fallbacks or negative payable amounts.
- **Testability:** Pure business logic functions separated from CLI I/O, enabling fast automated tests with `pytest`, `pytest-cov`, and `pytest-html`.
- **Auditability:** Every evaluated discount rule and coupon records whether it was applied or rejected, along with a human-readable reason.

---

## 4. System Architecture

The application follows a clean layered pipeline:

1. **Configuration Layer (`config/rules.json`, `config_loader.py`, `validators.py`):** Reads JSON safely, checks required keys and invariants, and converts raw JSON into immutable typed dataclass models (`PricingConfig`, `DiscountRule`, `CouponRule`, `GstSlab`, `CategoryTaxMapping`, `GlobalSettings`).
2. **Domain Model Layer (`models.py`, `exceptions.py`):** Defines exact `Decimal`-based dataclasses for inputs (`Order`), intermediate decisions (`RuleEvaluation`, `AppliedDiscount`, `CouponResult`, `GstBreakdown`), and final results (`PricingBreakdown`).
3. **Rule Engine Layer (`discounts.py`, `coupons.py`, `gst.py`):** Independent, pure calculators with no CLI or formatting code.
4. **Orchestration Layer (`engine.py`):** Coordinates subtotal → discounts → coupon → taxable amount → GST → final reconciliation.
5. **Presentation Layer (`utils.py`, `main.py`):** Formats numbers/currency/dates for Indian locale using `Babel` and `zoneinfo` and prints the receipt-style CLI report.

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

## 5. Data Models

All monetary fields use `decimal.Decimal`. Dates use `datetime.date` (calendar rules) and `datetime.datetime` (timezone-aware timestamps in `Asia/Kolkata`).

### Input Models
- **`Order`:** `product_id`, `product_name`, `product_category`, `unit_price: Decimal`, `quantity: int`, `customer_type: str`, `rural_education_eligible: bool`, `order_date: date`, `coupon_code: str | None = None`.

### Configuration Models
- **`GlobalSettings`:** `currency_code` (`"INR"`), `locale` (`"en_IN"`), `timezone` (`"Asia/Kolkata"`), `decimal_places` (`2`), `rounding_mode` (`"ROUND_HALF_UP"`), `allow_coupon_with_exclusive_discount` (`bool`), `discount_stacking_mode` (`"sequential"`), `gst_on_discounted_amount` (`bool`).
- **`DiscountRule`:** `rule_id`, `name`, `discount_type`, `calculation_type` (`"percentage"` or `"fixed"`), `value: Decimal`, `priority: int`, `active: bool`, `exclusive: bool`, `min_order_amount: Decimal`, `min_quantity: int`, `eligible_customer_types: tuple[str, ...]`, `eligible_categories: tuple[str, ...]`, `requires_rural_eligibility: bool`, `start_date: date | None`, `expiry_date: date | None`, `max_discount_amount: Decimal | None`.
- **`CouponRule`:** `coupon_code`, `description`, `calculation_type` (`"percentage"` or `"fixed"`), `value: Decimal`, `min_order_amount: Decimal`, `max_discount_amount: Decimal | None`, `start_date: date | None`, `expiry_date: date | None`, `active: bool`, `eligible_customer_types: tuple[str, ...]`, `eligible_categories: tuple[str, ...]`, `requires_rural_eligibility: bool`, `stackable_with_discounts: bool`, `stackable_with_exclusive: bool | None`.
- **`GstSlab`:** `slab_id`, `min_amount: Decimal`, `max_amount: Decimal | None`, `rate_percent: Decimal`, `description: str`.
- **`CategoryTaxMapping`:** `category: str`, `tax_mode: str` (`"zero_rated"`, `"fixed_rate"`, or `"slab_based"`), `fixed_rate_percent: Decimal | None`, `description: str`.
- **`PricingConfig`:** Root container holding settings, discount rules, coupons, GST slabs, category mappings, and source version metadata.

### Output Models
- **`RuleEvaluation`:** `rule_id`, `rule_name`, `rule_kind` (`"discount"` or `"coupon"`), `applied: bool`, `reason: str`, `amount_deducted: Decimal`.
- **`AppliedDiscount`:** `rule_id`, `name`, `discount_type`, `calculation_type`, `configured_value: Decimal`, `amount: Decimal`, `remaining_after: Decimal`, `exclusive: bool`.
- **`CouponResult`:** `coupon_code`, `applied: bool`, `amount: Decimal`, `reason: str`, `calculation_type: str | None`, `configured_value: Decimal | None`.
- **`GstBreakdown`:** `category`, `tax_mode`, `slab_id: str | None`, `rate_percent: Decimal`, `taxable_amount: Decimal`, `gst_amount: Decimal`, `note: str`.
- **`PricingBreakdown`:** Complete immutable receipt containing original subtotal, applied discounts list, coupon result, taxable amount, GST breakdown, total discount savings, final payable amount, and full `evaluations` audit log.

---

## 6. Pricing Calculation Algorithm

1. **Load & Validate Configuration:** Parse `config/rules.json` using `json.loads(..., parse_float=str)` so no numeric token is ever converted to binary `float`. Validate structure, ranges, dates, uniqueness, and GST slabs.
2. **Validate Order:** Verify non-empty identifiers, non-negative `unit_price`, strictly positive integer `quantity`, known `product_category` in `config.category_tax_mappings`, and valid `order_date`.
3. **Compute Subtotal:**
   $$\text{subtotal} = \text{round}_2(\text{unit\_price} \times \text{quantity})$$
4. **Evaluate & Apply Discounts:**
   - Check eligibility of every configured discount rule against the **original order subtotal**, quantity, customer type, category, rural flag, active flag, and date window.
   - Apply priority and exclusivity policy to select the winning rules.
   - Deduct sequentially from `remaining_amount`, rounding each discount deduction to 2 decimal places (`ROUND_HALF_UP`) and capping at `remaining_amount` so balance never drops below `0.00`.
5. **Validate & Apply Coupon (if provided):**
   - Look up coupon case-insensitively (normalized uppercase).
   - Verify active status, date window, minimum order requirement, customer/category/rural eligibility, and compatibility with applied discounts/exclusive discount.
   - Calculate coupon discount on `remaining_amount` (after discounts), cap at `max_discount_amount` (if configured), and cap at `remaining_amount` so balance never drops below `0.00`.
6. **Compute Taxable Amount:**
   $$\text{taxable\_amount} = \max\left(0.00,\ \text{subtotal} - \text{total\_discount\_savings}\right)$$
   *(If `gst_on_discounted_amount` were configured `false`, GST would be computed on `subtotal` instead.)*
7. **Select GST Rate & Compute GST:**
   - Look up the order's `product_category` tax mapping.
   - Compute `gst_amount = round_2(taxable_amount × rate_percent / 100)`.
8. **Compute Final Payable & Reconcile:**
   $$\text{final\_payable} = \text{round}_2(\text{taxable\_amount} + \text{gst\_amount})$$
   Verify reconciliation invariant: `subtotal - total_discount_savings == taxable_amount` and `taxable_amount + gst_amount == final_payable` (assuming `gst_on_discounted_amount = True`).

---

## 7. Rule Priority Algorithm

Each discount rule defines an integer `priority` (lower number = higher priority, e.g., `1` beats `10`).

Sorting key:
```python
sort_key = (rule.priority, rule.rule_id)
```

- Because `rule_id` is guaranteed unique during configuration validation, this tie-breaker makes ordering **strictly total and deterministic**.
- Changing the order of rules inside `config/rules.json` never alters the calculation outcome.

---

## 8. Discount Stacking and Exclusivity Logic

### Documented Policy (Assumption)
1. **Eligibility First:** Evaluate every rule in `config.discount_rules` independently against the order's original attributes (original subtotal, quantity, customer type, category, rural flag, active flag, start/expiry dates). Record a clear rejection reason for every ineligible rule.
2. **Deduplication Guard:** Track seen `rule_id` values so the same rule can never be applied twice.
3. **Exclusive Rule Check:**
   - If one or more eligible rules have `exclusive: true`, select **only** the single highest-priority eligible exclusive rule (sorted by `(priority, rule_id)`).
   - Mark all other eligible rules (both exclusive and non-exclusive) as **rejected** with a clear reason naming the winning exclusive rule.
4. **Non-Exclusive Stacking:**
   - If no eligible rule is exclusive, apply **all** eligible non-exclusive rules sequentially in `(priority, rule_id)` order.
   - Each percentage discount applies to the **remaining amount** after prior discounts (compound/sequential stacking), never simply summing percentages.
     - Example: ₹1,000.00 − 10% (₹100.00) = ₹900.00 → − 5% (₹45.00) = ₹855.00.
   - Fixed discounts subtract their flat value from the remaining amount.
   - If `remaining_amount` reaches `₹0.00`, subsequent rules are capped at `₹0.00` (or recorded as rejected with reason "Remaining amount is already ₹0.00").
   - Final discounted balance is guaranteed `>= ₹0.00`.

### How to Change This Policy Later
If the NGO later decides to allow a *best-discount-wins* policy (pick whichever single rule gives the largest ₹ savings) or *additive percentage stacking* (sum percentages against original subtotal), only the selection/application helper in `pricing_engine/discounts.py` and the `discount_stacking_mode` setting in `config/rules.json` need to be updated.

---

## 9. Coupon Validation Algorithm

When `order.coupon_code` is provided (non-empty after stripping whitespace):

1. Normalize code to uppercase.
2. **Existence check:** Must exist in `config.coupons`.
3. **Active check:** `coupon.active` must be `True`.
4. **Date window check:** `order.order_date` must satisfy `start_date <= order_date <= expiry_date` (when dates are defined).
5. **Minimum order check:** Original `subtotal >= coupon.min_order_amount` *(assumption documented below; see Section 15)*.
6. **Customer eligibility check:** If `eligible_customer_types` is non-empty, `order.customer_type` must be listed (case-insensitive).
7. **Category eligibility check:** If `eligible_categories` is non-empty, `order.product_category` must be listed (case-insensitive).
8. **Rural education eligibility check:** If `requires_rural_eligibility` is `True`, `order.rural_education_eligible` must be `True`.
9. **Discount stacking compatibility:**
   - If an exclusive discount was applied: allow coupon only if `global_settings.allow_coupon_with_exclusive_discount` is `True` **AND** (when explicitly specified on the coupon) `coupon.stackable_with_exclusive` is not `False`.
   - If any non-exclusive discount was applied and `coupon.stackable_with_discounts` is `False`: reject coupon.
10. **Remaining balance check:** If `remaining_amount == 0`, reject coupon because no amount remains to discount.
11. **Compute & Cap:**
    - `fixed`: raw discount = `coupon.value`.
    - `percentage`: raw discount = `round_2(remaining_amount × coupon.value / 100)`.
    - If `max_discount_amount` is set, cap at `max_discount_amount`.
    - Cap final coupon deduction at `remaining_amount` so balance never becomes negative.

If any step fails, return a `CouponResult(applied=False, amount=Decimal("0.00"), reason="...")` instead of crashing the entire pricing flow—while keeping the order calculation valid.

---

## 10. GST Slab Selection

**Important disclaimer:** All GST rates and slab boundaries in `config/rules.json` are **illustrative demonstration values only** and do **not** represent legally applicable GST rates for educational goods in India.

Each product category maps to one of three configurable tax modes:
1. **`zero_rated`:** Always `0.00%` (e.g., core donated learning materials in demo config).
2. **`fixed_rate`:** Always applies `fixed_rate_percent` defined in config.
3. **`slab_based`:** Selects the matching slab from `config.gst_slabs` based on the **taxable amount** using inclusive lower bound and exclusive upper bound (or inclusive if `max_amount` is `None`):
   - `min_amount <= taxable_amount < max_amount` (when `max_amount` is set)
   - `min_amount <= taxable_amount` (when `max_amount` is `None`, representing the open-ended top slab)

Using half-open intervals `[min, max)` prevents double-matching at exact boundaries like `₹500.00` or `₹1,000.00`:
- Slab 1: `[0.00, 500.00)` → `0%`
- Slab 2: `[500.00, 1000.00)` → `5%`
- Slab 3: `[1000.00, 2500.00)` → `12%`
- Slab 4: `[2500.00, ∞)` → `18%`

**Validation rules enforced at load time:**
- Slabs must have `min_amount >= 0`.
- If `max_amount` is present, `max_amount > min_amount`.
- Rates must satisfy `0 <= rate_percent <= 100`.
- When sorted by `min_amount`, adjacent slabs must satisfy `next.min_amount >= prev.max_amount` (no overlaps) and an open-ended slab (`max_amount = None`) can only be the last slab.
- If `slab_based` categories exist, there must be at least one GST slab covering amounts starting from `0.00`.

---

## 11. Monetary Precision and Rounding Strategy

- **No Floats Anywhere:** `json.load` / `json.loads` is called with `parse_float=str` and `parse_int=int` (numeric monetary fields are also stored as JSON strings in `config/rules.json`, e.g., `"1000.00"`, `"10"`, `"5"`).
- **Decimal Conversion Helper:** `to_decimal(value)` accepts `Decimal`, `str`, or `int` and raises a validation error if a `float` is passed directly—preventing accidental binary floating-point inaccuracy (such as `0.1 + 0.2 = 0.30000000000000004`).
- **Rounding Policy:** Quantize to `Decimal("0.01")` using `ROUND_HALF_UP` (standard commercial rounding where `0.005` rounds up to `0.01`).
- **Zero Normalization:** Convert `-0.00` to `0.00` whenever quantizing.
- **Stepwise Reconciliation:** Every discount deduction and coupon deduction is rounded as it is applied, ensuring the printed receipt lines sum **exactly** to `Total Discount Savings` and `Taxable Amount`, and `Taxable Amount + GST == Final Payable Amount`.

---

## 12. Indian Locale Handling

Presentation formatting lives exclusively in `pricing_engine/utils.py`:
- **Currency:** `babel.numbers.format_currency(amount, "INR", locale="en_IN")` → `₹1,250.50`, `₹1,00,000.00`, `₹1,00,00,000.00`.
- **Numbers:** `babel.numbers.format_decimal(value, locale="en_IN")` → `10,000`, `1,00,000`, `1,00,00,000`.
- **Dates:** `date.strftime("%d/%m/%Y")` → `22/12/2026`.
- **Timezone:** `ZoneInfo("Asia/Kolkata")` with explicit display label `IST (UTC+05:30)`.
- **Separation rule:** Formatted strings are strictly for display output. No function in `discounts.py`, `coupons.py`, `gst.py`, or `engine.py` ever parses a formatted currency string back into a number.

---

## 13. Error Handling Strategy

Custom exception hierarchy rooted at `PricingEngineError`:
- `ConfigurationError` (missing file, unreadable file, invalid JSON, missing required fields)
- `ConfigValidationError` (duplicate rule IDs, invalid percentages/rates, bad dates, overlapping/invalid GST slabs, unsupported rule/calculation types, invalid global settings)
- `OrderValidationError` (negative price, non-positive/non-integer quantity, unknown product category, invalid date format, float monetary input, missing required order fields)
- `CalculationError` (unexpected arithmetic/reconciliation invariant failure, missing matching GST slab at runtime)

Invalid **coupon codes** (unknown, expired, inactive, ineligible, or incompatible) do **not** raise an unhandled crash; they return a structured rejection inside `CouponResult` and are displayed clearly in the receipt and audit log so the user sees the price without the coupon and knows why it was rejected.

---

## 14. Edge Cases Considered

- Zero-priced order (`unit_price = 0.00`) → subtotal `₹0.00`, discounts `₹0.00`, GST `₹0.00`, payable `₹0.00`.
- Fixed discount exceeding subtotal → capped to remaining amount; payable amount is `₹0.00`, never negative.
- Multiple conflicting exclusive discounts → highest priority (lowest number), then lexicographically smallest `rule_id` wins.
- Equal priority non-exclusive discounts → deterministic `rule_id` ascending order.
- Order amount exactly at minimum threshold (e.g., `₹500.00` when `min_order_amount = "500.00"`) → eligible (`>=`).
- Order amount exactly at GST slab boundary (e.g., `₹500.00` or `₹1,000.00`) → falls into the slab whose `min_amount` matches (`[min, max)`).
- Coupon `max_discount_amount` lower than percentage result → capped cleanly.
- Percentage coupon rounding at `.005` boundary → `ROUND_HALF_UP` rounds upward (`₹0.005` → `₹0.01`).
- Large crore-scale bulk orders (e.g., `₹1,25,00,000.00`) → exact `Decimal` math and Indian grouping.
- Duplicate `rule_id` or duplicate `coupon_code` (case-insensitive) in config → rejected during config validation.
- Discount/coupon start date after expiry date → rejected during config validation.
- GST slab overlap, negative bounds, rate > 100%, or gap causing unmatched amount → rejected.
- Adding a new rule with supported types purely in JSON → picked up immediately with zero code change.

---

## 15. Assumptions and Limitations

### Explicitly Documented Business-Rule Assumptions
1. **Priority direction:** Lower numeric `priority` means higher priority (`1` > `10`). Ties break by ascending `rule_id`.
2. **Exclusivity policy:** If any eligible exclusive discount exists, only the single highest-priority exclusive rule applies and all other discounts are skipped.
3. **Sequential stacking:** Non-exclusive percentage discounts compound sequentially on the remaining amount rather than summing percentages.
4. **Eligibility basis:** `min_order_amount` for both discount rules and coupons is evaluated against the **original order subtotal** (before prior discounts).
5. **Coupon stacking with exclusive discounts:** Controlled globally by `allow_coupon_with_exclusive_discount` (default `true` in demo config, allowing coupons unless the coupon itself sets `stackable_with_exclusive: false`). In our demo config, `EDU50` is allowed with non-exclusive stacked discounts, and `EXCLUSIVE_ONLY_TEST` / exclusive camp rules can be controlled transparently.
6. **GST basis:** GST is calculated on the **post-discount, post-coupon taxable amount** (`gst_on_discounted_amount: true`).
7. **Slab boundary convention:** Slabs use half-open intervals `[min_amount, max_amount)` with an optional open-ended top slab (`max_amount: null`).
8. **Rounding policy:** Every monetary deduction, tax calculation, and total uses `ROUND_HALF_UP` to 2 decimal places.
9. **Single-product orders:** Each calculation evaluates one order line item (`unit_price × quantity`).
10. **Demo tax rates:** GST rates are illustrative placeholders for learning and testing only, not legal tax advice.
11. **Date semantics:** `order_date` is evaluated in IST calendar date terms (`DD/MM/YYYY`), inclusive of both `start_date` and `expiry_date`.

### Known Limitations
- Processes a single product SKU per order (no multi-line shopping cart).
- No persistence layer (no database or order history storage).
- No coupon usage-count tracking across multiple customers (stateless engine).
- No currency conversion (INR only).
- CLI-only interface (no web UI or REST API).

---

## 16. System Flowchart

```mermaid
flowchart TD
    A["Start: Load config/rules.json"] --> B{"Config Valid?"}
    B -- No --> ERR1["Raise ConfigurationError / ConfigValidationError"]
    B -- Yes --> C["Accept Order Input"]
    C --> D{"Order Valid?"}
    D -- No --> ERR2["Raise OrderValidationError"]
    D -- Yes --> E["Compute Subtotal = unit_price * quantity (Decimal)"]
    E --> F["Evaluate All Discount Rules for Eligibility"]
    F --> G{"Any Eligible Exclusive Rule?"}
    G -- Yes --> H["Select Highest-Priority Exclusive Rule (priority, rule_id)"]
    G -- No --> I["Sort All Eligible Non-Exclusive Rules (priority, rule_id)"]
    H --> J["Apply Selected Discount(s) Sequentially (floor at 0.00)"]
    I --> J
    J --> K{"Coupon Code Provided?"}
    K -- No --> O["Compute Taxable Amount"]
    K -- Yes --> L{"Coupon Valid, Active, Eligible & Compatible?"}
    L -- No --> M["Record Rejected Coupon + Reason"]
    M --> O
    L -- Yes --> N["Apply Coupon (cap at max_discount & remaining amount)"]
    N --> O
    O --> P["Lookup Category Tax Mapping"]
    P --> Q{"Tax Mode"}
    Q -- zero_rated --> R["GST Rate = 0%"]
    Q -- fixed_rate --> S["Use Configured Fixed Rate"]
    Q -- slab_based --> T["Select Matching Slab [min, max)"]
    R --> U["Compute GST = round_2(taxable_amount * rate / 100)"]
    S --> U
    T --> U
    U --> V["Final Payable = round_2(taxable_amount + gst_amount)"]
    V --> W["Verify Reconciliation Invariant"]
    W --> X["Format with Babel (en_IN) & IST (UTC+05:30)"]
    X --> Y["Display Breakdown, Applied & Rejected Rules"]
```
