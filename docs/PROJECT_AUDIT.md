# Project Audit & Baseline Report — NGO Config-Driven Pricing Engine

**Audit Date:** 25/12/2026 12:11:47 IST (UTC+05:30)  
**Repository:** `ngo-pricing-engine` (`https://github.com/Moksh1115/Config-driven-Pricing-Engine-Non-profit.git`)  
**Current Branch / Commit:** `main` @ `f17ffd3` (`feat: complete NGO config-driven pricing engine with tests and docs`)  
**Working Tree Status:** Clean (no uncommitted changes prior to audit)  
**Application Version (current `config/rules.json` metadata):** `1.0.0`

---

## 1. Executive Summary

The existing `ngo-pricing-engine` repository is a well-structured, clean, standalone Python Stage 1 internship submission implementing a deterministic JSON config-driven pricing engine for NGO rural education drives. All **72 existing automated tests pass** (`1.76s`) with **87% statement coverage** across `pricing_engine/` (753 statements, 100 missed), and the CLI runs cleanly against `examples/sample_order.json`.

However, the project currently has **no REST API, no YAML/JSON Schema support, no database/versioning/rollback, no audit log persistence, no dynamic rule conflict detector, no coupon usage limits or redemption tracking, no CGST/SGST/IGST breakdown, no compact lakh/crore formatter, no pricing simulator, no web admin dashboard, no security/RBAC layer, no `pyproject.toml`, and no Docker setup**. In addition, cProfile and benchmark measurements uncovered **severe, quantifiable performance bottlenecks** in Babel currency formatting inside rule rejection paths and repeated `round_money` / `sorted` overhead.

---

## 2. Environment & Toolchain Inventory

| Component | Status / Version | Notes |
|---|---|---|
| OS | `Windows-11-10.0.26300-SP0` (AMD64) | 8 logical CPUs (`Intel64 Family 6 Model 126 Stepping 5`) |
| Python (`.venv`) | `CPython 3.14.11` | `ngo-pricing-engine\.venv\Scripts\python.exe` |
| System `python` | WindowsApps stub | Not accessible inside sandbox; use `.venv` |
| Git | Installed (`C:\Program Files\Git\cmd\git.exe`) | Clean repo on `main`, 1 commit |
| Node.js / npm | **Not installed** | Affects frontend build/verification in this environment |
| Docker | **Not installed** | Container build/health verification cannot run locally |
| Installed Python deps | `babel 2.19.0`, `pytest 9.2.0`, `pytest-cov 7.1.0`, `pytest-html 4.2.0`, `tzdata 2026.6`, `coverage 7.18.0`, `Jinja2 3.1.6` | No `fastapi`, `pydantic`, `sqlalchemy`, `pyyaml`, `jsonschema`, `httpx`, `hypothesis`, `ruff`, `mypy` |

> **Compatibility note:** Because the local virtual environment runs Python `3.14.11`, package compatibility should be verified when adding new libraries (especially compiled dependencies).

---

## 3. Current Architecture & Folder Structure

### Existing Tracked Files (26 files)

```text
ngo-pricing-engine/
├── .github/workflows/tests.yml   # GitHub Actions pytest workflow (py 3.11, 3.12, 3.13)
├── .gitignore
├── config/rules.json             # Single JSON config (7 rules, 6 coupons, 4 GST slabs, 6 categories)
├── docs/design_note.md           # Design note with data models, algorithms, edge cases, Mermaid diagram
├── examples/sample_order.json    # Sample rural education kit order
├── main.py                       # Interactive & file-based CLI receipt printer
├── pricing_engine/
│   ├── __init__.py               # Public package exports
│   ├── config_loader.py          # JSON loader using parse_float=str
│   ├── coupons.py                # Coupon validation, cap, compatibility engine
│   ├── discounts.py              # Priority-sorted sequential/exclusive discount engine
│   ├── engine.py                 # PricingEngine orchestrator + reconciliation checks
│   ├── exceptions.py             # Custom exception hierarchy
│   ├── gst.py                    # Category tax mode & half-open slab GST calculator
│   ├── models.py                 # Frozen dataclasses (mutable dicts inside PricingConfig)
│   ├── utils.py                  # Decimal helpers, rounding, Babel en_IN & IST formatters
│   └── validators.py             # Config & order validation (648 lines)
├── pytest.ini
├── README.md                     # Comprehensive Stage 1 documentation
├── requirements.txt              # Unpinned >= ranges (5 packages)
└── tests/
    ├── __init__.py
    ├── test_config.py            # 15 tests
    ├── test_coupons.py           # 8 tests
    ├── test_discounts.py         # 18 tests
    ├── test_engine.py            # 11 tests
    ├── test_gst.py               # 11 tests
    └── test_utils.py             # 9 tests
```

