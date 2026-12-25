# API Reference

Interactive OpenAPI/Swagger UI is served live at `GET /docs` (and ReDoc at `GET /redoc`) when `ENABLE_DOCS=true`.

## Authentication

Pass credentials via either header:
- `X-API-Key: <key>`
- `Authorization: Bearer <key>`
- Optional actor tracking: `X-Actor-Id: admin-001`

Roles:
- **`viewer`**: Read rules, coupons, config, conflicts, versions, diffs, audit logs, analytics.
- **`admin`**: All `viewer` access plus creating/editing/enabling/disabling rules & coupons, importing/activating/rolling back configs, and redeeming coupons.

Dev defaults (active only when `APP_ENV != "production"`): `dev-admin-key-change-me` / `dev-viewer-key-change-me`.

## Endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Liveness check + IST timestamp |
| `GET` | `/ready` | Public | Readiness check + active config version & checksum |
| `POST` | `/api/v1/pricing/calculate` | Public | Calculate price & record quotation analytics |
| `POST` | `/api/v1/pricing/simulate` | Public | Side-effect-free simulation (optional version/draft) |
| `POST` | `/api/v1/pricing/compare` | Public | Active vs draft/version comparison diff |
| `POST` | `/api/v1/locale/format` | Public | Format INR currency, compact lakh/crore, DD/MM/YYYY |
| `GET` | `/api/v1/rules` | Viewer | List/filter/search active pricing rules |
| `GET` | `/api/v1/rules/{id}` | Viewer | Retrieve single rule |
| `POST` | `/api/v1/rules` | Admin | Append rule as new version snapshot |
| `PATCH` | `/api/v1/rules/{id}` | Admin | Modify rule as new version snapshot |
| `POST` | `/api/v1/rules/{id}/enable` | Admin | Enable rule and activate |
| `POST` | `/api/v1/rules/{id}/disable` | Admin | Disable rule and activate |
| `GET` | `/api/v1/coupons` | Viewer | List coupons with committed total uses |
| `GET` | `/api/v1/coupons/{code}` | Viewer | Retrieve single coupon |
| `POST` | `/api/v1/coupons` | Admin | Create coupon as new version snapshot |
| `PATCH` | `/api/v1/coupons/{code}` | Admin | Update coupon as new version snapshot |
| `POST` | `/api/v1/coupons/validate` | Public | Validate coupon eligibility without redeeming |
| `POST` | `/api/v1/coupons/redeem` | Admin | Transactional, idempotent coupon redemption |
| `POST` | `/api/v1/config/validate` | Viewer | Schema + validator + conflict report |
| `POST` | `/api/v1/config/import` | Admin | Import JSON/YAML version snapshot |
| `GET` | `/api/v1/config/export` | Viewer | Export active config (`?format=json` or `yaml`) |
| `GET` | `/api/v1/config/active` | Viewer | Active config metadata & full snapshot |
| `GET` | `/api/v1/config/conflicts` | Viewer | Conflict detection report for active config |
| `GET` | `/api/v1/versions` | Viewer | Paginated version history |
| `GET` | `/api/v1/versions/{id}` | Viewer | Full version snapshot |
| `GET` | `/api/v1/versions/{from}/diff/{to}` | Viewer | Added, removed, and modified diff |
| `POST` | `/api/v1/versions/{id}/activate` | Admin | Atomically activate validated version |
| `POST` | `/api/v1/versions/{id}/rollback` | Admin | Atomically rollback to validated version |
| `GET` | `/api/v1/audit-logs` | Viewer | Filtered, paginated append-only audit logs |
| `GET` | `/api/v1/analytics/summary` | Viewer | Recorded quotation & redemption summary |
| `GET` | `/api/v1/analytics/export-csv` | Viewer | Download recorded quotations CSV |

## Error Envelope

All errors return a consistent JSON structure with `X-Request-Id` header:

```json
{
  "error": {
    "code": "CONFIG_CONFLICT",
    "message": "Cannot activate invalid configuration: ...",
    "request_id": "req_a1b2c3d4e5f6"
  }
}
```
