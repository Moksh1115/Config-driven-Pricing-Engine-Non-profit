"""Decimal arithmetic helpers and Indian locale presentation formatters.

Important architectural rule:
- Internal pricing math uses ``Decimal`` exclusively (never ``float``).
- Babel and ``zoneinfo`` formatting helpers are ONLY for displaying outputs
  to users; formatted strings are never parsed back into calculations.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import (
    Decimal,
    InvalidOperation,
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
)
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from babel.numbers import format_currency, format_decimal

from pricing_engine.exceptions import ConfigValidationError

SUPPORTED_ROUNDING_MODES: dict[str, str] = {
    "ROUND_HALF_UP": ROUND_HALF_UP,
    "ROUND_HALF_EVEN": ROUND_HALF_EVEN,
    "ROUND_DOWN": ROUND_DOWN,
    "ROUND_UP": ROUND_UP,
}

DEFAULT_LOCALE = "en_IN"
DEFAULT_CURRENCY = "INR"
DEFAULT_TIMEZONE = "Asia/Kolkata"
DEFAULT_DECIMAL_PLACES = 2


def to_decimal(value: object, field_name: str = "value") -> Decimal:
    """Convert an exact numeric representation into a ``Decimal``.

    Explicitly rejects binary ``float`` values so floating-point inaccuracy
    can never sneak into monetary calculations.
    """
    if isinstance(value, bool):
        raise ValueError(f"{field_name} cannot be a boolean.")
    if isinstance(value, float):
        raise ValueError(
            f"{field_name} must not be a float ({value!r}). "
            "Pass a string, int, or Decimal for exact monetary arithmetic."
        )
    if isinstance(value, Decimal):
        if value.is_nan() or value.is_infinite():
            raise ValueError(f"{field_name} must be a finite Decimal.")
        return value
    if isinstance(value, (int, str)):
        text = str(value).strip()
        if not text:
            raise ValueError(f"{field_name} cannot be empty.")
        try:
            result = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError(f"{field_name} is not a valid decimal number: {value!r}") from exc
        if result.is_nan() or result.is_infinite():
            raise ValueError(f"{field_name} must be a finite Decimal.")
        return result
    raise ValueError(
        f"{field_name} must be a Decimal, int, or numeric string, got {type(value).__name__}."
    )


def get_rounding_mode(mode_name: str) -> str:
    """Resolve a configured rounding mode name to a ``decimal`` constant."""
    if mode_name not in SUPPORTED_ROUNDING_MODES:
        supported = ", ".join(sorted(SUPPORTED_ROUNDING_MODES))
        raise ConfigValidationError(
            f"Unsupported rounding_mode '{mode_name}'. Supported modes: {supported}."
        )
    return SUPPORTED_ROUNDING_MODES[mode_name]


def round_money(
    amount: Decimal,
    decimal_places: int = DEFAULT_DECIMAL_PLACES,
    rounding_mode: str = "ROUND_HALF_UP",
) -> Decimal:
    """Round a ``Decimal`` monetary amount consistently and normalize ``-0.00``."""
    quantum = Decimal("1").scaleb(-decimal_places)
    mode = get_rounding_mode(rounding_mode)
    rounded = amount.quantize(quantum, rounding=mode)
    if rounded == 0:
        return Decimal("0").quantize(quantum)
    return rounded


def parse_iso_date(value: object, field_name: str = "date") -> date:
    """Parse a date strictly from ``YYYY-MM-DD`` or return an existing ``date``."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a date string in YYYY-MM-DD format.")
    text = value.strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"Invalid {field_name} '{text}'. Expected YYYY-MM-DD format."
        ) from exc


def parse_order_date(value: object, field_name: str = "order_date") -> date:
    """Parse an order date accepting ``YYYY-MM-DD`` or Indian ``DD/MM/YYYY`` format."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"{field_name} must be a non-empty string in DD/MM/YYYY or YYYY-MM-DD format."
        )
    text = value.strip()
    # Try ISO format first (used in JSON files)
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    # Try Indian DD/MM/YYYY format (commonly entered in CLI)
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError as exc:
        raise ValueError(
            f"Invalid {field_name} '{text}'. Expected DD/MM/YYYY or YYYY-MM-DD format."
        ) from exc


def get_timezone(tz_name: str = DEFAULT_TIMEZONE) -> ZoneInfo:
    """Load an IANA timezone object, raising a clear error if unavailable."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigValidationError(
            f"Unknown timezone '{tz_name}'. Ensure 'tzdata' is installed on Windows."
        ) from exc


def current_ist_datetime(tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    """Return the current timezone-aware timestamp in IST (``Asia/Kolkata``)."""
    return datetime.now(tz=timezone.utc).astimezone(get_timezone(tz_name))


def format_indian_currency(
    amount: Decimal,
    currency_code: str = DEFAULT_CURRENCY,
    locale: str = DEFAULT_LOCALE,
) -> str:
    """Format a ``Decimal`` amount using Indian currency grouping (e.g., ``₹1,00,000.50``)."""
    rounded = round_money(to_decimal(amount, "amount"))
    return format_currency(rounded, currency_code, locale=locale)


def format_indian_number(
    value: Decimal | int,
    locale: str = DEFAULT_LOCALE,
) -> str:
    """Format a number using Indian lakh/crore grouping (e.g., ``1,00,00,000``)."""
    dec_value = to_decimal(value, "value")
    return format_decimal(dec_value, locale=locale)


def format_indian_date(value: date | datetime) -> str:
    """Format a date in Indian ``DD/MM/YYYY`` style (e.g., ``22/12/2026``)."""
    if isinstance(value, datetime):
        return value.date().strftime("%d/%m/%Y")
    return value.strftime("%d/%m/%Y")


def format_ist_timestamp(
    value: datetime | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
) -> str:
    """Format a timestamp in Indian format with explicit IST offset label."""
    tz = get_timezone(tz_name)
    if value is None:
        localized = current_ist_datetime(tz_name)
    elif value.tzinfo is None:
        localized = value.replace(tzinfo=tz)
    else:
        localized = value.astimezone(tz)

    offset = localized.utcoffset()
    if offset is None:
        offset_label = "UTC+00:00"
    else:
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        hours, minutes = divmod(abs(total_minutes), 60)
        offset_label = f"UTC{sign}{hours:02d}:{minutes:02d}"

    tz_abbr = localized.tzname() or tz_name
    return f"{localized.strftime('%d/%m/%Y %H:%M:%S')} {tz_abbr} ({offset_label})"


def format_percent(rate: Decimal) -> str:
    """Format a percentage cleanly without unnecessary trailing zeros (e.g., ``10%``, ``2.5%``)."""
    normalized = rate.normalize()
    text = format(normalized, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return f"{text}%"