### Existing Data Flow

```text
config/rules.json ──► config_loader.py (json.loads parse_float=str)
                  ──► validators.py (validate_config_dict)
                  ──► PricingConfig

Order (CLI / JSON) ──► validators.py (validate_order)
                   ──► engine.py (PricingEngine.calculate)
                       ├── discounts.py (apply_discounts)
                       ├── coupons.py (evaluate_coupon)
                       └── gst.py (calculate_gst)
                   ──► PricingBreakdown
                   ──► main.py + utils.py (Babel en_IN / IST receipt)
```

---

## 4. Audit of Existing Functionality (Original Internship Requirements)

| Requirement | Status | Evidence |
|---|---|---|
| Design note (models, algorithms, edge cases) | **Implemented** | `docs/design_note.md` (331 lines, Mermaid flowchart) |
| Clean modular source code | **Implemented** | 10 focused modules under `pricing_engine/` |
| Meaningful naming conventions | **Implemented** | Clear PEP 8 names, type hints, docstrings |
| Proper error handling | **Implemented** | `PricingEngineError` hierarchy; graceful coupon rejection |
| Automated testing (≥25 cases) | **Implemented** | **72 passing tests** across 6 modules |
| README with setup & execution | **Implemented** | `README.md` (492 lines) |
| Rule priority handling | **Implemented** | `(priority ASC, rule_id ASC)` deterministic sort |
| Rule exclusivity handling | **Implemented** | Global exclusive flag picks highest-priority exclusive rule |
| Exact monetary arithmetic (no `float`) | **Implemented** | `Decimal` everywhere, `parse_float=str`, `to_decimal` rejects `float` |
| India-locale: `₹`, IST, `DD/MM/YYYY` | **Implemented** | `Babel` `en_IN`, `ZoneInfo("Asia/Kolkata")`, `%d/%m/%Y` |
| India-locale: compact lakh / crore words | **Missing** | Number grouping (`1,00,000`) works; `"1.5 lakh"` / `"2.5 crore"` absent |
| JSON config without code changes | **Implemented** | Verified by `test_add_new_rule_purely_via_config_without_code_change` |
| YAML config support | **Missing** | JSON only |

---

## 5. Upgrade Feature Gap Analysis

| Upgrade Feature | Current Status | Gap Summary |
|---|---|---|
| 1. Dynamic pricing rule management | **Partial** | Static JSON file only; no CRUD service/API, no `exclusive_group`, no `conditions` AST, no tier/early-reg/region/campaign rules, no draft/archive lifecycle |
| 2. Advanced coupon management | **Partial** | Has active/dates/min/max/customer/category/rural/stackable; missing usage limits (`max_uses`, `max_uses_per_user`), region/campaign eligibility, idempotent redemption vs quotation |
| 3. Configuration schema validation | **Partial** | Manual Python checks exist in `validators.py`; missing JSON Schema file, `schema_version`, unknown-field rejection, YAML safe loading |
| 4. Rule conflict detection | **Missing** | Only throws first fatal error on duplicate ID/overlap; no structured Error/Warning/Info conflict report with explanations & suggested resolutions |
| 5. Interactive pricing simulator | **Missing** | CLI only; no side-effect-free simulation/comparison API or UI |
| 6. Detailed pricing calculation breakdown | **Partial** | Good line items & `RuleEvaluation` list; missing calculation ID, config version, calculation timestamp, calculation base per rule, priority on applied rule, exact decimal JSON serializer |
| 7. Audit logging | **Missing** | Per-calculation rule evaluation exists in memory; no append-only persisted system audit log for admin actions |
| 8. Pricing configuration versioning | **Missing** | Single metadata string `"1.0.0"`; no immutable snapshots, checksums, statuses, diffs, or DB metadata |
| 9. Configuration rollback | **Missing** | No rollback workflow or atomic activation |
| 10. Professional admin dashboard | **Missing** | No frontend or web UI (and Node.js is not installed locally) |
| 11. Performance optimisation | **Missing** | Measurable bottlenecks found in Babel formatting, `round_money`, and repeated sorting (see Section 8) |
| 12. Automated tests (≥60 tests) | **Met (expand)** | 72 tests exist; missing property-based (Hypothesis), API integration, versioning/rollback, concurrency, conflict detection, and regression snapshot tests |
| 13. ≥90% core engine coverage | **Below Target** | Currently **87%** overall (`utils.py` 75%, `validators.py` 81%, `coupons.py` 82%) |
| 14. CI/CD pipeline | **Partial** | `tests.yml` runs pytest on py 3.11–3.13; missing py 3.14, Ruff, Mypy, coverage gate, config validation, security checks, release workflow |
| 15. Security | **Partial** | Safe `parse_float=str`, no `eval`; missing config file size limit, admin auth/RBAC, rate limiting, CORS, secret redaction, `.env.example`, dependency pinning/audit |
| 16. Documentation | **Partial** | Strong `README.md` & `design_note.md`; missing `ARCHITECTURE.md`, `CONFIGURATION_GUIDE.md`, `API_REFERENCE.md`, `PRICING_RULES.md`, `TESTING.md`, `PERFORMANCE_REPORT.md`, `SECURITY.md`, `ROLLBACK.md`, `IMPROVEMENTS.md`, `REQUIREMENTS_TRACEABILITY.md`, `CHANGELOG.md` |
| 17. GitHub release preparation | **Pending** | Single initial commit on `main`; no `pyproject.toml`, `CHANGELOG.md`, or improvement branch |

