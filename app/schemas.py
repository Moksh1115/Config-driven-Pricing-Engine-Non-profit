"""Pydantic v2 request and response schemas for the REST API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class OrderRequest(BaseModel):
    """Input order schema. Pass exact decimal strings for ``unit_price``."""

    model_config = ConfigDict(extra="forbid")

    product_id: str = Field(..., min_length=1, max_length=128)
    product_name: str = Field(..., min_length=1, max_length=256)
    product_category: str = Field(..., min_length=1, max_length=64)
    unit_price: str | int = Field(..., description="Exact INR amount as decimal string or integer.")
    quantity: int = Field(..., ge=1)
    customer_type: str = Field(..., min_length=1, max_length=64)
    rural_education_eligible: bool = False
    order_date: str = Field(..., description="ISO YYYY-MM-DD or Indian DD/MM/YYYY date.")
    coupon_code: str | None = None
    region: str | None = None
    place_of_supply: str | None = None
    campaign_id: str | None = None
    user_id: str | None = None
    tax_exempt: bool = False


class SimulateRequest(BaseModel):
    """Side-effect-free simulation request supporting optional version override."""

    model_config = ConfigDict(extra="forbid")

    order: OrderRequest
    version_id: str | None = None
    draft_config: dict[str, Any] | None = None


class CompareRequest(BaseModel):
    """Compare active config against a draft config or another saved version."""

    model_config = ConfigDict(extra="forbid")

    order: OrderRequest
    compare_version_id: str | None = None
    draft_config: dict[str, Any] | None = None


class RuleUpsertRequest(BaseModel):
    """Create or update a discount rule inside a new draft/activated version."""

    model_config = ConfigDict(extra="forbid")

    rule: dict[str, Any]
    change_summary: str = Field(default="Rule update via API", max_length=512)
    activate: bool = False


class RulePatchRequest(BaseModel):
    """Patch fields of an existing discount rule."""

    model_config = ConfigDict(extra="forbid")

    updates: dict[str, Any]
    change_summary: str = Field(default="Rule modified via API", max_length=512)
    activate: bool = False


class CouponUpsertRequest(BaseModel):
    """Create a coupon definition."""

    model_config = ConfigDict(extra="forbid")

    coupon: dict[str, Any]
    change_summary: str = Field(default="Coupon created via API", max_length=512)
    activate: bool = False


class CouponPatchRequest(BaseModel):
    """Patch fields of an existing coupon."""

    model_config = ConfigDict(extra="forbid")

    updates: dict[str, Any]
    change_summary: str = Field(default="Coupon updated via API", max_length=512)
    activate: bool = False


class CouponRedeemRequest(BaseModel):
    """Transactional, idempotent coupon redemption request."""

    model_config = ConfigDict(extra="forbid")

    order: OrderRequest
    user_id: str = Field(..., min_length=1, max_length=128)
    idempotency_key: str = Field(..., min_length=4, max_length=128)
    order_reference: str = Field(default="", max_length=128)


class ConfigValidateRequest(BaseModel):
    """Validate raw JSON or YAML configuration content."""

    model_config = ConfigDict(extra="forbid")

    content: str | None = None
    format: str = Field(default="auto", pattern="^(auto|json|yaml|yml)$")
    config: dict[str, Any] | None = None


class ConfigImportRequest(BaseModel):
    """Import configuration text or dict as a new draft or validated version."""

    model_config = ConfigDict(extra="forbid")

    content: str | None = None
    format: str = Field(default="auto", pattern="^(auto|json|yaml|yml)$")
    config: dict[str, Any] | None = None
    change_summary: str = Field(default="Imported configuration", max_length=512)
    activate: bool = False


class VersionActionRequest(BaseModel):
    """Reason metadata for activation or rollback."""

    model_config = ConfigDict(extra="forbid")

    reason: str = Field(default="", max_length=512)


class LocaleFormatRequest(BaseModel):
    """Format INR currency, Indian numbers, compact lakh/crore, or IST dates."""

    model_config = ConfigDict(extra="forbid")

    amount: str | int | None = None
    date_iso: str | None = None
