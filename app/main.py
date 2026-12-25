"""FastAPI application factory exposing the NGO Config-Driven Pricing Engine."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from app.config import AppSettings, load_settings
from app.database import create_db_engine, init_schema, make_session_factory
from app.schemas import (
    CompareRequest,
    ConfigImportRequest,
    ConfigValidateRequest,
    CouponPatchRequest,
    CouponRedeemRequest,
    CouponUpsertRequest,
    LocaleFormatRequest,
    OrderRequest,
    RulePatchRequest,
    RuleUpsertRequest,
    SimulateRequest,
    VersionActionRequest,
)
from app.security import (
    Actor,
    SlidingWindowRateLimiter,
    get_request_id,
    require_admin,
    require_viewer,
)
from app.services.store_service import PricingStoreService
from pricing_engine.config_loader import parse_config_text
from pricing_engine.exceptions import (
    ConfigurationError,
    ConfigValidationError,
    ConflictError,
    OrderValidationError,
    PricingEngineError,
    SchemaValidationError,
)
from pricing_engine.models import Order
from pricing_engine.utils import (
    current_ist_datetime,
    format_indian_compact,
    format_indian_currency,
    format_indian_date,
    format_indian_number,
    format_ist_timestamp,
    parse_order_date,
    to_decimal,
)
from pricing_engine.validators import build_order_from_dict

STATIC_DIR = Path(__file__).resolve().parent / "static"


def _get_store(request: Request) -> PricingStoreService:
    return request.app.state.store


def _order_from_request(req: OrderRequest, config) -> Order:
    return build_order_from_dict(req.model_dump(), config)


def _error_response(status_code: int, code: str, message: str, request_id: str = "") -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "request_id": request_id}},
    )


def create_app(settings: AppSettings | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings if settings is not None else load_settings()

    db_engine = create_db_engine(cfg.database_url)
    init_schema(db_engine)
    session_factory = make_session_factory(db_engine)
    store = PricingStoreService(db_engine, session_factory, cfg.default_config_path)
    limiter = SlidingWindowRateLimiter(cfg.rate_limit_per_minute)

    app = FastAPI(
        title="NGO Config-Driven Pricing Engine API",
        version=cfg.app_version,
        description=(
            "Authoritative pricing engine, rule conflict detector, coupon redemption, "
            "configuration versioning/rollback, audit logs, and analytics API for NGO "
            "rural education drives. All monetary values use exact Decimal strings."
        ),
        docs_url="/docs" if cfg.enable_docs else None,
        redoc_url="/redoc" if cfg.enable_docs else None,
    )

    app.state.settings = cfg
    app.state.store = store
    app.state.db_engine = db_engine
    app.state.limiter = limiter

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(cfg.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Actor-Id", "X-Request-Id"],
    )

    @app.middleware("http")
    async def request_context_and_rate_limit(request: Request, call_next):
        req_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:12]}"
        request.state.request_id = req_id

        # Apply lightweight rate limiting to API endpoints.
        if request.url.path.startswith("/api/"):
            client_host = request.client.host if request.client else "unknown"
            if not limiter.allow(client_host):
                resp = _error_response(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "RATE_LIMITED",
                    "Too many requests. Please slow down and try again shortly.",
                    req_id,
                )
                resp.headers["X-Request-Id"] = req_id
                return resp

        response: Response = await call_next(request)
        response.headers["X-Request-Id"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        return response

    @app.exception_handler(OrderValidationError)
    async def _handle_order_err(request: Request, exc: OrderValidationError):
        return _error_response(422, "ORDER_VALIDATION_ERROR", str(exc), get_request_id(request))

    @app.exception_handler(ConflictError)
    async def _handle_conflict_err(request: Request, exc: ConflictError):
        return _error_response(409, "CONFIG_CONFLICT", str(exc), get_request_id(request))

    @app.exception_handler(SchemaValidationError)
    async def _handle_schema_err(request: Request, exc: SchemaValidationError):
        return _error_response(422, "SCHEMA_VALIDATION_ERROR", str(exc), get_request_id(request))

    @app.exception_handler(ConfigValidationError)
    async def _handle_cfg_val_err(request: Request, exc: ConfigValidationError):
        return _error_response(400, "CONFIGURATION_ERROR", str(exc), get_request_id(request))

    @app.exception_handler(ConfigurationError)
    async def _handle_cfg_err(request: Request, exc: ConfigurationError):
        return _error_response(400, "CONFIGURATION_ERROR", str(exc), get_request_id(request))

    @app.exception_handler(PricingEngineError)
    async def _handle_engine_err(request: Request, exc: PricingEngineError):
        return _error_response(400, "PRICING_ENGINE_ERROR", str(exc), get_request_id(request))

    # ------------------------------------------------------------------
    # Health & Static Dashboard
    # ------------------------------------------------------------------
    @app.get("/health", tags=["Health"])
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": cfg.app_version,
            "timestamp_ist": format_ist_timestamp(current_ist_datetime("Asia/Kolkata")),
        }

    @app.get("/ready", tags=["Health"])
    def ready(request: Request) -> dict[str, Any]:
        s = _get_store(request)
        return {
            "status": "ready",
            "active_config_version": s.active_version_id,
            "config_checksum": s.pricing_engine.config.checksum,
        }

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_dashboard():
        index_file = STATIC_DIR / "index.html"
        if index_file.exists():
            return FileResponse(str(index_file))
        return JSONResponse({"message": "NGO Pricing Engine API is running. Visit /docs."})

    # ------------------------------------------------------------------
    # Pricing Calculation, Simulation, Comparison & Locale Formatting
    # ------------------------------------------------------------------
    @app.post("/api/v1/pricing/calculate", tags=["Pricing"])
    def calculate_price(
        payload: OrderRequest,
        request: Request,
    ) -> dict[str, Any]:
        s = _get_store(request)
        order = _order_from_request(payload, s.pricing_engine.config)
        if order.coupon_code:
            total_uses, user_uses = s.get_coupon_usage(order.coupon_code, order.user_id)
            order = Order(
                **{
                    **order.__dict__,
                    "coupon_usage_count": total_uses,
                    "user_coupon_usage_count": user_uses,
                }
            )
        breakdown = s.pricing_engine.calculate(order)
        s.record_calculation(breakdown, record_kind="quotation")
        result = breakdown.to_dict()
        result["config_version"] = s.active_version_id
        result["formatted"] = _formatted_summary(breakdown)
        return result

    @app.post("/api/v1/pricing/simulate", tags=["Pricing"])
    def simulate_price(payload: SimulateRequest, request: Request) -> dict[str, Any]:
        """Side-effect-free pricing simulation. Never consumes coupons or records analytics."""
        s = _get_store(request)
        eng, ver_label = s.build_engine_for_version(
            version_id=payload.version_id, draft_config=payload.draft_config
        )
        order = _order_from_request(payload.order, eng.config)
        if order.coupon_code:
            total_uses, user_uses = s.get_coupon_usage(order.coupon_code, order.user_id)
            order = Order(
                **{
                    **order.__dict__,
                    "coupon_usage_count": total_uses,
                    "user_coupon_usage_count": user_uses,
                }
            )
        breakdown = eng.calculate(order)
        result = breakdown.to_dict()
        result["simulated"] = True
        result["config_version"] = ver_label
        result["formatted"] = _formatted_summary(breakdown)
        return result

    @app.post("/api/v1/pricing/compare", tags=["Pricing"])
    def compare_prices(payload: CompareRequest, request: Request) -> dict[str, Any]:
        """Compare active configuration against a draft config or saved version."""
        s = _get_store(request)
        active_order = _order_from_request(payload.order, s.pricing_engine.config)
        active_bd = s.pricing_engine.calculate(active_order)

        cand_eng, cand_label = s.build_engine_for_version(
            version_id=payload.compare_version_id, draft_config=payload.draft_config
        )
        cand_order = _order_from_request(payload.order, cand_eng.config)
        cand_bd = cand_eng.calculate(cand_order)

        discount_diff = cand_bd.total_discount_savings - active_bd.total_discount_savings
        taxable_diff = cand_bd.taxable_amount - active_bd.taxable_amount
        payable_diff = cand_bd.final_payable_amount - active_bd.final_payable_amount

        return {
            "simulated": True,
            "active_version": s.active_version_id,
            "compared_version": cand_label,
            "active": {**active_bd.to_dict(), "formatted": _formatted_summary(active_bd)},
            "proposed": {**cand_bd.to_dict(), "formatted": _formatted_summary(cand_bd)},
            "difference": {
                "discount_diff": str(discount_diff),
                "taxable_diff": str(taxable_diff),
                "final_payable_diff": str(payable_diff),
                "discount_diff_formatted": format_indian_currency(discount_diff),
                "taxable_diff_formatted": format_indian_currency(taxable_diff),
                "final_payable_diff_formatted": format_indian_currency(payable_diff),
            },
        }

    @app.post("/api/v1/locale/format", tags=["Locale"])
    def locale_format(payload: LocaleFormatRequest) -> dict[str, Any]:
        out: dict[str, Any] = {
            "timestamp_ist": format_ist_timestamp(current_ist_datetime("Asia/Kolkata")),
        }
        if payload.amount is not None:
            dec = to_decimal(payload.amount, "amount")
            out["currency"] = format_indian_currency(dec)
            out["number"] = format_indian_number(dec)
            out["compact"] = format_indian_compact(dec)
        if payload.date_iso:
            out["date_ddmmyyyy"] = format_indian_date(parse_order_date(payload.date_iso))
        return out

    # ------------------------------------------------------------------
    # Dynamic Pricing Rules Management
    # ------------------------------------------------------------------
    @app.get("/api/v1/rules", tags=["Rules"])
    def list_rules(
        request: Request,
        active: bool | None = Query(default=None),
        discount_type: str | None = Query(default=None),
        search: str | None = Query(default=None),
        _actor: Actor = Depends(require_viewer),
    ) -> dict[str, Any]:
        s = _get_store(request)
        raw_rules = s.get_active_raw_copy().get("discount_rules", [])
        items = []
        for r in raw_rules:
            if active is not None and r.get("active") is not active:
                continue
            if discount_type and str(r.get("discount_type", "")).lower() != discount_type.lower():
                continue
            if search:
                q = search.lower()
                if q not in str(r.get("rule_id", "")).lower() and q not in str(r.get("name", "")).lower():
                    continue
            items.append(r)
        return {
            "config_version": s.active_version_id,
            "total": len(items),
            "items": items,
        }

    @app.get("/api/v1/rules/{rule_id}", tags=["Rules"])
    def get_rule(rule_id: str, request: Request, _actor: Actor = Depends(require_viewer)) -> dict[str, Any]:
        s = _get_store(request)
        rid = rule_id.strip().upper()
        for r in s.get_active_raw_copy().get("discount_rules", []):
            if str(r.get("rule_id", "")).upper() == rid:
                return {"config_version": s.active_version_id, "rule": r}
        raise HTTPException(status_code=404, detail=f"Rule '{rid}' not found.")

    @app.post("/api/v1/rules", tags=["Rules"], status_code=201)
    def create_rule(
        payload: RuleUpsertRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        s = _get_store(request)
        raw = s.get_active_raw_copy()
        new_id = str(payload.rule.get("rule_id", "")).strip().upper()
        raw["discount_rules"].append(payload.rule)
        ver = s.create_version(
            raw,
            actor=actor,
            request_id=get_request_id(request),
            change_summary=payload.change_summary,
            activate=payload.activate,
            audit_action="RULE_CREATED",
        )
        s.record_rule_or_coupon_audit(
            actor=actor,
            action="RULE_CREATED",
            entity_type="discount_rule",
            entity_id=new_id or "UNKNOWN",
            previous_value=None,
            new_value=payload.rule,
            request_id=get_request_id(request),
            config_version=ver["version_id"],
            change_reason=payload.change_summary,
        )
        return ver

    @app.patch("/api/v1/rules/{rule_id}", tags=["Rules"])
    def patch_rule(
        rule_id: str,
        payload: RulePatchRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        s = _get_store(request)
        rid = rule_id.strip().upper()
        raw = s.get_active_raw_copy()
        prev_rule = None
        for r in raw["discount_rules"]:
            if str(r.get("rule_id", "")).upper() == rid:
                prev_rule = dict(r)
                r.update(payload.updates)
                new_rule = dict(r)
                break
        if prev_rule is None:
            raise HTTPException(status_code=404, detail=f"Rule '{rid}' not found.")
        ver = s.create_version(
            raw,
            actor=actor,
            request_id=get_request_id(request),
            change_summary=payload.change_summary,
            activate=payload.activate,
            audit_action="RULE_UPDATED",
        )
        s.record_rule_or_coupon_audit(
            actor=actor,
            action="RULE_UPDATED",
            entity_type="discount_rule",
            entity_id=rid,
            previous_value=prev_rule,
            new_value=new_rule,
            request_id=get_request_id(request),
            config_version=ver["version_id"],
            change_reason=payload.change_summary,
        )
        return ver

    @app.post("/api/v1/rules/{rule_id}/enable", tags=["Rules"])
    def enable_rule(
        rule_id: str,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        return patch_rule(
            rule_id,
            RulePatchRequest(updates={"active": True}, change_summary=f"Enabled rule {rule_id}", activate=True),
            request,
            actor,
        )

    @app.post("/api/v1/rules/{rule_id}/disable", tags=["Rules"])
    def disable_rule(
        rule_id: str,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        return patch_rule(
            rule_id,
            RulePatchRequest(updates={"active": False}, change_summary=f"Disabled rule {rule_id}", activate=True),
            request,
            actor,
        )

    # ------------------------------------------------------------------
    # Coupon Management & Redemption (Static routes BEFORE dynamic {id})
    # ------------------------------------------------------------------
    @app.post("/api/v1/coupons/validate", tags=["Coupons"])
    def validate_coupon_endpoint(payload: OrderRequest, request: Request) -> dict[str, Any]:
        """Validate coupon eligibility without consuming usage limits."""
        s = _get_store(request)
        order = _order_from_request(payload, s.pricing_engine.config)
        if not order.coupon_code:
            raise HTTPException(status_code=422, detail="coupon_code is required.")
        total_uses, user_uses = s.get_coupon_usage(order.coupon_code, order.user_id)
        enriched = Order(
            **{
                **order.__dict__,
                "coupon_usage_count": total_uses,
                "user_coupon_usage_count": user_uses,
            }
        )
        breakdown = s.pricing_engine.calculate(enriched)
        cr = breakdown.coupon_result
        return {
            "coupon_code": cr.coupon_code if cr else order.coupon_code,
            "valid": bool(cr and cr.applied),
            "discount_amount": str(cr.amount) if cr else "0.00",
            "reason": cr.reason if cr else "No coupon evaluated.",
            "current_total_uses": total_uses,
            "current_user_uses": user_uses,
            "simulated": True,
        }

    @app.post("/api/v1/coupons/redeem", tags=["Coupons"])
    def redeem_coupon_endpoint(
        payload: CouponRedeemRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        s = _get_store(request)
        order = _order_from_request(payload.order, s.pricing_engine.config)
        return s.redeem_coupon(
            order,
            user_id=payload.user_id,
            idempotency_key=payload.idempotency_key,
            order_reference=payload.order_reference,
            actor=actor,
            request_id=get_request_id(request),
        )

    @app.get("/api/v1/coupons", tags=["Coupons"])
    def list_coupons(request: Request, _actor: Actor = Depends(require_viewer)) -> dict[str, Any]:
        s = _get_store(request)
        raw_coupons = s.get_active_raw_copy().get("coupons", [])
        items = []
        for c in raw_coupons:
            code = str(c.get("coupon_code", "")).upper()
            total_uses, _ = s.get_coupon_usage(code)
            items.append({**c, "total_uses": total_uses})
        return {"config_version": s.active_version_id, "total": len(items), "items": items}

    @app.get("/api/v1/coupons/{coupon_code}", tags=["Coupons"])
    def get_coupon(
        coupon_code: str, request: Request, _actor: Actor = Depends(require_viewer)
    ) -> dict[str, Any]:
        s = _get_store(request)
        code = coupon_code.strip().upper()
        for c in s.get_active_raw_copy().get("coupons", []):
            if str(c.get("coupon_code", "")).upper() == code:
                total_uses, _ = s.get_coupon_usage(code)
                return {"config_version": s.active_version_id, "coupon": {**c, "total_uses": total_uses}}
        raise HTTPException(status_code=404, detail=f"Coupon '{code}' not found.")

    @app.post("/api/v1/coupons", tags=["Coupons"], status_code=201)
    def create_coupon(
        payload: CouponUpsertRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        s = _get_store(request)
        raw = s.get_active_raw_copy()
        code = str(payload.coupon.get("coupon_code", "")).strip().upper()
        raw["coupons"].append(payload.coupon)
        ver = s.create_version(
            raw,
            actor=actor,
            request_id=get_request_id(request),
            change_summary=payload.change_summary,
            activate=payload.activate,
            audit_action="COUPON_CREATED",
        )
        s.record_rule_or_coupon_audit(
            actor=actor,
            action="COUPON_CREATED",
            entity_type="coupon",
            entity_id=code or "UNKNOWN",
            previous_value=None,
            new_value=payload.coupon,
            request_id=get_request_id(request),
            config_version=ver["version_id"],
            change_reason=payload.change_summary,
        )
        return ver

    @app.patch("/api/v1/coupons/{coupon_code}", tags=["Coupons"])
    def patch_coupon(
        coupon_code: str,
        payload: CouponPatchRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        s = _get_store(request)
        code = coupon_code.strip().upper()
        raw = s.get_active_raw_copy()
        prev_c = None
        for c in raw["coupons"]:
            if str(c.get("coupon_code", "")).upper() == code:
                prev_c = dict(c)
                c.update(payload.updates)
                new_c = dict(c)
                break
        if prev_c is None:
            raise HTTPException(status_code=404, detail=f"Coupon '{code}' not found.")
        ver = s.create_version(
            raw,
            actor=actor,
            request_id=get_request_id(request),
            change_summary=payload.change_summary,
            activate=payload.activate,
            audit_action="COUPON_UPDATED",
        )
        s.record_rule_or_coupon_audit(
            actor=actor,
            action="COUPON_UPDATED",
            entity_type="coupon",
            entity_id=code,
            previous_value=prev_c,
            new_value=new_c,
            request_id=get_request_id(request),
            config_version=ver["version_id"],
            change_reason=payload.change_summary,
        )
        return ver

    # ------------------------------------------------------------------
    # Configuration Validation, Conflicts, Import & Export
    # ------------------------------------------------------------------
    @app.post("/api/v1/config/validate", tags=["Configuration"])
    def validate_config_endpoint(
        payload: ConfigValidateRequest,
        request: Request,
        _actor: Actor = Depends(require_viewer),
    ) -> dict[str, Any]:
        s = _get_store(request)
        if payload.config is not None:
            raw_obj: object = payload.config
        elif payload.content is not None:
            if len(payload.content.encode("utf-8")) > cfg.max_upload_bytes:
                raise HTTPException(status_code=413, detail="Configuration upload exceeds size limit.")
            raw_obj = parse_config_text(payload.content, fmt=payload.format, source="api-validate")
        else:
            raise HTTPException(status_code=422, detail="Provide either 'content' or 'config'.")
        report, _ = s.validate_raw_config(raw_obj)
        return report

    @app.post("/api/v1/config/import", tags=["Configuration"], status_code=201)
    def import_config_endpoint(
        payload: ConfigImportRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        s = _get_store(request)
        if payload.config is not None:
            raw_obj: object = payload.config
            src_fmt = "json"
        elif payload.content is not None:
            if len(payload.content.encode("utf-8")) > cfg.max_upload_bytes:
                raise HTTPException(status_code=413, detail="Configuration upload exceeds size limit.")
            raw_obj = parse_config_text(payload.content, fmt=payload.format, source="api-import")
            src_fmt = "yaml" if payload.format in {"yaml", "yml"} else "json"
        else:
            raise HTTPException(status_code=422, detail="Provide either 'content' or 'config'.")
        if not isinstance(raw_obj, dict):
            raise ConfigValidationError("Imported configuration must be a JSON/YAML object.")
        return s.create_version(
            raw_obj,
            actor=actor,
            request_id=get_request_id(request),
            change_summary=payload.change_summary,
            source_format=src_fmt,
            activate=payload.activate,
        )

    @app.get("/api/v1/config/export", tags=["Configuration"])
    def export_config_endpoint(
        request: Request,
        format: str = Query(default="json", pattern="^(json|yaml|yml)$"),
        _actor: Actor = Depends(require_viewer),
    ) -> Response:
        s = _get_store(request)
        exported = s.export_active_config(fmt=format)
        media = "application/x-yaml" if format in {"yaml", "yml"} else "application/json"
        return PlainTextResponse(content=exported, media_type=media)

    @app.get("/api/v1/config/active", tags=["Configuration"])
    def active_config_endpoint(
        request: Request, _actor: Actor = Depends(require_viewer)
    ) -> dict[str, Any]:
        return _get_store(request).get_active_config_info()

    @app.get("/api/v1/config/conflicts", tags=["Configuration"])
    def active_conflicts_endpoint(
        request: Request, _actor: Actor = Depends(require_viewer)
    ) -> dict[str, Any]:
        s = _get_store(request)
        report, _ = s.validate_raw_config(s.get_active_raw_copy())
        return report

    # ------------------------------------------------------------------
    # Configuration Versioning & Rollback
    # ------------------------------------------------------------------
    @app.get("/api/v1/versions", tags=["Versions"])
    def list_versions(
        request: Request,
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _actor: Actor = Depends(require_viewer),
    ) -> dict[str, Any]:
        return _get_store(request).list_versions(limit=limit, offset=offset)

    @app.get("/api/v1/versions/{version_id}", tags=["Versions"])
    def get_version(
        version_id: str, request: Request, _actor: Actor = Depends(require_viewer)
    ) -> dict[str, Any]:
        return _get_store(request).get_version(version_id, include_snapshot=True)

    @app.get("/api/v1/versions/{from_id}/diff/{to_id}", tags=["Versions"])
    def diff_versions(
        from_id: str, to_id: str, request: Request, _actor: Actor = Depends(require_viewer)
    ) -> dict[str, Any]:
        return _get_store(request).diff_versions(from_id, to_id)

    @app.post("/api/v1/versions/{version_id}/activate", tags=["Versions"])
    def activate_version(
        version_id: str,
        payload: VersionActionRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        return _get_store(request).activate_version(
            version_id,
            actor=actor,
            request_id=get_request_id(request),
            reason=payload.reason,
            is_rollback=False,
        )

    @app.post("/api/v1/versions/{version_id}/rollback", tags=["Versions"])
    def rollback_version(
        version_id: str,
        payload: VersionActionRequest,
        request: Request,
        actor: Actor = Depends(require_admin),
    ) -> dict[str, Any]:
        return _get_store(request).activate_version(
            version_id,
            actor=actor,
            request_id=get_request_id(request),
            reason=payload.reason or f"Rollback to {version_id}",
            is_rollback=True,
        )

    # ------------------------------------------------------------------
    # Audit Logs & Analytics
    # ------------------------------------------------------------------
    @app.get("/api/v1/audit-logs", tags=["Audit Logs"])
    def list_audit_logs(
        request: Request,
        action: str | None = Query(default=None),
        entity_type: str | None = Query(default=None),
        actor_id: str | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        _actor: Actor = Depends(require_viewer),
    ) -> dict[str, Any]:
        return _get_store(request).list_audit_logs(
            action=action, entity_type=entity_type, actor_id=actor_id, limit=limit, offset=offset
        )

    @app.get("/api/v1/analytics/summary", tags=["Analytics"])
    def analytics_summary(
        request: Request,
        date_from: str | None = Query(default=None),
        date_to: str | None = Query(default=None),
        product_category: str | None = Query(default=None),
        customer_type: str | None = Query(default=None),
        campaign_id: str | None = Query(default=None),
        config_version: str | None = Query(default=None),
        _actor: Actor = Depends(require_viewer),
    ) -> dict[str, Any]:
        return _get_store(request).get_analytics_summary(
            date_from=date_from,
            date_to=date_to,
            product_category=product_category,
            customer_type=customer_type,
            campaign_id=campaign_id,
            config_version=config_version,
        )

    @app.get("/api/v1/analytics/export-csv", tags=["Analytics"])
    def export_analytics_csv(
        request: Request, _actor: Actor = Depends(require_viewer)
    ) -> Response:
        csv_text = _get_store(request).export_analytics_csv()
        return Response(
            content=csv_text,
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="pricing_analytics.csv"'},
        )

    return app


def _formatted_summary(breakdown) -> dict[str, str]:
    cur = breakdown.currency_code
    loc = breakdown.locale
    dp = len(str(breakdown.subtotal).split(".")[1]) if "." in str(breakdown.subtotal) else 2
    return {
        "unit_price": format_indian_currency(breakdown.order.unit_price, cur, loc, dp),
        "subtotal": format_indian_currency(breakdown.subtotal, cur, loc, dp),
        "total_discount_savings": format_indian_currency(breakdown.total_discount_savings, cur, loc, dp),
        "taxable_amount": format_indian_currency(breakdown.taxable_amount, cur, loc, dp),
        "gst_amount": format_indian_currency(breakdown.gst_breakdown.gst_amount, cur, loc, dp),
        "final_payable_amount": format_indian_currency(breakdown.final_payable_amount, cur, loc, dp),
        "order_date": format_indian_date(breakdown.order.order_date),
        "total_discount_compact": format_indian_compact(breakdown.total_discount_savings),
        "final_payable_compact": format_indian_compact(breakdown.final_payable_amount),
    }


app = create_app()