---

## 6. Actual Issues & Risks Identified in Existing Code

### Real Code Findings (verified by inspection)

1. **`pricing_engine/utils.py` — `format_indian_currency` ignores configured `decimal_places` / `rounding_mode`:**  
   Line 159 calls `round_money(to_decimal(amount, "amount"))` with hardcoded defaults (`decimal_places=2`, `"ROUND_HALF_UP"`), so if a config uses another `decimal_places` or `ROUND_HALF_EVEN`, formatted rejection messages can disagree with calculated amounts.
2. **`pricing_engine/models.py` — `PricingConfig` contains mutable containers:**  
   Although `PricingConfig` is `@dataclass(frozen=True)`, its `metadata`, `coupons`, and `category_tax_mappings` fields are plain mutable `dict`s. External code could mutate them after validation and break thread-safety or caching assumptions.
3. **`pricing_engine/validators.py` — Unknown configuration fields silently ignored:**  
   Typos such as `"max_disocunt_amount"` or `"prioritty"` in `config/rules.json` pass validation silently instead of failing with a clear error.
4. **`pricing_engine/config_loader.py` — No file size guard before reading config files:**  
   Reads the entire file into memory via `path.read_text()`, which should be capped when exposed to file uploads or imports.
5. **`pricing_engine/utils.py` — Naive datetime handling in `format_ist_timestamp`:**  
   Lines 186–188 attach `Asia/Kolkata` directly via `value.replace(tzinfo=tz)` for naive datetimes, which is safe only if callers assume the naive value is already local IST (ambiguous if a caller passed naive UTC). Needs explicit documentation and optional source-tz parameter.
6. **`pricing_engine/utils.py` — Missing compact Indian notation (`lakh` / `crore`):**  
   Supports `1,00,000` grouping but not `1.5 lakh` / `2.5 crore`.
7. **`pricing_engine/discounts.py` & `coupons.py` — Babel formatting inside hot evaluation loop:**  
   `check_discount_eligibility` calls `format_indian_currency()` (which invokes `babel.numbers.format_currency`) every time a rule fails `min_order_amount`. In profiling `sample_order.json`, **72% of total runtime** was spent inside Babel!
8. **`pricing_engine/engine.py` — Duplicate `validate_order` / missing calculation metadata:**  
   `build_order_from_dict` parses `unit_price` and then `validate_order` re-parses it. `PricingBreakdown` lacks `calculation_id`, `calculated_at` (IST timestamp), and `config_version`.
9. **`pricing_engine/discounts.py` — Repeated sorting on every calculation:**  
   `sorted(rules, key=lambda r: (r.priority, r.rule_id))` runs on every `apply_discounts()` call instead of once at config load/validation time.
10. **`.github/workflows/tests.yml` — Missing Python 3.14 & quality gates:**  
    Tests run on `3.11`, `3.12`, `3.13` only; no lint (`ruff`), type check (`mypy`), or `--cov-fail-under=90` gate.
