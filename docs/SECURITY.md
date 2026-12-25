# Security Guide

## Controls Implemented

- **No arbitrary code execution:** `condition_evaluator.py` uses an explicit allow-list of declarative condition keys. Zero `eval()`, `exec()`, or dynamic imports from configs.
- **Safe YAML/JSON parsing:** Uses `yaml.SafeLoader` subclass and `json.loads(..., parse_float=str)`.
- **Upload / file size guards:** `MAX_CONFIG_BYTES` (5 MB) enforced in `config_loader.py` and `MAX_UPLOAD_BYTES` enforced in `/api/v1/config/validate` and `/api/v1/config/import`.
- **RBAC & constant-time auth:** `X-API-Key` or `Bearer` token checked with `hmac.compare_digest()`. `viewer` can read/simulate/validate; `admin` is required for rule/coupon edits, config activation, rollback, and coupon redemption.
- **Secret hashing helper:** `app/security.py` provides `hash_secret()` / `verify_secret()` using stdlib `hashlib.scrypt`.
- **Audit log redaction:** Sensitive keys (`api_key`, `authorization`, `password`, `secret`, `token`, etc.) are automatically replaced with `[REDACTED]` before persisting audit payloads.
- **SQL injection prevention:** All DB access uses parameterized SQLAlchemy 2.x queries.
- **HTTP security headers:** `X-Request-Id`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`.
- **Rate limiting:** Sliding-window per-client rate limiter on `/api/*` endpoints.
- **CORS restriction:** Configured via `CORS_ORIGINS` environment variable (no wildcard `*`).
- **Environment-based secrets:** `.env.example` holds placeholders only; `.env` is gitignored.
- **Container hardening:** `Dockerfile` runs as non-root `appuser`.

## Honest Limitations & Audit Notes

- Dev fallback keys (`dev-admin-key-change-me`, `dev-viewer-key-change-me`) activate only when `APP_ENV != "production"`. Always set strong random `ADMIN_API_KEY` and `VIEWER_API_KEY` in production.
- Ordinary SQLite audit logs are append-only at the **application API layer**; they are **not** cryptographically tamper-proof / hash-chained.
- Dependency vulnerability scanner (`pip-audit`) is not installed in the offline sandbox; run `pip-audit` in CI or locally with internet access.
- Rate limiter is in-memory per process; multi-worker deployments should place rate limiting at a reverse proxy or shared store.
