"""Loads JSON configuration files safely without floating-point conversion."""

from __future__ import annotations

import json
from pathlib import Path

from pricing_engine.exceptions import ConfigurationError
from pricing_engine.models import PricingConfig
from pricing_engine.validators import validate_config_dict


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "rules.json"


def load_json_exact(file_path: str | Path) -> object:
    """Read a JSON file while preserving decimal literals as strings.

    Passing ``parse_float=str`` guarantees that even if an administrator writes
    ``12.5`` instead of ``"12.5"`` in JSON, Python never passes it through binary
    ``float`` before converting to ``Decimal``.
    """
    path = Path(file_path)
    if not path.exists():
        raise ConfigurationError(f"Configuration file not found: {path}")
    if not path.is_file():
        raise ConfigurationError(f"Configuration path is not a file: {path}")

    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigurationError(f"Unable to read file '{path}': {exc}") from exc

    try:
        return json.loads(content, parse_float=str)
    except json.JSONDecodeError as exc:
        raise ConfigurationError(
            f"Invalid JSON in '{path}' at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from exc


def load_config(config_path: str | Path | None = None) -> PricingConfig:
    """Load, parse, and validate the pricing rules JSON configuration."""
    target = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    raw_data = load_json_exact(target)
    return validate_config_dict(raw_data)