11. **`requirements.txt` — Unpinned dependency bounds:**  
    All packages use open `>=` ranges without lock/pinned upper bounds or security audit tooling.
12. **Low test coverage in 3 modules:**  
    `utils.py` (75%), `validators.py` (81%), `coupons.py` (82%) bring total coverage down to **87%** (below the 90% target).

### Backward Compatibility Risks

- Existing `pricing_engine` imports (`PricingEngine`, `load_config`, `Order`, `PricingBreakdown`, `ConfigValidationError`, etc.) and `config/rules.json` format **must continue to work unchanged**.
- New modules should **extend/wrap** `pricing_engine/` rather than breaking existing public signatures.
- Existing rule evaluation semantics (lower priority number = higher priority; ties by ascending `rule_id`; global `exclusive=True` blocks all other discount rules; sequential stacking on remaining amount; GST on post-discount amount) **must be preserved** for existing `rules.json` configs!
- Note on priority semantics discrepancy with prompt example: The prompt's illustrative YAML uses `priority: 100` above `90` above `80` (higher = first), whereas the **existing codebase and all 72 existing tests** use **lower number = higher priority** (`5` before `10` before `20`). Per prompt Section 7 ("Preserve the existing rule ordering semantics unless an actual defect is identified"), we **preserve lower-number-first priority** in the existing schema and explicitly document `priority_order` if a newer schema version supports declarative YAML rules!

---

## 7. Actual Baseline Test Results

Command executed (from `ngo-pricing-engine/`):

```powershell
.\.venv\Scripts\python.exe -m pytest -v --cov=pricing_engine --cov-report=term-missing
```

Result: **`72 passed in 1.76s` (0 failed, 0 skipped)**

### Baseline Coverage Table

| Module | Stmts | Miss | Cover | Missing Lines |
|---|---:|---:|---:|---|
| `pricing_engine/__init__.py` | 6 | 0 | 100% | — |
| `pricing_engine/config_loader.py` | 25 | 3 | 88% | 27, 31-32 |
| `pricing_engine/coupons.py` | 55 | 10 | 82% | 75, 95-96, 102-103, 109, 125, 130, 153-154 |
| `pricing_engine/discounts.py` | 81 | 4 | 95% | 50, 53, 102-103 |
| `pricing_engine/engine.py` | 42 | 3 | 93% | 98, 102, 106 |
| `pricing_engine/exceptions.py` | 5 | 0 | 100% | — |
| `pricing_engine/gst.py` | 37 | 3 | 92% | 29, 61, 73 |
| `pricing_engine/models.py` | 130 | 0 | 100% | — |
| `pricing_engine/utils.py` | 111 | 28 | 75% | 46, 54, 59, 62-63, 65, 67, 75-76, 99, 101, 103, 116, 120, 132-133, 142-143, 150, 175, 186, 188, 194, 207-211 |
| `pricing_engine/validators.py` | 261 | 49 | 81% | 42, 56, 62, 86, 92, 101, 105, 142, 151-152, 177, 225-226, 233, 239, 285, 320-321, 328, 334, 341, 384, 400, 405, 413, 437, 463, 475, 481-482, 490, 498-502, 517, 521, 574-575, 595-596, 601, 620-648 |
| **TOTAL** | **753** | **100** | **87%** | |

### Baseline CLI Verification (`examples/sample_order.json`)

- Command: `.\.venv\Scripts\python.exe main.py --order examples/sample_order.json`
- Exit code: `0`
- Output confirmed:
  - Original Amount: `₹1,000.00`
  - `STUDENT10` (10%): `-₹100.00`
  - `RURAL5` (5%): `-₹45.00`
  - Coupon `EDU50`: `-₹50.00`
  - Taxable Amount: `₹805.00`
  - GST (5%, `SLAB_5`): `₹40.25`
  - Final Payable Amount: `₹845.25` (Total savings: `₹195.00`)
  - Generated At: `25/12/2026 12:11:19 IST (UTC+05:30)`

---

## 8. Actual Baseline Performance & Profiling Measurements

Raw results saved in [`benchmarks/baseline/benchmark_results.json`](../benchmarks/baseline/benchmark_results.json).

- **Command:** `python benchmarks/run_benchmarks.py --phase baseline`
- **Timestamp:** `2026-12-25T12:11:47.745596+05:30`
- **Reference calculation checksum** (`unit_price=2500.00, qty=2, student, rural=True, EDU50`):
  - `subtotal=5000.00`, `total_discount_savings=875.00`, `taxable_amount=4125.00`, `gst_amount=742.50`, `final_payable_amount=4867.50`, `applied_rules=["STUDENT10", "RURAL5", "WINTER100"]`, `coupon_applied=true`.

