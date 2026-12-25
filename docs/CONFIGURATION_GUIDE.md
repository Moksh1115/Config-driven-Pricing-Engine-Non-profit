# Configuration Guide

Both **JSON** (`config/rules.json`, schema `1.0`) and **YAML** (`config/pricing_rules.yaml`, schema `1.1`) are supported.

## 1. Exact Monetary Values

- Write monetary amounts and rates as **quoted decimal strings** (e.g., `"1000.00"`, `"12.5"`).
- Even unquoted decimals in JSON/YAML are parsed with `parse_float=str` (JSON) or a custom `SafeLoader` float-to-string constructor (YAML), so binary floating-point inaccuracy is prevented.
- Unknown fields are rejected to catch typos early.
- Maximum file size is **5 MB** (`MAX_CONFIG_BYTES`).

## 2. Priority & Exclusivity Semantics

- **`priority_order`** (in `global_settings`):
  - `"asc"` (**default**, preserves Stage 1): lower number runs first (e.g., `5` before `10`).
  - `"desc"`: higher number runs first (e.g., `100` before `90`).
- **Tie-breaker:** Ascending `rule_id`.
- **Global exclusivity:** Any eligible rule with `exclusive: true` (or `stackable: false` without `exclusive_group`) suppresses all other discount rules; only the highest-priority eligible globally-exclusive rule runs.
- **Group exclusivity (`exclusive_group`):** Eligible rules sharing an `exclusive_group` compete only within that group. The winner stacks normally with compatible rules and winners of other groups.

## 3. Declarative Eligibility Conditions (`conditions`)

Supported safe allow-listed keys (no `eval()` or arbitrary code):

- Logical combinators: `all` (AND list), `any` (OR list), `not` (negated object)
- Identity / targeting: `student_category`, `customer_type`, `customer_types`, `course_category`, `product_category`, `product_categories`, `region`, `regions`, `campaign_id`, `campaign_ids`
- Flags & coupons: `requires_rural_eligibility`, `rural_education_eligible`, `has_coupon`, `coupon_code`
- Numeric bounds: `minimum_quantity`, `maximum_quantity`, `minimum_order_amount`, `maximum_order_amount`
- Date window (inclusive, IST calendar date): `registration_date_from`, `registration_date_until` (`YYYY-MM-DD`)

> **What requires code changes vs config changes:** New combinations of supported discount types, tiers, slabs, coupons, and condition keys require **zero code changes**. Introducing a brand-new calculation algorithm or condition operator requires extending `discounts.py` / `condition_evaluator.py`.

## 4. Coupon Configuration

Supported fields include `coupon_code`, `description`, `calculation_type` (`percentage`/`fixed`), `value`, `min_order_amount`, `max_discount_amount`, `start_date`, `expiry_date`, `active`, `eligible_customer_types`, `eligible_categories`, `eligible_regions`, `campaign_id`, `requires_rural_eligibility`, `stackable_with_discounts`, `stackable_with_exclusive`, `max_uses`, `max_uses_per_user`, and `conditions`.

## 5. GST Configuration (Illustrative Only)

Supported `tax_mode` values: `zero_rated`, `exempt`, `fixed_rate`, `slab_based`.

- **CGST/SGST vs IGST:** Set `global_settings.supplier_state` (e.g., `"MH"`) and pass `order.place_of_supply` (e.g., `"MH"` for intra-state 50/50 CGST+SGST, `"KA"` for inter-state 100% IGST).
- **Disclaimer:** Sample GST rates in this repository are **illustrative demonstration values only**, not legally verified tax advice. Do not assume every NGO or educational item is GST-exempt.

## 6. Validating via CLI / Python

```powershell
python -c "from pricing_engine import load_config; load_config('config/pricing_rules.yaml', validate_schema=True); print('OK')"
```
