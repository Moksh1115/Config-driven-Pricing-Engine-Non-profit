"""Integration tests for FastAPI REST API, RBAC, versioning, rollback, audit logs, and concurrency."""

from __future__ import annotations

import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import AppSettings
from app.main import create_app

ROOT_DIR = Path(__file__).resolve().parent.parent
RULES_JSON = ROOT_DIR / "config" / "rules.json"
YAML_RULES = ROOT_DIR / "config" / "pricing_rules.yaml"

ADMIN_HEADERS = {"X-API-Key": "test-admin-key", "X-Actor-Id": "admin-001"}
VIEWER_HEADERS = {"X-API-Key": "test-viewer-key", "X-Actor-Id": "viewer-001"}


@pytest.fixture
def client(tmp_path: Path):
    db_file = tmp_path / "test_pricing.db"
    settings = AppSettings(
        app_env="testing",
        app_version="1.1.0",
        database_url=f"sqlite:///{db_file.as_posix()}",
        default_config_path=RULES_JSON,
        admin_api_key="test-admin-key",
        viewer_api_key="test-viewer-key",
        cors_origins=("http://localhost:8000",),
        max_upload_bytes=1024 * 1024,
        rate_limit_per_minute=1000,
        enable_docs=True,
    )
    app = create_app(settings)
    yield TestClient(app)
    app.state.db_engine.dispose()


def _sample_order_payload(**overrides) -> dict:
    payload = {
        "product_id": "KIT-001",
        "product_name": "Rural Education Kit",
        "product_category": "education_kits",
        "unit_price": "1000.00",
        "quantity": 1,
        "customer_type": "student",
        "rural_education_eligible": True,
        "order_date": "2026-12-22",
        "coupon_code": "EDU50",
    }
    payload.update(overrides)
    return payload