| Workload | Count | Avg (ms) | Median (ms) | P95 (ms) | P99 (ms) | Throughput (ops/s) | Peak Mem (KB) |
|---|---:|---:|---:|---:|---:|---:|---:|
| Single calculation (cold) | 1 | 0.177200 | — | — | — | — | — |
| Config loading (`rules.json`) | 50 | 3.682610 | 3.027100 | 5.719310 | — | 269.18 | 186.26 |
| Reload-per-call (`from_config_file`) | 100 | 2.242122 | 1.794200 | 5.400700 | 8.361145 | 445.68 | — |
| Calc small (7 rules, w/ coupon) | 100 | 0.465274 | 0.432900 | 0.710385 | 1.281985 | 2,135.98 | 6.76 |
| Calc small (7 rules, w/ coupon) | 1,000 | 0.650379 | 0.514700 | 1.252885 | 2.354396 | 1,526.07 | 42.05 |
| Calc small (7 rules, w/ coupon) | 10,000 | 0.431442 | 0.374950 | 0.753530 | 1.075401 | 2,302.16 | 397.83 |
| Calc small (7 rules, no coupon) | 1,000 | 0.352498 | 0.295650 | 0.556755 | 0.749278 | 2,815.39 | 41.54 |
| Calc medium (50 rules, w/ coupon) | 1,000 | 6.424107 | 5.989800 | 8.596585 | 10.002468 | 155.55 | 60.96 |
| Calc large (250 rules, w/ coupon) | 1,000 | 62.821046 | 62.882400 | 96.064945 | 112.855619 | 15.92 | 131.83 |

*(Note: `config_loading_50x` cold start first call was `1.7775 ms`.)*

### `cProfile` Hotspot Findings

**Profile A — `sample_order.json` (`subtotal=1000.00`, 500 calculations, 469,416 calls, 0.418s total):**
1. `utils.format_indian_currency` → `babel.numbers.format_currency`: **0.301s (72.0% of total runtime)** across 2,000 calls (invoked on every `min_order_amount` rejection!).
2. `discounts.apply_discounts`: **0.359s cumulative** (mostly due to `check_discount_eligibility` calling Babel).

**Profile B — Benchmark order (`subtotal=5000.00`, 2,000 calculations, 382,001 calls, 0.758s cumtime):**
1. `utils.round_money`: **0.246s (32.5%)** across **44,000 calls** (22 calls per order), triggering 44,000 `Decimal.scaleb()` and 44,000 `get_rounding_mode()` lookups + 52,000 `quantize()` calls.
2. `discounts.apply_discounts`: **0.394s cumulative**, including 2,000 redundant `sorted()` calls on `rules`.
3. `validators.validate_order`: **0.084s cumulative**.
4. `gst.calculate_gst`: **0.076s cumulative**.
5. `coupons.evaluate_coupon`: **0.069s cumulative**.

**Key takeaway:** Eliminating repeated Babel formatting (via fast Indian currency formatting or caching) and precomputing `quantum` / `rounding_mode` + pre-sorted rules on `PricingConfig` should dramatically improve large-rule throughput without sacrificing exact `Decimal` arithmetic or changing a single paisa!

---

## 9. Risk Assessment

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Breaking existing Stage 1 `config/rules.json` or `PricingEngine` API | Medium | High | Keep `pricing_engine/` backward-compatible; run all 72 original regression tests after every phase |
| Priority order confusion (lower-first vs higher-first) | High | High | Preserve existing lower-number-first semantics; explicitly document and test |
| Rounding / precision drift during perf optimization | Low | Critical | Keep `Decimal` exclusively; compare exact reference checksums before & after |
| Python 3.14 wheel incompatibility for new packages | Medium | Medium | Prefer pure-Python or 3.14-compatible packages; verify install in `.venv` |
| No Node.js / Docker in local environment | Certain | Medium | Build clean lightweight frontend / Dockerfile with clear verification caveats; document accurately what could and could not be executed locally |
| Unauthorized edits to `main` branch | Low | Medium | Create feature branch `feature/pricing-engine-upgrade` before Phase 2 |

---

## 10. Proposed Phased Upgrade Plan

