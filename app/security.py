"""Authentication, RBAC, password hashing, redaction, and rate limiting."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import AppSettings

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {"api_key", "authorization", "password", "secret", "token", "admin_api_key", "viewer_api_key"}
)


@dataclass(frozen=True)
class Actor:
    """Authenticated API caller identity."""

    actor_id: str
    role: str  # "admin" or "viewer"


def hash_secret(secret: str, salt: bytes | None = None) -> str:
    """Hash a secret/password using stdlib ``hashlib.scrypt``."""
    actual_salt = salt if salt is not None else secrets.token_bytes(16)
    digest = hashlib.scrypt(secret.encode("utf-8"), salt=actual_salt, n=2**14, r=8, p=1)
    return f"scrypt${actual_salt.hex()}${digest.hex()}"


def verify_secret(secret: str, encoded: str) -> bool:
    """Verify a secret against an ``scrypt$salt$digest`` hash in constant time."""
    parts = encoded.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    salt = bytes.fromhex(parts[1])
    expected = bytes.fromhex(parts[2])
    actual = hashlib.scrypt(secret.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, expected)


def redact_sensitive(data: Any) -> Any:
    """Recursively redact sensitive keys from dictionaries prior to audit logging."""
    if isinstance(data, dict):
        return {
            k: "[REDACTED]" if str(k).lower() in SENSITIVE_KEYS else redact_sensitive(v)
            for k, v in data.items()
        }
    if isinstance(data, list):
        return [redact_sensitive(item) for item in data]
    return data


class SlidingWindowRateLimiter:
    """Simple thread-safe per-key sliding-window rate limiter."""

    def __init__(self, limit_per_minute: int = 240) -> None:
        self._limit = limit_per_minute
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client_key: str) -> bool:
        if self._limit <= 0:
            return True
        now = time.monotonic()
        cutoff = now - 60.0
        with self._lock:
            dq = self._hits[client_key]
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self._limit:
                return False
            dq.append(now)
            return True


def _extract_token(x_api_key: str | None, authorization: str | None) -> str | None:
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization and authorization.strip().lower().startswith("bearer "):
        return authorization.strip()[7:].strip()
    return None


def get_settings_from_request(request: Request) -> AppSettings:
    return request.app.state.settings


def resolve_actor(
    request: Request,
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_actor_id: str | None = Header(default=None, alias="X-Actor-Id"),
) -> Actor:
    """Authenticate caller via X-API-Key or Bearer token and assign role."""
    settings: AppSettings = request.app.state.settings
    token = _extract_token(x_api_key, authorization)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing API credentials. Provide X-API-Key or Bearer token.",
        )

    actor_name = (x_actor_id or "").strip()[:120]
    if settings.admin_api_key and hmac.compare_digest(token, settings.admin_api_key):
        return Actor(actor_id=actor_name or "admin-api", role="admin")
    if settings.viewer_api_key and hmac.compare_digest(token, settings.viewer_api_key):
        return Actor(actor_id=actor_name or "viewer-api", role="viewer")

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API credentials.",
    )


def require_viewer(actor: Actor = Depends(resolve_actor)) -> Actor:
    """Allow either viewer or admin role."""
    if actor.role not in {"viewer", "admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden.")
    return actor


def require_admin(actor: Actor = Depends(resolve_actor)) -> Actor:
    """Restrict endpoint strictly to admin role."""
    if actor.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator role is required for this action.",
        )
    return actor


def get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:12]}")
