# Pricing Rules, Priority & Conflict Policy

## Rule Evaluation Order

1. Filter to enabled rules (`active: true`) within inclusive `start_date`..`expiry_date` (IST calendar date).
2. Evaluate eligibility: `min_order_amount` (against original subtotal), `min_quantity`, `eligible_customer_types`, `eligible_categories`, `requires_rural_eligibility`, tiered threshold match, and declarative `conditions` (`all`/`any`/`not`).
3. Order deterministically by `(priority ASC, rule_id ASC)` (or `priority DESC` if `global_settings.priority_order == "desc"`).
4. Deduplicate by `rule_id`.
5. **Global exclusivity check:** If any eligible rule has `exclusive: true` (or `stackable: false` without an `exclusive_group`), apply **only** the single highest-priority eligible globally-exclusive rule. Skip all other discount rules with clear reasons.
6. **Group exclusivity check:** Otherwise, within each named `exclusive_group`, keep only the highest-priority eligible rule. Winners across distinct groups stack normally with compatible stackable rules.
7. Deduct sequentially from remaining balance, rounding each deduction with configured `rounding_mode` (`ROUND_HALF_UP`, 2 decimal places) and capping at `max_discount_amount` and remaining balance (floor `₹0.00`).
8. Validate and apply optional coupon against remaining balance (checking `allow_coupon_with_exclusive_discount`, `stackable_with_exclusive`, and `stackable_with_discounts`).
9. Compute GST on post-discount taxable amount (when `gst_on_discounted_amount: true`), optionally splitting into CGST+SGST (`intra_state`) or IGST (`inter_state`).
10. Assert reconciliation: `subtotal - total_discount_savings == taxable_amount` and `post_discount_amount + gst_amount == final_payable_amount`.

## Conflict Detection Severity Levels

- **`ERROR`:** Blocks configuration activation (e.g., duplicate IDs/codes, invalid percentages >100%, negative values, invalid dates, overlapping/gapped GST slabs, contradictory `min > max` or `rural=true & rural=false` conditions).
- **`WARNING`:** Requires review (e.g., negative priority, `exclusive=true` paired with `stackable=true`, multiple competing rules in the same `exclusive_group`, `max_uses_per_user > max_uses`, fixed value exceeding `max_discount_amount`).
- **`INFO`:** Noteworthy valid behavior (e.g., tied priorities broken by `rule_id`, multiple globally-exclusive active rules).

## Detection Limitations

The conflict detector performs structural contradiction analysis on common condition patterns. It does **not** implement general SAT/SMT solving over arbitrary deeply nested boolean formulas.