1. **Branching & Prep:** Create `feature/pricing-engine-upgrade` branch in `ngo-pricing-engine`. Preserve all existing tests and `config/rules.json`.
2. **Phase 2 — Reliability, Schema & Conflict Detection:**
   - Add JSON Schema (`config/pricing_schema.json`) + YAML safe loading (`pyyaml`, `jsonschema`).
   - Add strict unknown-field checks, file size guard, immutable config containers (`MappingProxyType`), compact lakh/crore formatter, and `decimal_places`/`rounding_mode`-aware currency formatting.
   - Add declarative safe `condition_evaluator.py` (AND/OR, region, campaign, quantity, student category, course category, date, min order — no `eval`).
   - Add `conflict_detector.py` returning structured Error/Warning/Info conflict reports with explanations & resolutions.
   - Add `exclusive_group` & `max_discount_amount` support while preserving existing global `exclusive` semantics.
3. **Phase 3 — Advanced Pricing, Coupons & GST:**
   - Extend coupons with usage limits (`max_uses`, `max_uses_per_user`), region/campaign eligibility, and clear quotation vs redemption separation.
   - Extend GST engine with CGST/SGST/IGST breakdown, place-of-supply, `exempt` vs `zero_rated`, effective dates, and illustrative disclaimers.
   - Enrich `PricingBreakdown` with `calculation_id`, `calculated_at` (IST), `config_version`, per-rule priority & calculation base, and exact-decimal JSON serialization.
4. **Phase 4 — Persistence, Versioning, Rollback, Audit & REST API:**
   - Lightweight SQLite + SQLAlchemy repository (standalone engine still runs with zero DB!).
   - Immutable config version snapshots, SHA-256 checksums, statuses (`draft`, `validated`, `active`, `archived`, `rejected`), diffs, atomic activation, rollback.
   - Append-only audit logs with actor, entity, previous/new values, IST timestamp, request ID, redaction.
   - Transactional idempotent coupon redemption enforcing `max_uses` / `max_uses_per_user`.
   - FastAPI REST layer with RBAC (admin vs viewer), OpenAPI docs, correlation IDs, CORS, rate limiting, and `/health` + `/ready`.
5. **Phase 5 — Admin Dashboard & Interactive Pricing Simulator:**
   - Serve an accessible, responsive, light/dark-mode SaaS dashboard (Overview, Calculator, Simulator with active vs draft comparison, Rules, Coupons, GST, Versions/Rollback, Audit Logs, Analytics) powered directly by the authoritative FastAPI backend (zero duplicate JS pricing math). Note: Since Node.js is absent locally, use a self-contained modern HTML/JS/CSS SPA (or React/TS build if desired) that works immediately with FastAPI without requiring Node builds in this environment—and document this architectural choice honestly.
6. **Phase 6 — Testing & Coverage (≥60 tests, ≥90% core coverage):**
   - Preserve all 72 existing tests; add unit, integration (HTTPX), property-based (Hypothesis), concurrency, conflict-detection, versioning/rollback, and security tests.
   - Generate terminal, HTML, XML, and JUnit reports; verify ≥90% coverage on core engine modules.
7. **Phase 7 — Performance Optimisation & Before/After Report:**
   - Pre-sort rules, precompute rounding quantums & compiled conditions, cache validated immutable configs by checksum, and eliminate Babel formatting overhead on hot rejection paths.
   - Rerun exact same `benchmarks/run_benchmarks.py --phase improved`, verify identical calculation checksums, and write `docs/PERFORMANCE_REPORT.md`.
8. **Phase 8 — Production Readiness (CI/CD, Docker, Security):**
   - Add `pyproject.toml`, `.env.example`, `.pre-commit-config.yaml`, `Dockerfile`, `docker-compose.yml`, `.github/workflows/ci.yml` (py 3.11–3.14, Ruff, Mypy, pytest + cov gate, YAML/JSON config check, pip-audit/bandit where available).
9. **Phase 9 — Documentation & Release Prep:**
   - Update `README.md`, `docs/design_note.md`, `CHANGELOG.md`, and write `ARCHITECTURE.md`, `CONFIGURATION_GUIDE.md`, `API_REFERENCE.md`, `PRICING_RULES.md`, `TESTING.md`, `SECURITY.md`, `ROLLBACK.md`, `IMPROVEMENTS.md`, and `REQUIREMENTS_TRACEABILITY.md`.
   - Note: Do NOT push to GitHub or publish releases without explicit user approval.
