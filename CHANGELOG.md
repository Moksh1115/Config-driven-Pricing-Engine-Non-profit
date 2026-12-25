# Changelog

All notable changes to the **NGO Config-Driven Pricing Engine** follow [Semantic Versioning](https://semver.org/).

Note: Application release version (`1.1.0`), configuration schema version (`1.0` / `1.1`), and pricing configuration snapshot IDs (`cfg-v0001-...`) are versioned independently.

## [1.1.0] - 2026-12-25

Backward-compatible **MINOR** release upgrading Stage 1 core engineering with dynamic configuration management, conflict detection, versioning/rollback, audit logs, FastAPI REST API, admin dashboard/simulator, and performance optimizations. All Stage 1 `config/rules.json` files and `pricing_engine` public imports remain fully compatible.

### Added
- **YAML & JSON Schema support:** Safe YAML loading with exact string decimal preservation (`PyYAML`), `config/pricing_schema.json`, `config/pricing_rules.yaml`, 5 MB file size guard, SHA-256 checksums, and thread-safe validated-config caching.
- **Safe declarative condition evaluator (`pricing_engine/condition_evaluator.py`):** Supports `all` (AND), `any` (OR), `not`, student/customer category, product category, region, campaign ID, quantity/order-amount bounds, registration date window, rural eligibility, and coupon presence—with zero `eval()`/`exec()`.
- **Rule conflict detector (`pricing_engine/conflict_detector.py`):** Structured `ERROR`, `WARNING`, and `INFO` conflict findings with affected rule IDs, explanations, and suggested resolutions.
- **Advanced discount & coupon features:** `exclusive_group`, `stackable`, `tiers` (tiered quantity discounts), `capped_percentage`, coupon `eligible_regions`, `campaign_id`, `max_uses`, and `max_uses_per_user`.
- **Enhanced GST engine:** `exempt` mode distinct from `zero_rated`, order-level `tax_exempt`, effective date windows, and exact CGST/SGST (intra-state) vs IGST (inter-state) splits.
- **Enriched pricing breakdown:** `calculation_id`, `calculated_at` (IST ISO 8601), `config_version`, `config_checksum`, per-rule `priority` and `calculation_base`, and exact decimal-string `to_dict()` serialization.
- **India-locale compact formatting:** Added `format_indian_compact()` (`1.5 lakh`, `2.5 crore`) and fast INR digit-grouping formatter (`format_indian_currency_fast()`).
- **FastAPI REST API & persistence (`app/`):** SQLAlchemy SQLite store (WAL mode), atomic config versioning, diffing, rollback, append-only audit logs with redaction, transactional idempotent coupon redemption, RBAC (`admin`/`viewer`), rate limiting, correlation IDs, analytics & CSV export.
- **Admin Dashboard & Pricing Simulator (`app/static/`):** Self-contained responsive light/dark SaaS UI served directly by FastAPI with zero duplicate JS pricing math.
- **Testing & CI/CD:** Expanded from 72 to **102 passing tests** (including Hypothesis property-based tests and FastAPI/concurrency integration tests), **93.97% core engine coverage**, `pyproject.toml`, `.env.example`, `.pre-commit-config.yaml`, `Dockerfile`, `docker-compose.yml`, and `.github/workflows/ci.yml`.

### Changed
- Pre-sorted discount rules once at validation/load time and precompiled declarative conditions per rule.
- Precomputed rounding quantums/modes and replaced Babel calls on hot rejection paths with exact fast INR grouping.
- Made `PricingConfig` inner mappings read-only via `MappingProxyType`.
- Fixed `format_indian_currency()` to respect configured `decimal_places` and `rounding_mode`.
- Tightened config validation to reject unknown fields and enforce `MAX_MONETARY_AMOUNT`.

### Preserved
- Original `config/rules.json`, `examples/sample_order.json`, CLI (`main.py`), lower-number-first priority semantics (`priority_order: "asc"` default), and all 72 original Stage 1 tests pass unchanged.

## [1.0.0] - 2026-12-22

- Initial Stage 1 internship submission: standalone JSON config-driven pricing engine, sequential stacking, priority & exclusivity, coupons, illustrative GST slabs, exact `Decimal` arithmetic, Babel `en_IN`/IST formatting, CLI, 72 automated tests (`87%` coverage), README, and design note.
