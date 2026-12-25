"""SQLAlchemy ORM models for config versions, audit logs, coupon redemptions, and quotes."""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class ConfigVersionRecord(Base):
    """Immutable pricing configuration snapshot with checksum and lifecycle status."""

    __tablename__ = "config_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    scope: Mapped[str] = mapped_column(String(64), nullable=False, default="default", index=True)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False, default="1.0")
    source_format: Mapped[str] = mapped_column(String(16), nullable=False, default="json")
    snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    checksum: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, index=True)
    # Status values: draft, validated, active, archived, rejected
    created_at: Mapped[str] = mapped_column(String(40), nullable=False)
    created_by: Mapped[str] = mapped_column(String(128), nullable=False)
    change_summary: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    validation_report_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    activated_at: Mapped[str | None] = mapped_column(String(40), nullable=True)
    activated_by: Mapped[str | None] = mapped_column(String(128), nullable=True)


class AuditLogRecord(Base):
    """Append-only audit trail for administrative and configuration actions."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    audit_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    actor_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False, default="system")
    action: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    previous_value_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    configuration_version: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    change_reason: Mapped[str] = mapped_column(String(512), nullable=False, default="")


class CouponCounterRecord(Base):
    """Authoritative transactional coupon usage counter."""

    __tablename__ = "coupon_counters"

    coupon_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    total_uses: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[str] = mapped_column(String(40), nullable=False)


class CouponRedemptionRecord(Base):
    """Committed idempotent coupon redemption log."""

    __tablename__ = "coupon_redemptions"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_coupon_redemption_idempotency"),
        Index("ix_coupon_redemptions_code_user", "coupon_code", "user_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    redemption_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    coupon_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    user_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    order_reference: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    discount_amount: Mapped[str] = mapped_column(String(32), nullable=False)
    config_version: Mapped[str] = mapped_column(String(64), nullable=False)
    redeemed_at: Mapped[str] = mapped_column(String(40), nullable=False, index=True)


class RecordedCalculationRecord(Base):
    """Recorded pricing quotations for analytics (distinct from simulations & committed sales)."""

    __tablename__ = "recorded_calculations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    calculation_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    record_kind: Mapped[str] = mapped_column(String(24), nullable=False, default="quotation", index=True)
    product_category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    customer_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    campaign_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    config_version: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    order_date: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    subtotal: Mapped[str] = mapped_column(String(32), nullable=False)
    total_discount: Mapped[str] = mapped_column(String(32), nullable=False)
    taxable_amount: Mapped[str] = mapped_column(String(32), nullable=False)
    gst_amount: Mapped[str] = mapped_column(String(32), nullable=False)
    final_payable: Mapped[str] = mapped_column(String(32), nullable=False)
    applied_rule_ids_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    coupon_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    coupon_applied: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    calculated_at: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
