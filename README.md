# Config-Driven Pricing Engine — Non-profit (`v1.1.0`)

A deterministic, configuration-driven pricing engine, REST API, and admin dashboard built for a non-profit organisation conducting rural education drives in India.

All discounts, tiered rules, declarative eligibility conditions, coupons, GST slabs, category tax mappings, and Indian locale settings live in external **JSON or YAML** configuration files (`config/rules.json`, `config/pricing_rules.yaml`). Administrators can add, modify, preview, validate, activate, or roll back pricing rules **without editing Python source code** for supported rule types.

> **Tax disclaimer:** All GST rates and slab boundaries included in sample configurations are **illustrative demonstration values only** and do not constitute legally verified tax advice.

---

## Key Capabilities

### Core Pricing Engine (`pricing_engine/` — 100% standalone, no DB/API/Redis required)
- **Zero-code JSON & safe YAML rule updates** validated against `config/pricing_schema.json`.
- **Exact `Decimal` monetary arithmetic** (`parse_float=str` for JSON, custom float-as-string YAML `SafeLoader`, `float` explicitly rejected, `ROUND_HALF_UP`, reconciliation assertions).
- **Rule priority & exclusivity:** Deterministic `(priority ASC, rule_id ASC)` default (Stage 1 compatible; optional `desc`), global `exclusive` rules, and named `exclusive_group` competition.
- **Safe declarative condition evaluator:** Composable `all` (AND), `any` (OR), `not`, student/customer category, product category, region, campaign, quantity, order amount, date window, rural eligibility, and coupon presence—zero `eval()`/`exec()`.
- **Tiered & capped discounts:** Percentage, fixed, capped percentage, quantity/tier-based, group registration, early registration, bulk purchase, seasonal, and special campaign rules.
- **Rule conflict detector:** Structured `ERROR` / `WARNING` / `INFO` findings with affected rules, explanations, and suggested resolutions.
- **Advanced coupons:** Minimum order, max cap, date windows, customer/category/region/campaign eligibility, stacking rules, and `max_uses` / `max_uses_per_user` limits.
- **Illustrative GST engine:** `zero_rated`, `exempt`, `fixed_rate`, and half-open `slab_based` `[min, max)` with effective dates plus CGST/SGST (`intra_state`) and IGST (`inter_state`) splits.
- **India-locale aware:** `₹` currency (`en_IN`), lakh/crore grouping (`1,00,000`, `1,00,00,000`), compact words (`1.5 lakh`, `2.5 crore`), `DD/MM/YYYY` dates, and `IST (UTC+05:30)` timestamps via `Babel` + `zoneinfo`.

### Platform, API & Dashboard (`app/` — FastAPI + SQLite + Self-Contained UI)
- **REST API** with Pydantic v2 validation, OpenAPI/Swagger (`/docs`), correlation IDs, CORS, rate limiting, and RBAC (`admin` vs `viewer`).
- **Interactive pricing simulator & comparison mode** (zero side effects; compares Active vs Draft/Version).
- **Transactional, idempotent coupon redemption** (SQLite WAL + `BEGIN IMMEDIATE` + unique `idempotency_key`).
- **Configuration versioning & atomic rollback** with SHA-256 checksums, immutable snapshots, and version diffs.
- **Append-only audit logging** with automatic sensitive-field redaction.
- **Analytics & CSV export** (strictly separates simulated quotations, recorded quotations, and committed redemptions).
- **Responsive light/dark SaaS Admin Dashboard** served directly from `/` (zero Node.js build required; zero duplicate JS pricing math).

---

## Architecture Overview

