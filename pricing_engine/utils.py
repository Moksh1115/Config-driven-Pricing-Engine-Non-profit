"""Decimal arithmetic helpers and Indian locale presentation formatters.

Important architectural rule:
- Internal pricing math uses ``Decimal`` exclusively (never ``float``).
- Babel and ``zoneinfo`` formatting helpers are ONLY for displaying outputs
  to users; formatted strings are never parsed back into calculations.
- Fast pure-Python Indian grouping is provided for hot-path rejection reasons
  while preserving exact Babel-compatible output (``₹1,00,000.50``).
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    ROUND_HALF_UP,
    ROUND_UP,
    Decimal,
    InvalidOperation,
)
from functools import lru_cache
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
MAX_MONETARY_AMOUNT = Decimal("999999999999.99")

_QUANTUM_CACHE: dict[int, Decimal] = {
    0: Decimal("1"),
    1: Decimal("0.1"),
    2: Decimal("0.01"),
    3: Decimal("0.001"),
    4: Decimal("0.0001"),
}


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
    mode = SUPPORTED_ROUNDING_MODES.get(mode_name)
    if mode is None:
        supported = ", ".join(sorted(SUPPORTED_ROUNDING_MODES))
        raise ConfigValidationError(
            f"Unsupported rounding_mode '{mode_name}'. Supported modes: {supported}."
        )
    return mode


def get_quantum(decimal_places: int = DEFAULT_DECIMAL_PLACES) -> Decimal:
    """Return a cached quantization exponent for ``decimal_places``."""
    quantum = _QUANTUM_CACHE.get(decimal_places)
    if quantum is None:
        quantum = Decimal("1").scaleb(-decimal_places)
        _QUANTUM_CACHE[decimal_places] = quantum
    return quantum


def round_money_fast(amount: Decimal, quantum: Decimal, rounding_const: str) -> Decimal:
    """Low-overhead rounding helper using pre-resolved quantum & mode constant."""
    rounded = amount.quantize(quantum, rounding=rounding_const)
    if rounded == 0:
        return Decimal("0").quantize(quantum)
    return rounded


def round_money(
    amount: Decimal,
    decimal_places: int = DEFAULT_DECIMAL_PLACES,
    rounding_mode: str = "ROUND_HALF_UP",
) -> Decimal:
    """Round a ``Decimal`` monetary amount consistently and normalize ``-0.00``."""
    quantum = get_quantum(decimal_places)
    mode = get_rounding_mode(rounding_mode)
    return round_money_fast(amount, quantum, mode)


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
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    try:
        return datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError as exc:
        raise ValueError(
            f"Invalid {field_name} '{text}'. Expected DD/MM/YYYY or YYYY-MM-DD format."
        ) from exc


@lru_cache(maxsize=16)
def get_timezone(tz_name: str = DEFAULT_TIMEZONE) -> ZoneInfo:
    """Load and cache an IANA timezone object, raising a clear error if unavailable."""
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError as exc:
        raise ConfigValidationError(
            f"Unknown timezone '{tz_name}'. Ensure 'tzdata' is installed on Windows."
        ) from exc


def current_ist_datetime(tz_name: str = DEFAULT_TIMEZONE) -> datetime:
    """Return the current timezone-aware timestamp in IST (``Asia/Kolkata``)."""
    return datetime.now(tz=timezone.utc).astimezone(get_timezone(tz_name))


def _group_indian_digits(int_part: str) -> str:
    """Apply Indian digit grouping (last 3 digits, then pairs of 2) to an integer string."""
    length = len(int_part)
    if length <= 3:
        return int_part
    last_three = int_part[-3:]
    rest = int_part[:-3]
    chunks: list[str] = []
    while len(rest) > 2:
        chunks.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        chunks.append(rest)
    chunks.reverse()
    return ",".join(chunks) + "," + last_three


def format_indian_currency_fast(
    amount: Decimal,
    currency_code: str = DEFAULT_CURRENCY,
    locale: str = DEFAULT_LOCALE,
    decimal_places: int = DEFAULT_DECIMAL_PLACES,
    rounding_mode: str = "ROUND_HALF_UP",
) -> str:
    """Fast Indian INR currency formatter matching Babel ``en_IN`` output."""
    if currency_code == "INR" and locale == "en_IN":
        rounded = round_money(amount, decimal_places, rounding_mode)
        sign = "-" if rounded < 0 else ""
        text = format(abs(rounded), f".{decimal_places}f")
        if "." in text:
            int_part, frac_part = text.split(".", 1)
            return f"{sign}₹{_group_indian_digits(int_part)}.{frac_part}"
        return f"{sign}₹{_group_indian_digits(text)}"
    return format_indian_currency(
        amount,
        currency_code=currency_code,
        locale=locale,
        decimal_places=decimal_places,
        rounding_mode=rounding_mode,
    )


def format_indian_currency(
    amount: Decimal,
    currency_code: str = DEFAULT_CURRENCY,
    locale: str = DEFAULT_LOCALE,
    decimal_places: int = DEFAULT_DECIMAL_PLACES,
    rounding_mode: str = "ROUND_HALF_UP",
) -> str:
    """Format a ``Decimal`` amount using Indian currency grouping (e.g., ``₹1,00,000.50``)."""
    rounded = round_money(to_decimal(amount, "amount"), decimal_places, rounding_mode)
    return format_currency(rounded, currency_code, locale=locale)


def format_indian_number(
    value: Decimal | int,
    locale: str = DEFAULT_LOCALE,
) -> str:
    """Format a number using Indian lakh/crore grouping (e.g., ``1,00,00,000``)."""
    dec_value = to_decimal(value, "value")
    return format_decimal(dec_value, locale=locale)


def format_indian_compact(value: Decimal | int, decimals: int = 2) -> str:
    """Format numbers in Indian compact units (thousand, lakh, crore).

    Examples:
        ``150000``   -> ``"1.5 lakh"``
        ``25000000`` -> ``"2.5 crore"``
        ``99999``    -> ``"99,999"``
    """
    dec_val = to_decimal(value, "value")
    abs_val = abs(dec_val)
    sign = "-" if dec_val < 0 else ""

    def _trim(val: Decimal) -> str:
        quant = get_quantum(decimals)
        text = format(val.quantize(quant, rounding=ROUND_HALF_UP), "f")
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return text

    if abs_val >= Decimal("10000000"):
        return f"{sign}{_trim(abs_val / Decimal('10000000'))} crore"
    if abs_val >= Decimal("100000"):
        return f"{sign}{_trim(abs_val / Decimal('100000'))} lakh"
    return format_indian_number(dec_val)


def format_indian_date(value: date | datetime) -> str:
    """Format a date in Indian ``DD/MM/YYYY`` style (e.g., ``22/12/2026``)."""
    if isinstance(value, datetime):
        return value.date().strftime("%d/%m/%Y")
    return value.strftime("%d/%m/%Y")


def format_ist_timestamp(
    value: datetime | None = None,
    tz_name: str = DEFAULT_TIMEZONE,
    naive_timezone: str | None = None,
) -> str:
    """Format a timestamp in Indian format with explicit IST offset label.

    If ``value`` is timezone-naive, it is interpreted as ``naive_timezone``
    (when provided) or assumed to already be in ``tz_name``.
    """
    tz = get_timezone(tz_name)
    if value is None:
        localized = current_ist_datetime(tz_name)
    elif value.tzinfo is None:
        source_tz = get_timezone(naive_timezone) if naive_timezone else tz
        localized = value.replace(tzinfo=source_tz).astimezone(tz)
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