def test_health_ready_and_dashboard_served(client: TestClient) -> None:
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert "X-Request-Id" in h.headers

    r = client.get("/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "ready"

    dash = client.get("/")
    assert dash.status_code == 200
    assert "NGO Pricing Engine" in dash.text


def test_rbac_enforcement(client: TestClient) -> None:
    # Missing API key -> 401
    assert client.get("/api/v1/rules").status_code == 401
    # Invalid key -> 401
    assert client.get("/api/v1/rules", headers={"X-API-Key": "wrong"}).status_code == 401
    # Viewer can read rules and audit logs
    assert client.get("/api/v1/rules", headers=VIEWER_HEADERS).status_code == 200
    assert client.get("/api/v1/audit-logs", headers=VIEWER_HEADERS).status_code == 200
    # Viewer CANNOT modify rules or redeem coupons -> 403
    assert client.post("/api/v1/rules/STUDENT10/disable", headers=VIEWER_HEADERS).status_code == 403
    assert client.post(
        "/api/v1/coupons/redeem",
        headers=VIEWER_HEADERS,
        json={"order": _sample_order_payload(), "user_id": "u1", "idempotency_key": "idem-viewer"},
    ).status_code == 403


def test_calculate_simulate_no_side_effects_and_compare(client: TestClient) -> None:
    # Simulation must NOT increase recorded calculations count.
    sim = client.post("/api/v1/pricing/simulate", json={"order": _sample_order_payload()})
    assert sim.status_code == 200
    assert sim.json()["simulated"] is True
    assert sim.json()["final_payable_amount"] == "845.25"

    summary_before = client.get("/api/v1/analytics/summary", headers=VIEWER_HEADERS).json()
    assert summary_before["total_recorded_calculations"] == 0

    # Real calculation records quotation analytics
    calc = client.post("/api/v1/pricing/calculate", json=_sample_order_payload())
    assert calc.status_code == 200
    assert calc.json()["final_payable_amount"] == "845.25"
    assert calc.json()["formatted"]["final_payable_amount"] == "₹845.25"

    summary_after = client.get("/api/v1/analytics/summary", headers=VIEWER_HEADERS).json()
    assert summary_after["total_recorded_calculations"] == 1
    assert summary_after["committed_coupon_redemptions"] == 0

    # Compare active against draft with modified STUDENT10 = 20%
    active_raw = client.get("/api/v1/config/active", headers=VIEWER_HEADERS).json()["config"]
    draft = copy.deepcopy(active_raw)
    draft["discount_rules"][0]["value"] = "20"
    comp = client.post("/api/v1/pricing/compare", json={"order": _sample_order_payload(), "draft_config": draft})
    assert comp.status_code == 200
    assert comp.json()["active"]["final_payable_amount"] == "845.25"
    assert comp.json()["proposed"]["final_payable_amount"] == "745.50"
    assert comp.json()["difference"]["final_payable_diff"] == "-99.75"


def test_config_validation_import_yaml_invalid_rejection_and_rollback(client: TestClient) -> None:
    v1_id = client.get("/ready").json()["active_config_version"]

    # Invalid import rejected with 409 and does NOT change active version
    bad_raw = json.loads(RULES_JSON.read_text(encoding="utf-8"), parse_float=str)
    bad_raw["discount_rules"][0]["value"] = "250"
    bad_resp = client.post(
        "/api/v1/config/import",
        headers=ADMIN_HEADERS,
        json={"config": bad_raw, "activate": True, "change_summary": "Bad config"},
    )
    assert bad_resp.status_code == 409
    assert client.get("/ready").json()["active_config_version"] == v1_id

    # Valid YAML import activates cleanly
    yaml_text = YAML_RULES.read_text(encoding="utf-8")
    ok_resp = client.post(
        "/api/v1/config/import",
        headers=ADMIN_HEADERS,
        json={"content": yaml_text, "format": "yaml", "activate": True, "change_summary": "YAML v1.1"},
    )
    assert ok_resp.status_code == 201
    v2_id = ok_resp.json()["version_id"]
    assert client.get("/ready").json()["active_config_version"] == v2_id

    # Diff v1 -> v2 reports changes
    diff = client.get(f"/api/v1/versions/{v1_id}/diff/{v2_id}", headers=VIEWER_HEADERS)
    assert diff.status_code == 200
    assert diff.json()["diff"]["discount_rules"]["added"]

    # Export YAML works
    exported = client.get("/api/v1/config/export?format=yaml", headers=VIEWER_HEADERS)
    assert exported.status_code == 200
    assert "RURAL_STUDENT_20" in exported.text

    # Rollback to v1 restores v1 atomically and writes CONFIG_ROLLBACK audit entry
    rb = client.post(
        f"/api/v1/versions/{v1_id}/rollback",
        headers=ADMIN_HEADERS,
        json={"reason": "Testing rollback"},
    )
    assert rb.status_code == 200
    assert client.get("/ready").json()["active_config_version"] == v1_id

    audits = client.get("/api/v1/audit-logs?action=CONFIG_ROLLBACK", headers=VIEWER_HEADERS).json()
    assert audits["total"] == 1
    assert audits["items"][0]["entity_id"] == v1_id


def test_rules_crud_and_coupons_concurrent_redemption_idempotency(client: TestClient) -> None:
    # Disable and re-enable STUDENT10
    d_res = client.post("/api/v1/rules/STUDENT10/disable", headers=ADMIN_HEADERS)
    assert d_res.status_code == 200
    calc_no_stu = client.post("/api/v1/pricing/calculate", json=_sample_order_payload()).json()
    assert all(d["rule_id"] != "STUDENT10" for d in calc_no_stu["applied_discounts"])

    e_res = client.post("/api/v1/rules/STUDENT10/enable", headers=ADMIN_HEADERS)
    assert e_res.status_code == 200

    # Add a usage-limited coupon (max_uses=2, max_uses_per_user=1)
    c_res = client.post(
        "/api/v1/coupons",
        headers=ADMIN_HEADERS,
        json={
            "coupon": {
                "coupon_code": "STRICT2",
                "description": "Max 2 total, 1 per user",
                "calculation_type": "fixed",
                "value": "50.00",
                "min_order_amount": "100.00",
                "max_discount_amount": None,
                "start_date": "2026-01-01",
                "expiry_date": "2027-12-31",
                "active": True,
                "eligible_customer_types": [],
                "eligible_categories": [],
                "requires_rural_eligibility": False,
                "stackable_with_discounts": True,
                "max_uses": 2,
                "max_uses_per_user": 1,
            },
            "activate": True,
        },
    )
    assert c_res.status_code == 201

    # Idempotency key replay does not double-count
    order_p = _sample_order_payload(coupon_code="STRICT2")
    r1 = client.post(
        "/api/v1/coupons/redeem",
        headers=ADMIN_HEADERS,
        json={"order": order_p, "user_id": "u1", "idempotency_key": "idem-u1-order1"},
    )
    r2 = client.post(
        "/api/v1/coupons/redeem",
        headers=ADMIN_HEADERS,
        json={"order": order_p, "user_id": "u1", "idempotency_key": "idem-u1-order1"},
    )
    assert r1.status_code == 200 and r1.json()["idempotent_replay"] is False
    assert r2.status_code == 200 and r2.json()["idempotent_replay"] is True

    # Same user with different idempotency key hits per-user limit
    r_dup_user = client.post(
        "/api/v1/coupons/redeem",
        headers=ADMIN_HEADERS,
        json={"order": order_p, "user_id": "u1", "idempotency_key": "idem-u1-order2"},
    )
    assert r_dup_user.status_code == 400

    # 5 concurrent distinct users racing for the remaining 1 slot: EXACTLY 1 must win!
    def _race(idx: int) -> int:
        resp = client.post(
            "/api/v1/coupons/redeem",
            headers=ADMIN_HEADERS,
            json={"order": order_p, "user_id": f"race-user-{idx}", "idempotency_key": f"idem-race-{idx}"},
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        codes = list(pool.map(_race, range(5)))
    assert codes.count(200) == 1
    assert codes.count(400) == 4


def test_concurrent_calculations_during_config_swap(client: TestClient) -> None:
    v1_id = client.get("/ready").json()["active_config_version"]
    errors: list[Exception] = []

    def _calc_loop() -> None:
        try:
            for _ in range(15):
                resp = client.post("/api/v1/pricing/simulate", json={"order": _sample_order_payload()})
                assert resp.status_code == 200
        except Exception as exc:
            errors.append(exc)

    def _swap_loop() -> None:
        try:
            for _ in range(3):
                client.post("/api/v1/rules/RURAL5/disable", headers=ADMIN_HEADERS)
                client.post(f"/api/v1/versions/{v1_id}/rollback", headers=ADMIN_HEADERS, json={"reason": "swap"})
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_calc_loop)
    t2 = threading.Thread(target=_swap_loop)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert errors == []


def test_locale_format_and_analytics_csv_export(client: TestClient) -> None:
    fmt = client.post("/api/v1/locale/format", json={"amount": "150000", "date_iso": "2026-12-25"})
    assert fmt.status_code == 200
    assert fmt.json()["currency"] == "₹1,50,000.00"
    assert fmt.json()["compact"] == "1.5 lakh"
    assert fmt.json()["date_ddmmyyyy"] == "25/12/2026"

    client.post("/api/v1/pricing/calculate", json=_sample_order_payload())
    csv_resp = client.get("/api/v1/analytics/export-csv", headers=VIEWER_HEADERS)
    assert csv_resp.status_code == 200
    assert "calculation_id" in csv_resp.text
    assert "education_kits" in csv_resp.text
