# Improvements Report — Stage 1 to v1.1.0 Upgrade

## 1. Original Project Overview & Audit Summary

The original `ngo-pricing-engine` (`1.0.0`, commit `f17ffd3`) was a clean standalone Python CLI pricing engine using `config/rules.json`, exact `Decimal` arithmetic, Babel `en_IN` formatting, `ZoneInfo("Asia/Kolkata")`, and 72 passing pytest tests (`87%` coverage). See [`docs/PROJECT_AUDIT.md`](PROJECT_AUDIT.md) for full baseline evidence.

## 2. Feature Comparison Matrix

| Feature | Original Version (`1.0.0`) | Improved Version (`1.1.0`) | Verification |
|---|---|---|---|
| Rule management | Static JSON file (`config/rules.json`) | Dynamic JSON/YAML CRUD API, enable/disable, `exclusive_group`, `tiers`, declarative `conditions` | `test_conditions_and_conflicts.py`, `test_api_integration.py` |
| Coupon management | Active/dates/min/max/customer/category/rural/stackable | Added `eligible_regions`, `campaign_id`, `max_uses`, `max_uses_per_user`, idempotent transactional redemption | `test_advanced_gst_and_locale.py`, `test_api_integration.py` |
| Configuration validation | Manual Python checks; unknown keys ignored; JSON only | JSON Schema (`pricing_schema.json`), safe YAML loader, unknown-field rejection, 5 MB limit, SHA-256 checksum | `test_conditions_and_conflicts.py` |
| Conflict detection | First fatal error only | Structured `ERROR` / `WARNING` / `INFO` `ConflictReport` with explanations & resolutions | `test_conditions_and_conflicts.py` |
| GST engine | `zero_rated`, `fixed_rate`, `slab_based` | Added `exempt` mode, order `tax_exempt`, effective dates, CGST/SGST & IGST splits | `test_advanced_gst_and_locale.py` |
| India-locale formatting | `₹`, lakh/crore grouping, `DD/MM/YYYY`, IST | Added compact `1.5 lakh`/`2.5 crore` formatting, fast INR grouping, `decimal_places`-aware formatting | `test_advanced_gst_and_locale.py` |
| Pricing simulator | CLI only | Side-effect-free `/simulate` & Active-vs-Draft `/compare` API + interactive UI | `test_api_integration.py` |
| Audit logging | In-memory per-order rule evaluations only | Persisted append-only `audit_logs` table with actor, previous/new values, request ID, redaction | `test_api_integration.py` |
| Versioning & rollback | Single metadata version string | Immutable snapshots, checksums, diffs, atomic activation & rollback | `test_api_integration.py` |
| Admin dashboard | None | Self-contained responsive light/dark SaaS dashboard served by FastAPI (zero duplicate JS math) | `GET /` 200 OK (no headless browser visual test run) |
| Automated testing | 72 passed (`87%` coverage) | **102 passed** (`93.97%` core coverage) incl. Hypothesis & concurrency tests | `reports/test_report.html`, `docs/TESTING.md` |
| Performance (250 rules) | 62.82 ms avg (15.92 ops/s) | **19.21 ms avg (52.01 ops/s)** — 69.4% faster / +226.7% throughput | `docs/PERFORMANCE_REPORT.md` |
| DevOps & docs | `tests.yml`, `README.md`, `design_note.md` | `ci.yml`, `pyproject.toml`, `Dockerfile`, `docker-compose.yml`, `.pre-commit-config.yaml`, `.env.example`, full `docs/` suite | Local `ruff`, `mypy`, `pytest` pass |

## 3. Existing Features Preserved

- Standalone `pricing_engine/` works with zero DB, FastAPI, Redis, or frontend.
- Original `config/rules.json`, `examples/sample_order.json`, CLI (`main.py`), and all 72 original tests pass unchanged.
- Stage 1 lower-number-first priority ordering (`priority_order: "asc"`) is preserved by default.

## 4. Technical Decisions & Lessons Learned

1. **Profiling before optimizing:** `cProfile` revealed Babel currency formatting inside rejection strings was 72% of runtime on `sample_order.json`—an insight invisible from reading code alone.
2. **Honest trade-off reporting:** Adding SHA-256 checksums, `uuid4`, IST timestamps, and `RLock` atomic swaps improved correctness and traceability at a small ~0.5 ms cost on 7-rule workloads, while large 250-rule workloads got **3.27× faster**.
3. **Environment-aware UI choice:** Because Node.js/npm are absent locally, building a dependency-free FastAPI-served dashboard ensured the entire stack runs immediately with zero unbuildable scaffolding.
4. **Concurrency correctness:** Using SQLite WAL mode + `BEGIN IMMEDIATE` + lock + unique `idempotency_key` reliably prevented 5 racing threads from oversubscribing the final coupon slot.

## 5. Remaining Limitations & Future Recommendations

- Docker CLI and Node.js are unavailable locally; container build & headless browser visual testing should be verified in CI or a developer machine with Docker/Playwright.
- Add multi-line shopping cart support and PostgreSQL migrations (`Alembic`) if multi-node deployment is needed.
- Run `pip-audit` in CI with internet access to scan pinned dependencies for CVEs.