```mermaid
flowchart LR
    UI["Admin Dashboard & Simulator\n(app/static)"] -->|REST + X-API-Key| API["FastAPI Backend\n(app/main.py)"]
    CLI["CLI Tool\n(main.py)"] --> CORE["Standalone Pricing Engine\n(pricing_engine/)"]
    API --> SVC["PricingStoreService"]
    SVC --> CORE
    SVC --> DB[("SQLite WAL\nVersions · Audit · Redemptions · Quotes")]
    CFG["config/rules.json\nconfig/pricing_rules.yaml"] --> CORE
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/design_note.md](docs/design_note.md) for detailed diagrams, data models, algorithms, and edge cases.

---

## Folder Structure

```text
ngo-pricing-engine/
├── app/
│   ├── main.py                  # FastAPI app, REST endpoints & dashboard routes
│   ├── config.py                # Environment-based settings
│   ├── database.py              # SQLAlchemy engine (SQLite WAL mode)
│   ├── db_models.py             # ORM tables (versions, audit, coupons, quotes)
│   ├── schemas.py               # Pydantic v2 request/response schemas
│   ├── security.py              # RBAC, scrypt helper, redaction, rate limiter
│   ├── services/store_service.py# Versioning, rollback, audit, redemption, analytics
│   └── static/                  # Light/dark SaaS dashboard & simulator (zero Node)
├── pricing_engine/
│   ├── engine.py                # Thread-safe PricingEngine orchestrator
│   ├── discounts.py             # Priority, exclusivity, groups, tiers, stacking
│   ├── coupons.py               # Coupon validation & quotation logic
│   ├── gst.py                   # Slabs, exempt mode, CGST/SGST/IGST splits
│   ├── condition_evaluator.py   # Safe allow-listed AND/OR/NOT evaluator
│   ├── conflict_detector.py     # Structured ERROR/WARNING/INFO conflict report
│   ├── config_loader.py         # JSON/safe YAML loader, schema check, cache
│   ├── validators.py            # Strict validation, checksum, pre-sorting
│   ├── models.py                # Immutable Decimal dataclasses + to_dict()
│   ├── utils.py                 # Decimal helpers, en_IN, lakh/crore, IST
│   └── exceptions.py            # Domain exception hierarchy
├── config/
│   ├── rules.json               # Original Stage 1 JSON config (preserved)
│   ├── pricing_rules.yaml       # Extended YAML v1.1 example config
│   └── pricing_schema.json      # JSON Schema (draft 2020-12)
├── tests/                       # 102 automated tests (unit, property, integration)
├── benchmarks/                  # Reproducible benchmark script & raw results
├── docs/                        # Audit, architecture, API, testing, perf, security docs
├── .github/workflows/ci.yml     # CI pipeline (Ruff, Mypy, pytest 3.11–3.14, cov gate)
├── Dockerfile & docker-compose.yml
├── pyproject.toml
├── requirements.txt
├── .env.example
├── CHANGELOG.md
└── main.py                      # Standalone CLI entry point
```

---

## Quick Start (Windows PowerShell)

```powershell
cd ngo-pricing-engine
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 1. Run Standalone CLI

```powershell
python main.py --order examples/sample_order.json
```

### 2. Run REST API & Admin Dashboard

```powershell
uvicorn app.main:app --reload
```

Open:
- **Admin Dashboard & Simulator:** `http://127.0.0.1:8000/`
- **Interactive OpenAPI Docs:** `http://127.0.0.1:8000/docs`
- **Health / Readiness:** `http://127.0.0.1:8000/health` and `/ready`

Dev API keys (only active when `APP_ENV != "production"`):
- Admin: `dev-admin-key-change-me`
- Viewer: `dev-viewer-key-change-me`

Copy `.env.example` to `.env` and replace placeholder secrets before deploying.

### 3. Docker (requires Docker installed)

```bash
docker compose up --build -d
docker compose ps
docker compose logs -f
docker compose down
```

*(Note: Docker CLI is not installed in the current audit environment, so container execution could not be verified locally.)*

---

## Sample Calculation (`examples/sample_order.json`)

```text
Original course/kit fee:        ₹1,000.00
Student Discount (10%):          -₹100.00
Rural Discount (5%):              -₹45.00
Coupon EDU50:                     -₹50.00
Total discount savings:           ₹195.00
Taxable amount:                   ₹805.00
Illustrative GST (5%, SLAB_5):     ₹40.25
Final payable amount:             ₹845.25
```

