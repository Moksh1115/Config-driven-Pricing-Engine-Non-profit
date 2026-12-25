# Configuration Versioning & Rollback Runbook

## Overview

Every configuration change (import, rule create/update/enable/disable, coupon create/update) creates an **immutable snapshot** in `config_versions` with:

- Unique `version_id` (e.g., `cfg-v0001-a1b2c3`)
- `schema_version` (`1.0` or `1.1`)
- Canonical `snapshot_json`
- SHA-256 `checksum`
- Lifecycle `status`: `validated`, `active`, `archived`, or `rejected`
- `created_at` (IST), `created_by`, `change_summary`, and `validation_report`

Only **one** version per scope is `active` at any time.

## Rollback Steps (API)

1. List version history to find the last known good version ID:
   ```http
   GET /api/v1/versions
   X-API-Key: <viewer-or-admin-key>
   ```
2. Optional — inspect the exact difference between active and target:
   ```http
   GET /api/v1/versions/<current-id>/diff/<target-id>
   ```
3. Optional — simulate an order against `<target-id>` (zero side effects):
   ```http
   POST /api/v1/pricing/simulate
   { "order": { ... }, "version_id": "<target-id>" }
   ```
4. Execute atomic rollback (requires `admin` role):
   ```http
   POST /api/v1/versions/<target-id>/rollback
   X-API-Key: <admin-key>
   { "reason": "Reverting unintended discount cap change" }
   ```
5. Verify active version via `GET /ready` and confirm the `CONFIG_ROLLBACK` event in `GET /api/v1/audit-logs?action=CONFIG_ROLLBACK`.

## Important Guarantees

- Rollback **re-validates** the snapshot before swapping the live `PricingEngine`.
- Historical versions and recorded pricing calculations are **preserved** (never deleted).
- Rollback does **not** automatically reverse previously committed coupon redemptions or external payment transactions.
