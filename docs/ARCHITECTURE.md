# System Architecture

## 1. High-Level System Architecture

```mermaid
flowchart LR
    UI["Admin Dashboard & Simulator\n(app/static - zero pricing math)"] -->|REST + X-API-Key| API["FastAPI Backend\n(app/main.py)"]
    CLI["CLI Tool\n(main.py)"] --> CORE["Standalone Pricing Engine\n(pricing_engine/)"]
    API --> SVC["PricingStoreService\n(app/services/store_service.py)"]
    SVC --> CORE
    SVC --> DB[("SQLite (WAL Mode)\nVersions, Audit, Redemptions, Quotes")]
    CFG["Canonical Configs\n(rules.json / pricing_rules.yaml)"] --> CORE
    SCHEMA["pricing_schema.json"] --> CORE
```

> **Standalone guarantee:** `pricing_engine/` has zero dependency on FastAPI, SQLAlchemy, a database, Redis, or any frontend. It remains independently usable via Python imports or `main.py`.

## 2. Pricing Engine Component Architecture

```mermaid
flowchart TD
    L["config_loader.py\n(JSON / Safe YAML / Size Guard / Cache)"] --> V["validators.py\n(Strict Keys / Checksum / Pre-sort)"]
    L --> S["validate_against_json_schema()"]
    V --> CD["conflict_detector.py\n(ERROR / WARNING / INFO)"]
    V --> PC["PricingConfig\n(Immutable MappingProxyType)"]
    PC --> PE["engine.py\n(PricingEngine + RLock Atomic Swap)"]
    PE --> DE["discounts.py\n(Global & Group Exclusivity, Tiers)"]
    DE --> CE["condition_evaluator.py\n(Safe AND/OR/NOT Predicates)"]
    PE --> CP["coupons.py\n(Validation & Quotation Only)"]
    PE --> GS["gst.py\n(Slabs, Exempt, CGST/SGST/IGST)"]
    PE --> UT["utils.py\n(Decimal, Fast en_IN, Lakh/Crore, IST)"]
```

## 3. Pricing Calculation Flow

```mermaid
flowchart TD
    A["Order Input"] --> B["validate_order()"]
    B --> C["subtotal = round(unit_price * qty)"]
    C --> D["Evaluate & apply discount rules\n(pre-sorted, exclusive / exclusive_group / sequential)"]
    D --> E["Validate & apply optional coupon\n(quotation only, never mutates counters)"]
    E --> F["total_savings = discounts + coupon\ntaxable = max(0, subtotal - total_savings)"]
    F --> G["Calculate GST\n(exempt / zero_rated / fixed / slab + CGST/SGST/IGST)"]
    G --> H["final_payable = round(post_discount + gst)"]
    H --> I{"Reconciliation\nassertions pass?"}
    I -- No --> ERR["Raise CalculationError"]
    I -- Yes --> OUT["PricingBreakdown\n(calc_id, IST timestamp, config_version, trace)"]
```

## 4. Configuration Validation, Activation & Rollback Workflow

```mermaid
flowchart TD
    UP["Import JSON/YAML or Rule Edit"] --> PARSE["parse_config_text()\n(Exact decimal strings, <=5MB)"]
    PARSE --> VAL["Schema + Structural Validator +\nConflict Detector"]
    VAL --> ERR{"ERROR conflicts\nor schema errors?"}
    ERR -- Yes --> REJ["Persist as 'rejected'\nAudit CONFIG_REJECTED\nActive config UNCHANGED"]
    ERR -- No --> SAVE["Persist immutable snapshot\n('validated' + SHA-256 checksum)"]
    SAVE --> ACT{"Activate?"}
    ACT -- No --> DRAFT["Available for Simulation & Diff"]
    ACT -- Yes --> SWAP["DB: Archive old, mark new 'active'\nAudit CONFIG_ACTIVATED\nPricingEngine.swap_config() under RLock"]
```

## 5. Database Entity Relationships

```mermaid
erDiagram
    CONFIG_VERSIONS {
        int id PK
        string version_id UK
        string scope
        string schema_version
        text snapshot_json
        string checksum
        string status
        string created_at
        string created_by
        string activated_at
    }
    AUDIT_LOGS {
        int id PK
        string audit_id UK
        string actor_id
        string actor_role
        string action
        string entity_type
        string entity_id
        text previous_value_json
        text new_value_json
        string timestamp
        string request_id
        string configuration_version
    }
    COUPON_COUNTERS {
        string coupon_code PK
        int total_uses
        string updated_at
    }
    COUPON_REDEMPTIONS {
        int id PK
        string redemption_id UK
        string idempotency_key UK
        string coupon_code
        string user_id
        string discount_amount
        string config_version
        string redeemed_at
    }
    RECORDED_CALCULATIONS {
        int id PK
        string calculation_id UK
        string record_kind
        string product_category
        string customer_type
        string config_version
        string subtotal
        string total_discount
        string gst_amount
        string final_payable
        string calculated_at
    }
```

## 6. Key Architectural Decisions & Trade-offs

- **Three separate versions:** Application release (`1.1.0`), configuration schema (`1.0`/`1.1`), and snapshot ID (`cfg-v0001-...`).
- **Canonical config format:** JSON/YAML remains the single source of pricing rules; SQLite stores immutable snapshots, audit records, coupon counters, and analytics—never a competing rule table.
- **Zero-Node dashboard:** Because `node`/`npm` are unavailable in this environment, the SaaS admin dashboard is built as clean, dependency-free HTML/CSS/ES6 served directly by FastAPI. It contains zero authoritative pricing math.
- **Priority compatibility:** Preserves Stage 1 `priority_order: "asc"` (lower number = higher priority) by default. Configs may explicitly opt into `"desc"`.
- **SQLite WAL + serialized lock:** Ensures concurrent coupon redemptions cannot exceed `max_uses` or `max_uses_per_user` on a single node without requiring PostgreSQL or Redis.