India-locale formatting examples:
- `format_indian_currency(Decimal("125000"))` → `₹1,25,000.00`
- `format_indian_number(100000)` → `1,00,000`
- `format_indian_compact(150000)` → `1.5 lakh`
- `format_indian_compact(25000000)` → `2.5 crore`
- `format_indian_date(date(2026, 12, 25))` → `25/12/2026`

---

## Testing, Linting & Quality Results (Actual)

```powershell
.\.venv\Scripts\python.exe -m pytest -v `
  --cov=pricing_engine --cov-report=term-missing `
  --cov-report=html:reports/htmlcov --cov-report=xml:reports/coverage.xml `
  --junitxml=reports/junit.xml --html=reports/test_report.html --self-contained-html `
  --cov-fail-under=90
.\.venv\Scripts\ruff.exe check pricing_engine app tests
.\.venv\Scripts\mypy.exe pricing_engine app
```

- **Tests:** **`102 passed, 0 failed`** (`17.68s`) — includes all 72 original Stage 1 regression tests, Hypothesis property-based invariants, and concurrent redemption/config-swap integration tests.
- **Core engine coverage (`pricing_engine`):** **`93.97%`** (target ≥90%).
- **Ruff lint:** `All checks passed!`
- **Mypy:** `Success: no issues found in 21 source files`

---

## Performance Benchmark Summary (Actual)

Full methodology and raw data in [docs/PERFORMANCE_REPORT.md](docs/PERFORMANCE_REPORT.md):

| Workload | Before Avg | After Avg | Latency Change | Throughput Change |
|---|---:|---:|---:|---:|
| Large (250 rules, 1,000×) | 62.8210 ms | **19.2144 ms** | **+69.41% faster** | **+226.70%** (15.92 → 52.01 ops/s) |
| Medium (50 rules, 1,000×) | 6.4241 ms | **3.7089 ms** | **+42.27% faster** | **+72.98%** (155.55 → 269.07 ops/s) |
| Small (7 rules, 1,000×) | 0.6504 ms | 1.2117 ms | -86.30% (slower*) | -46.29% |
| Config load (50× uncached) | 3.6826 ms | 10.0391 ms | -172.61% (slower†) | -63.03% |

*\*Trade-off for new per-call `calculation_id`, IST timestamp, `RLock` atomic snapshot, and extra validation metadata.*  
*†Trade-off for SHA-256 checksum, unknown-key checks, `MappingProxyType`, and pre-sorting; mitigated by `use_cache=True` and engine reuse.*

---

## Documentation Index

- [Project Audit & Baseline](docs/PROJECT_AUDIT.md)
- [Design Note (Stage 1)](docs/design_note.md)
- [Architecture & Mermaid Diagrams](docs/ARCHITECTURE.md)
- [Configuration Guide (JSON & YAML)](docs/CONFIGURATION_GUIDE.md)
- [Pricing Rules & Conflict Policy](docs/PRICING_RULES.md)
- [API Reference](docs/API_REFERENCE.md)
- [Testing & Coverage Report](docs/TESTING.md)
- [Performance Report](docs/PERFORMANCE_REPORT.md)
- [Security Guide](docs/SECURITY.md)
- [Versioning & Rollback Runbook](docs/ROLLBACK.md)
- [Improvements Report](docs/IMPROVEMENTS.md)
- [Requirements Traceability](docs/REQUIREMENTS_TRACEABILITY.md)
- [Changelog](CHANGELOG.md)

---

## Known Limitations

- Single-product SKU per calculation (multi-item shopping cart is a future enhancement).
- Docker and Node.js are unavailable in the local audit environment (Dockerfiles and dashboard are included, with container execution left for an environment with Docker).
- Application-level append-only audit logs are not cryptographically hash-chained.
- In-memory per-process rate limiter (use reverse proxy / shared store for multi-worker deployments).
- Sample GST rates are illustrative only.
