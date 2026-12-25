"""Authoritative persistence service for versions, rollback, audit logs, coupons, and analytics.

Concurrency & consistency guarantees:
- Exactly one active ``ConfigVersionRecord`` exists per scope at any time.
- Configuration activation updates the DB record AND swaps the in-memory
  ``PricingEngine`` atomically only after full validation passes.
- Audit log rows are strictly append-only (no update/delete API) and committed
  atomically in the same transaction as the state change they record.
- Coupon redemption runs inside a serialized lock + ``BEGIN IMMEDIATE`` SQLite
  transaction with unique ``idempotency_key`` enforcement so concurrent requests
  cannot exceed ``max_uses`` or ``max_uses_per_user``.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import threading
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.db_models import (
    AuditLogRecord,
    ConfigVersionRecord,
    CouponCounterRecord,
    CouponRedemptionRecord,
    RecordedCalculationRecord,
)
from app.security import Actor, redact_sensitive
from pricing_engine.config_loader import (
    compute_config_checksum,
    export_config_text,
    load_json_exact,
    load_yaml_exact,
    validate_against_json_schema,
)
from pricing_engine.conflict_detector import detect_conflicts
from pricing_engine.engine import PricingEngine
from pricing_engine.exceptions import (
    ConfigValidationError,
    ConflictError,
    PricingEngineError,
)
from pricing_engine.models import Order, PricingBreakdown, PricingConfig
from pricing_engine.utils import current_ist_datetime, round_money, to_decimal
from pricing_engine.validators import validate_config_dict


def _now_ist_iso() -> str:
    return current_ist_datetime("Asia/Kolkata").isoformat()


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def compute_config_diff(old_raw: dict[str, Any], new_raw: dict[str, Any]) -> dict[str, Any]:
    """Compare two raw configuration dicts and report added, removed, and modified entries."""
    def _diff_list(key: str, id_field: str) -> dict[str, Any]:
        old_map = {
            str(item.get(id_field, "")).upper(): item
            for item in old_raw.get(key, [])
            if isinstance(item, dict)
        }
        new_map = {
            str(item.get(id_field, "")).upper(): item
            for item in new_raw.get(key, [])
            if isinstance(item, dict)
        }
        added = sorted(k for k in new_map if k not in old_map)
        removed = sorted(k for k in old_map if k not in new_map)
        modified: list[dict[str, Any]] = []
        for k in sorted(set(old_map) & set(new_map)):
            if old_map[k] != new_map[k]:
                changed_fields = sorted(
                    f
                    for f in set(old_map[k]) | set(new_map[k])
                    if old_map[k].get(f) != new_map[k].get(f)
                )
                modified.append({"id": k, "changed_fields": changed_fields})
        return {"added": added, "removed": removed, "modified": modified}

    return {
        "discount_rules": _diff_list("discount_rules", "rule_id"),
        "coupons": _diff_list("coupons", "coupon_code"),
        "gst_slabs": _diff_list("gst_slabs", "slab_id"),
        "category_tax_mappings": _diff_list("category_tax_mappings", "category"),
        "global_settings_changed": old_raw.get("global_settings") != new_raw.get("global_settings"),
    }


class PricingStoreService:
    """Thread-safe coordinator uniting DB persistence with the standalone PricingEngine."""

    def __init__(
        self,
        engine: Engine,
        session_factory: sessionmaker[Session],
        default_config_path: Path,
    ) -> None:
        self._db_engine = engine
        self._session_factory = session_factory
        self._default_config_path = default_config_path
        self._redeem_lock = threading.Lock()
        self._active_version_id: str = ""
        self._active_raw: dict[str, Any] = {}
        self._pricing_engine: PricingEngine | None = None
        self.bootstrap()

    @property
    def active_version_id(self) -> str:
        return self._active_version_id

    @property
    def pricing_engine(self) -> PricingEngine:
        if self._pricing_engine is None:
            raise PricingEngineError("Pricing engine is not initialized.")
        return self._pricing_engine

    def bootstrap(self) -> None:
        """Load the active config version from DB, or seed initial snapshot from disk."""
        with self._session_factory() as session:
            active = session.execute(
                select(ConfigVersionRecord).where(ConfigVersionRecord.status == "active")
            ).scalars().first()
            if active is not None:
                raw = json.loads(active.snapshot_json, parse_float=str)
                cfg = validate_config_dict(raw)
                self._active_version_id = active.version_id
                self._active_raw = raw
                self._pricing_engine = PricingEngine(cfg)
                return

        # Seed version 1 from default config file.
        path = self._default_config_path
        if path.suffix.lower() in {".yaml", ".yml"}:
            raw_obj = load_yaml_exact(path)
            src_fmt = "yaml"
        else:
            raw_obj = load_json_exact(path)
            src_fmt = "json"
        if not isinstance(raw_obj, dict):
            raise ConfigValidationError("Default configuration must be an object.")
        actor = Actor(actor_id="system-bootstrap", role="admin")
        rec = self.create_version(
            raw_obj,
            actor=actor,
            request_id="bootstrap",
            change_summary=f"Initial seed from {path.name}",
            source_format=src_fmt,
            activate=True,
        )
        self._active_version_id = rec["version_id"]

    def _next_version_id(self, session: Session) -> str:
        count = session.execute(select(func.count(ConfigVersionRecord.id))).scalar_one()
        return f"cfg-v{count + 1:04d}-{uuid.uuid4().hex[:6]}"

    def _append_audit(
        self,
        session: Session,
        *,
        actor: Actor,
        action: str,
        entity_type: str,
        entity_id: str,
        previous_value: Any = None,
        new_value: Any = None,
        request_id: str = "",
        config_version: str = "",
        change_reason: str = "",
    ) -> None:
        session.add(
            AuditLogRecord(
                audit_id=f"aud_{uuid.uuid4().hex[:16]}",
                actor_id=actor.actor_id,
                actor_role=actor.role,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                previous_value_json=_dumps(redact_sensitive(previous_value))
                if previous_value is not None
                else None,
                new_value_json=_dumps(redact_sensitive(new_value)) if new_value is not None else None,
                timestamp=_now_ist_iso(),
                request_id=request_id or f"req_{uuid.uuid4().hex[:12]}",
                configuration_version=config_version or self._active_version_id,
                change_reason=change_reason[:512],
            )
        )

    def validate_raw_config(self, raw_data: object) -> tuple[dict[str, Any], PricingConfig | None]:
        """Run JSON Schema, structural validator, and conflict detector on raw data."""
        report = detect_conflicts(raw_data)
        schema_errors: list[str] = []
        validated_cfg: PricingConfig | None = None
        if isinstance(raw_data, dict):
            try:
                validate_against_json_schema(raw_data)
            except PricingEngineError as exc:
                schema_errors.append(str(exc))
            if not report.has_errors and not schema_errors:
                try:
                    validated_cfg = validate_config_dict(raw_data)
                except PricingEngineError as exc:
                    schema_errors.append(str(exc))
        result = {
            "valid": (not report.has_errors) and (not schema_errors) and (validated_cfg is not None),
            "can_activate": (not report.has_errors) and (not schema_errors) and (validated_cfg is not None),
            "schema_errors": schema_errors,
            "checksum": compute_config_checksum(raw_data) if isinstance(raw_data, dict) else "",
            "schema_version": str(raw_data.get("schema_version", "1.0")) if isinstance(raw_data, dict) else "",
            "conflict_report": report.to_dict(),
        }
        return result, validated_cfg

    def _serialize_version(self, rec: ConfigVersionRecord, include_snapshot: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version_id": rec.version_id,
            "scope": rec.scope,
            "schema_version": rec.schema_version,
            "source_format": rec.source_format,
            "checksum": rec.checksum,
            "status": rec.status,
            "created_at": rec.created_at,
            "created_by": rec.created_by,
            "change_summary": rec.change_summary,
            "activated_at": rec.activated_at,
            "activated_by": rec.activated_by,
            "validation_report": json.loads(rec.validation_report_json or "{}"),
        }
        if include_snapshot:
            payload["config"] = json.loads(rec.snapshot_json, parse_float=str)
        return payload

    def get_active_config_info(self) -> dict[str, Any]:
        with self._session_factory() as session:
            active = session.execute(
                select(ConfigVersionRecord).where(ConfigVersionRecord.version_id == self._active_version_id)
            ).scalars().first()
            if active is None:
                raise PricingEngineError("No active configuration version found.")
            return self._serialize_version(active, include_snapshot=True)

    def get_active_raw_copy(self) -> dict[str, Any]:
        return copy.deepcopy(self._active_raw)

    def export_active_config(self, fmt: str = "json") -> str:
        return export_config_text(self._active_raw, fmt=fmt)

    def create_version(
        self,
        raw_config: dict[str, Any],
        *,
        actor: Actor,
        request_id: str,
        change_summary: str,
        source_format: str = "json",
        activate: bool = False,
        audit_action: str = "CONFIG_IMPORTED",
    ) -> dict[str, Any]:
        """Validate and persist a new immutable configuration version snapshot."""
        validation, validated_cfg = self.validate_raw_config(raw_config)
        now = _now_ist_iso()
        checksum = validation["checksum"]
        is_valid = bool(validation["valid"])

        if activate and not is_valid:
            msg = "; ".join(validation["schema_errors"]) or "Configuration contains blocking ERROR conflicts."
            # Persist rejected attempt for traceability without touching active config.
            with self._session_factory() as session:
                vid = self._next_version_id(session)
                rec = ConfigVersionRecord(
                    version_id=vid,
                    scope="default",
                    schema_version=str(raw_config.get("schema_version", "1.0")),
                    source_format=source_format,
                    snapshot_json=_dumps(raw_config),
                    checksum=checksum,
                    status="rejected",
                    created_at=now,
                    created_by=actor.actor_id,
                    change_summary=change_summary,
                    validation_report_json=_dumps(validation),
                )
                session.add(rec)
                self._append_audit(
                    session,
                    actor=actor,
                    action="CONFIG_REJECTED",
                    entity_type="config_version",
                    entity_id=vid,
                    new_value={"status": "rejected", "errors": validation["schema_errors"]},
                    request_id=request_id,
                    config_version=self._active_version_id,
                    change_reason=change_summary or msg,
                )
                session.commit()
            raise ConflictError(f"Cannot activate invalid configuration: {msg}")

        status = "validated" if is_valid else "rejected"
        with self._session_factory() as session:
            vid = self._next_version_id(session)
            prev_active_id = self._active_version_id

            if activate and validated_cfg is not None:
                prev_active = session.execute(
                    select(ConfigVersionRecord).where(ConfigVersionRecord.status == "active")
                ).scalars().all()
                for old in prev_active:
                    old.status = "archived"
                status = "active"

            rec = ConfigVersionRecord(
                version_id=vid,
                scope="default",
                schema_version=validated_cfg.schema_version if validated_cfg else str(raw_config.get("schema_version", "1.0")),
                source_format=source_format,
                snapshot_json=_dumps(raw_config),
                checksum=checksum,
                status=status,
                created_at=now,
                created_by=actor.actor_id,
                change_summary=change_summary,
                validation_report_json=_dumps(validation),
                activated_at=now if status == "active" else None,
                activated_by=actor.actor_id if status == "active" else None,
            )
            session.add(rec)
            self._append_audit(
                session,
                actor=actor,
                action="CONFIG_ACTIVATED" if status == "active" else audit_action,
                entity_type="config_version",
                entity_id=vid,
                previous_value={"active_version": prev_active_id} if prev_active_id else None,
                new_value={"version_id": vid, "status": status, "checksum": checksum},
                request_id=request_id,
                config_version=vid,
                change_reason=change_summary,
            )
            session.commit()
            session.refresh(rec)

            if status == "active" and validated_cfg is not None:
                if self._pricing_engine is None:
                    self._pricing_engine = PricingEngine(validated_cfg)
                else:
                    self._pricing_engine.swap_config(validated_cfg)
                self._active_version_id = vid
                self._active_raw = copy.deepcopy(raw_config)

            return self._serialize_version(rec, include_snapshot=False)

    def activate_version(
        self, version_id: str, *, actor: Actor, request_id: str, reason: str = "", is_rollback: bool = False
    ) -> dict[str, Any]:
        """Atomically activate (or roll back to) an existing validated version snapshot."""
        with self._session_factory() as session:
            target = session.execute(
                select(ConfigVersionRecord).where(ConfigVersionRecord.version_id == version_id)
            ).scalars().first()
            if target is None:
                raise PricingEngineError(f"Configuration version '{version_id}' not found.")
            if target.status == "rejected":
                raise ConflictError(f"Cannot activate rejected version '{version_id}'.")

            raw = json.loads(target.snapshot_json, parse_float=str)
            validation, validated_cfg = self.validate_raw_config(raw)
            if not validation["valid"] or validated_cfg is None:
                raise ConflictError(
                    f"Version '{version_id}' failed re-validation and cannot be activated."
                )

            prev_active_id = self._active_version_id
            prev_active = session.execute(
                select(ConfigVersionRecord).where(ConfigVersionRecord.status == "active")
            ).scalars().all()
            for old in prev_active:
                if old.version_id != version_id:
                    old.status = "archived"

            now = _now_ist_iso()
            target.status = "active"
            target.activated_at = now
            target.activated_by = actor.actor_id
            self._append_audit(
                session,
                actor=actor,
                action="CONFIG_ROLLBACK" if is_rollback else "CONFIG_ACTIVATED",
                entity_type="config_version",
                entity_id=version_id,
                previous_value={"active_version": prev_active_id},
                new_value={"active_version": version_id, "checksum": target.checksum},
                request_id=request_id,
                config_version=version_id,
                change_reason=reason or ("Rollback" if is_rollback else "Manual activation"),
            )
            session.commit()
            session.refresh(target)

            self.pricing_engine.swap_config(validated_cfg)
            self._active_version_id = version_id
            self._active_raw = raw
            return self._serialize_version(target, include_snapshot=False)

    def list_versions(self, limit: int = 50, offset: int = 0) -> dict[str, Any]:
        with self._session_factory() as session:
            total = session.execute(select(func.count(ConfigVersionRecord.id))).scalar_one()
            rows = (
                session.execute(
                    select(ConfigVersionRecord)
                    .order_by(ConfigVersionRecord.id.desc())
                    .limit(limit)
                    .offset(offset)
                )
                .scalars()
                .all()
            )
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": [self._serialize_version(r) for r in rows],
            }

    def get_version(self, version_id: str, include_snapshot: bool = True) -> dict[str, Any]:
        with self._session_factory() as session:
            row = session.execute(
                select(ConfigVersionRecord).where(ConfigVersionRecord.version_id == version_id)
            ).scalars().first()
            if row is None:
                raise PricingEngineError(f"Configuration version '{version_id}' not found.")
            return self._serialize_version(row, include_snapshot=include_snapshot)

    def diff_versions(self, from_version_id: str, to_version_id: str) -> dict[str, Any]:
        v1 = self.get_version(from_version_id, include_snapshot=True)
        v2 = self.get_version(to_version_id, include_snapshot=True)
        return {
            "from_version": from_version_id,
            "to_version": to_version_id,
            "diff": compute_config_diff(v1["config"], v2["config"]),
        }

    def build_engine_for_version(
        self, version_id: str | None = None, draft_config: dict[str, Any] | None = None
    ) -> tuple[PricingEngine, str]:
        """Return a side-effect-free ``PricingEngine`` for a version or draft payload."""
        if draft_config is not None:
            validation, cfg = self.validate_raw_config(draft_config)
            if not validation["valid"] or cfg is None:
                msg = "; ".join(validation["schema_errors"]) or "Draft configuration has ERROR conflicts."
                raise ConflictError(msg)
            return PricingEngine(cfg), str(draft_config.get("metadata", {}).get("version", "draft"))
        if version_id is not None and version_id != self._active_version_id:
            ver = self.get_version(version_id, include_snapshot=True)
            cfg = validate_config_dict(ver["config"])
            return PricingEngine(cfg), version_id
        return self.pricing_engine, self._active_version_id

    def get_coupon_usage(self, coupon_code: str, user_id: str | None = None) -> tuple[int, int]:
        """Read authoritative committed redemption counts for coupon & user."""
        code = coupon_code.strip().upper()
        with self._session_factory() as session:
            counter = session.get(CouponCounterRecord, code)
            total = counter.total_uses if counter else 0
            per_user = 0
            if user_id:
                per_user = session.execute(
                    select(func.count(CouponRedemptionRecord.id)).where(
                        CouponRedemptionRecord.coupon_code == code,
                        CouponRedemptionRecord.user_id == user_id.strip(),
                    )
                ).scalar_one()
            return total, per_user

    def record_calculation(
        self, breakdown: PricingBreakdown, *, campaign_id: str | None = None, record_kind: str = "quotation"
    ) -> None:
        """Persist a quotation record for analytics (never called during simulation)."""
        with self._session_factory() as session:
            session.add(
                RecordedCalculationRecord(
                    calculation_id=breakdown.calculation_id,
                    record_kind=record_kind,
                    product_category=breakdown.order.product_category,
                    customer_type=breakdown.order.customer_type,
                    campaign_id=campaign_id or breakdown.order.campaign_id,
                    config_version=self._active_version_id,
                    order_date=breakdown.order.order_date.isoformat(),
                    subtotal=str(breakdown.subtotal),
                    total_discount=str(breakdown.total_discount_savings),
                    taxable_amount=str(breakdown.taxable_amount),
                    gst_amount=str(breakdown.gst_breakdown.gst_amount),
                    final_payable=str(breakdown.final_payable_amount),
                    applied_rule_ids_json=_dumps([d.rule_id for d in breakdown.applied_discounts]),
                    coupon_code=breakdown.coupon_result.coupon_code if breakdown.coupon_result else None,
                    coupon_applied=bool(breakdown.coupon_result and breakdown.coupon_result.applied),
                    calculated_at=breakdown.calculated_at or _now_ist_iso(),
                )
            )
            session.commit()

    def redeem_coupon(
        self,
        order: Order,
        *,
        user_id: str,
        idempotency_key: str,
        order_reference: str,
        actor: Actor,
        request_id: str,
    ) -> dict[str, Any]:
        """Transactionally validate and redeem a coupon with idempotency protection."""
        if not order.coupon_code:
            raise PricingEngineError("coupon_code is required for coupon redemption.")
        code = order.coupon_code.strip().upper()
        norm_user = user_id.strip()

        with self._redeem_lock:
            with self._session_factory() as session:
                if self._db_engine.dialect.name == "sqlite":
                    session.execute(text("BEGIN IMMEDIATE"))

                # Idempotency check: return prior committed result for duplicate key.
                existing = session.execute(
                    select(CouponRedemptionRecord).where(
                        CouponRedemptionRecord.idempotency_key == idempotency_key
                    )
                ).scalars().first()
                if existing is not None:
                    return {
                        "idempotent_replay": True,
                        "redemption_id": existing.redemption_id,
                        "coupon_code": existing.coupon_code,
                        "user_id": existing.user_id,
                        "discount_amount": existing.discount_amount,
                        "config_version": existing.config_version,
                        "redeemed_at": existing.redeemed_at,
                    }

                counter = session.get(CouponCounterRecord, code)
                total_uses = counter.total_uses if counter else 0
                user_uses = session.execute(
                    select(func.count(CouponRedemptionRecord.id)).where(
                        CouponRedemptionRecord.coupon_code == code,
                        CouponRedemptionRecord.user_id == norm_user,
                    )
                ).scalar_one()

                enriched_order = Order(
                    product_id=order.product_id,
                    product_name=order.product_name,
                    product_category=order.product_category,
                    unit_price=order.unit_price,
                    quantity=order.quantity,
                    customer_type=order.customer_type,
                    rural_education_eligible=order.rural_education_eligible,
                    order_date=order.order_date,
                    coupon_code=code,
                    region=order.region,
                    place_of_supply=order.place_of_supply,
                    campaign_id=order.campaign_id,
                    user_id=norm_user,
                    tax_exempt=order.tax_exempt,
                    coupon_usage_count=total_uses,
                    user_coupon_usage_count=user_uses,
                )
                breakdown = self.pricing_engine.calculate(enriched_order)
                if breakdown.coupon_result is None or not breakdown.coupon_result.applied:
                    reason = (
                        breakdown.coupon_result.reason
                        if breakdown.coupon_result
                        else "Coupon was not applied."
                    )
                    session.rollback()
                    raise PricingEngineError(reason)

                now = _now_ist_iso()
                redemption_id = f"red_{uuid.uuid4().hex[:16]}"
                if counter is None:
                    session.add(
                        CouponCounterRecord(coupon_code=code, total_uses=1, updated_at=now)
                    )
                else:
                    counter.total_uses += 1
                    counter.updated_at = now

                session.add(
                    CouponRedemptionRecord(
                        redemption_id=redemption_id,
                        idempotency_key=idempotency_key,
                        coupon_code=code,
                        user_id=norm_user,
                        order_reference=order_reference,
                        discount_amount=str(breakdown.coupon_result.amount),
                        config_version=self._active_version_id,
                        redeemed_at=now,
                    )
                )
                self._append_audit(
                    session,
                    actor=actor,
                    action="COUPON_REDEEMED",
                    entity_type="coupon",
                    entity_id=code,
                    previous_value={"total_uses": total_uses},
                    new_value={
                        "total_uses": total_uses + 1,
                        "redemption_id": redemption_id,
                        "discount_amount": str(breakdown.coupon_result.amount),
                    },
                    request_id=request_id,
                    config_version=self._active_version_id,
                    change_reason=f"Order ref: {order_reference or 'N/A'}",
                )
                try:
                    session.commit()
                except IntegrityError:
                    session.rollback()
                    replay = session.execute(
                        select(CouponRedemptionRecord).where(
                            CouponRedemptionRecord.idempotency_key == idempotency_key
                        )
                    ).scalars().first()
                    if replay is None:
                        raise
                    return {
                        "idempotent_replay": True,
                        "redemption_id": replay.redemption_id,
                        "coupon_code": replay.coupon_code,
                        "user_id": replay.user_id,
                        "discount_amount": replay.discount_amount,
                        "config_version": replay.config_version,
                        "redeemed_at": replay.redeemed_at,
                    }

                return {
                    "idempotent_replay": False,
                    "redemption_id": redemption_id,
                    "coupon_code": code,
                    "user_id": norm_user,
                    "discount_amount": str(breakdown.coupon_result.amount),
                    "total_uses_now": total_uses + 1,
                    "config_version": self._active_version_id,
                    "redeemed_at": now,
                    "pricing_breakdown": breakdown.to_dict(),
                }

    def list_audit_logs(
        self,
        *,
        action: str | None = None,
        entity_type: str | None = None,
        actor_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with self._session_factory() as session:
            stmt = select(AuditLogRecord)
            count_stmt = select(func.count(AuditLogRecord.id))
            if action:
                stmt = stmt.where(AuditLogRecord.action == action.strip().upper())
                count_stmt = count_stmt.where(AuditLogRecord.action == action.strip().upper())
            if entity_type:
                stmt = stmt.where(AuditLogRecord.entity_type == entity_type.strip().lower())
                count_stmt = count_stmt.where(AuditLogRecord.entity_type == entity_type.strip().lower())
            if actor_id:
                stmt = stmt.where(AuditLogRecord.actor_id == actor_id.strip())
                count_stmt = count_stmt.where(AuditLogRecord.actor_id == actor_id.strip())

            total = session.execute(count_stmt).scalar_one()
            rows = (
                session.execute(stmt.order_by(AuditLogRecord.id.desc()).limit(limit).offset(offset))
                .scalars()
                .all()
            )
            return {
                "total": total,
                "limit": limit,
                "offset": offset,
                "items": [
                    {
                        "audit_id": r.audit_id,
                        "actor_id": r.actor_id,
                        "actor_role": r.actor_role,
                        "action": r.action,
                        "entity_type": r.entity_type,
                        "entity_id": r.entity_id,
                        "previous_value": json.loads(r.previous_value_json) if r.previous_value_json else None,
                        "new_value": json.loads(r.new_value_json) if r.new_value_json else None,
                        "timestamp": r.timestamp,
                        "request_id": r.request_id,
                        "configuration_version": r.configuration_version,
                        "change_reason": r.change_reason,
                    }
                    for r in rows
                ],
            }

    def record_rule_or_coupon_audit(
        self,
        *,
        actor: Actor,
        action: str,
        entity_type: str,
        entity_id: str,
        previous_value: Any,
        new_value: Any,
        request_id: str,
        config_version: str,
        change_reason: str,
    ) -> None:
        with self._session_factory() as session:
            self._append_audit(
                session,
                actor=actor,
                action=action,
                entity_type=entity_type,
                entity_id=entity_id,
                previous_value=previous_value,
                new_value=new_value,
                request_id=request_id,
                config_version=config_version,
                change_reason=change_reason,
            )
            session.commit()

    def get_analytics_summary(
        self,
        *,
        date_from: str | None = None,
        date_to: str | None = None,
        product_category: str | None = None,
        customer_type: str | None = None,
        campaign_id: str | None = None,
        config_version: str | None = None,
    ) -> dict[str, Any]:
        """Aggregate actual recorded quotations and committed coupon redemptions."""
        with self._session_factory() as session:
            stmt = select(RecordedCalculationRecord)
            if date_from:
                stmt = stmt.where(RecordedCalculationRecord.order_date >= date_from)
            if date_to:
                stmt = stmt.where(RecordedCalculationRecord.order_date <= date_to)
            if product_category:
                stmt = stmt.where(
                    RecordedCalculationRecord.product_category == product_category.strip().lower()
                )
            if customer_type:
                stmt = stmt.where(
                    RecordedCalculationRecord.customer_type == customer_type.strip().lower()
                )
            if campaign_id:
                stmt = stmt.where(
                    RecordedCalculationRecord.campaign_id == campaign_id.strip().lower()
                )
            if config_version:
                stmt = stmt.where(RecordedCalculationRecord.config_version == config_version.strip())

            rows = session.execute(stmt).scalars().all()
            total_discount = Decimal("0.00")
            total_gst = Decimal("0.00")
            total_payable = Decimal("0.00")
            rule_counts: Counter[str] = Counter()
            daily_counts: Counter[str] = Counter()
            coupon_quote_counts: Counter[str] = Counter()

            for r in rows:
                total_discount += to_decimal(r.total_discount)
                total_gst += to_decimal(r.gst_amount)
                total_payable += to_decimal(r.final_payable)
                daily_counts[r.order_date] += 1
                for rid in json.loads(r.applied_rule_ids_json or "[]"):
                    rule_counts[rid] += 1
                if r.coupon_applied and r.coupon_code:
                    coupon_quote_counts[r.coupon_code] += 1

            n = len(rows)
            avg_discount = round_money(total_discount / Decimal(n)) if n > 0 else Decimal("0.00")

            redemptions = session.execute(select(CouponCounterRecord)).scalars().all()
            total_redemptions = sum(c.total_uses for c in redemptions)
            redemption_map = {c.coupon_code: c.total_uses for c in redemptions}

            cfg = self.pricing_engine.config
            active_rules_count = sum(1 for rule in cfg.discount_rules if rule.active)
            active_coupons_count = sum(1 for c in cfg.coupons.values() if c.active)

            return {
                "data_note": (
                    "Totals reflect recorded quotations and committed coupon redemptions only. "
                    "Simulated quotations are excluded. Recorded GST amounts are NOT statutory tax collected."
                ),
                "total_recorded_calculations": n,
                "total_recorded_discounts": str(round_money(total_discount)),
                "average_discount_amount": str(avg_discount),
                "total_recorded_gst": str(round_money(total_gst)),
                "total_quoted_payable": str(round_money(total_payable)),
                "active_pricing_rules": active_rules_count,
                "total_pricing_rules": len(cfg.discount_rules),
                "active_coupons": active_coupons_count,
                "total_coupons": len(cfg.coupons),
                "committed_coupon_redemptions": total_redemptions,
                "coupon_redemptions_by_code": redemption_map,
                "coupon_quotation_usage": dict(coupon_quote_counts.most_common(10)),
                "most_applied_rules": [
                    {"rule_id": rid, "count": cnt} for rid, cnt in rule_counts.most_common(10)
                ],
                "calculations_by_date": [
                    {"date": d, "count": c} for d, c in sorted(daily_counts.items())
                ],
                "current_config_version": self._active_version_id,
            }

    def export_analytics_csv(self) -> str:
        """Export recorded quotation records as CSV."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "calculation_id",
                "record_kind",
                "order_date",
                "product_category",
                "customer_type",
                "campaign_id",
                "config_version",
                "subtotal",
                "total_discount",
                "taxable_amount",
                "gst_amount",
                "final_payable",
                "coupon_code",
                "coupon_applied",
                "calculated_at",
            ]
        )
        with self._session_factory() as session:
            rows = (
                session.execute(
                    select(RecordedCalculationRecord).order_by(RecordedCalculationRecord.id.desc())
                )
                .scalars()
                .all()
            )
            for r in rows:
                writer.writerow(
                    [
                        r.calculation_id,
                        r.record_kind,
                        r.order_date,
                        r.product_category,
                        r.customer_type,
                        r.campaign_id or "",
                        r.config_version,
                        r.subtotal,
                        r.total_discount,
                        r.taxable_amount,
                        r.gst_amount,
                        r.final_payable,
                        r.coupon_code or "",
                        r.coupon_applied,
                        r.calculated_at,
                    ]
                )
        return buf.getvalue()
