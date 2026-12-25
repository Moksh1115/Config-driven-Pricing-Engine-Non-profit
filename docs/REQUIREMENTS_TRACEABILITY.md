# Requirements Traceability Matrix

| Requirement | Implementation Module(s) | Test Evidence | Documentation | Status |
|---|---|---|---|---|
| Design note (models, algorithms, edge cases) | `docs/design_note.md`, `docs/ARCHITECTURE.md` | — | `docs/design_note.md` | Verified |
| Clean modular code & naming | `pricing_engine/`, `app/` | `ruff check`, `mypy` (0 issues) | `docs/ARCHITECTURE.md` | Verified |
| Proper error handling | `pricing_engine/exceptions.py`, `app/main.py` | `test_config.py`, `test_engine.py`, `test_api_integration.py` | `docs/API_REFERENCE.md` | Verified |
| Exact `Decimal` monetary arithmetic | `utils.py`, `config_loader.py`, `engine.py` | `test_utils.py`, `test_properties.py` (80 examples) | `docs/design_note.md` | Verified |
| Rule priority & exclusivity | `discounts.py`, `validators.py` | `test_discounts.py`, `test_conditions_and_conflicts.py` | `docs/PRICING_RULES.md` | Verified |
| India-locale (`₹`, IST, `DD/MM/YYYY`, lakh/crore) | `utils.py`, `app/main.py` | `test_utils.py`, `test_advanced_gst_and_locale.py`, `test_api_integration.py` | `README.md` | Verified |
| ≥25 original / ≥60 upgraded tests | `tests/` (**102 tests**) | `pytest -v` (`102 passed`) | `docs/TESTING.md` | Verified |
| Dynamic rule management & YAML/JSON | `config_loader.py`, `condition_evaluator.py`, `app/main.py` | `test_conditions_and_conflicts.py`, `test_api_integration.py` | `docs/CONFIGURATION_GUIDE.md` | Verified |
| Schema validation & conflict detection | `config/pricing_schema.json`, `conflict_detector.py` | `test_conditions_and_conflicts.py` | `docs/PRICING_RULES.md` | Verified |
| Advanced coupons & idempotent redemption | `coupons.py`, `app/services/store_service.py` | `test_coupons.py`, `test_advanced_gst_and_locale.py`, `test_api_integration.py` | `docs/API_REFERENCE.md` | Verified |
| Enhanced GST (CGST/SGST/IGST, exempt) | `gst.py` | `test_gst.py`, `test_advanced_gst_and_locale.py` | `docs/CONFIGURATION_GUIDE.md` | Verified |
| Interactive pricing simulator & compare | `app/main.py`, `app/static/app.js` | `test_api_integration.py::test_calculate_simulate_no_side_effects_and_compare` | `README.md` | Verified |
| Audit logging (append-only, redacted) | `app/db_models.py`, `app/services/store_service.py`, `app/security.py` | `test_api_integration.py` | `docs/SECURITY.md` | Verified |
| Config versioning & rollback | `app/services/store_service.py`, `app/main.py` | `test_api_integration.py` | `docs/ROLLBACK.md` | Verified |
| Admin dashboard (light/dark, responsive) | `app/static/index.html`, `styles.css`, `app.js` | `GET /` verified 200 in `test_api_integration.py` | `README.md` | Implemented but Unverified (no headless browser visual test run) |
| ≥90% core engine coverage | `pricing_engine/` | `pytest --cov=pricing_engine` (**93.97%**) | `docs/TESTING.md` | Verified |
| Performance baseline & optimization | `benchmarks/run_benchmarks.py`, `utils.py`, `discounts.py`, `engine.py` | `benchmarks/baseline/` & `benchmarks/improved/` | `docs/PERFORMANCE_REPORT.md` | Verified |
| CI/CD pipeline | `.github/workflows/ci.yml`, `pyproject.toml` | Local `ruff`, `mypy`, `pytest` pass | `README.md` | Implemented but Unverified (not yet pushed to GitHub Actions) |
| Docker & Compose | `Dockerfile`, `docker-compose.yml`, `.dockerignore` | Docker CLI not installed locally | `README.md` | Implemented but Unverified (Docker unavailable locally) |
| GitHub release prep | `CHANGELOG.md`, `pyproject.toml`, branch `feature/pricing-engine-upgrade` | Local branch ready; awaiting user approval to push | `README.md` | Pending |
