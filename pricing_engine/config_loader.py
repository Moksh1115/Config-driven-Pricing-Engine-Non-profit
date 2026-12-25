"""Loads JSON/YAML configuration files safely without floating-point conversion.

Features:
- Exact Decimal parsing for JSON (``parse_float=str``) and YAML (custom SafeLoader
  constructing numeric scalars as strings so floats never hit binary representation).
- File size guard (default 5 MB) to protect against oversized config uploads.
- Deterministic SHA-256 checksum computation.
- Optional JSON Schema validation against ``config/pricing_schema.json``.
- Thread-safe validated-config cache keyed by file path, mtime, and size.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

from pricing_engine.exceptions import ConfigurationError, SchemaValidationError
from pricing_engine.models import PricingConfig
from pricing_engine.validators import validate_config_dict

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "rules.json"
DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "config" / "pricing_schema.json"
MAX_CONFIG_BYTES = 5 * 1024 * 1024  # 5 MB safety limit

_CACHE_LOCK = threading.Lock()
_CONFIG_CACHE: dict[tuple[str, int, int], PricingConfig] = {}


def _make_exact_yaml_loader():
    """Create a YAML SafeLoader subclass that preserves floats as strings."""
    import yaml

    class ExactSafeLoader(yaml.SafeLoader):
        pass

    def _construct_float_as_str(loader, node) -> str:
        return str(loader.construct_scalar(node))

    ExactSafeLoader.add_constructor("tag:yaml.org,2002:float", _construct_float_as_str)
    return ExactSafeLoader


def parse_config_text(content: str, fmt: str = "auto", source: str = "<input>") -> object:
    """Parse raw JSON or YAML text without binary floating-point conversion."""
    if len(content.encode("utf-8")) > MAX_CONFIG_BYTES:
        raise ConfigurationError(
            f"Configuration '{source}' exceeds maximum allowed size ({MAX_CONFIG_BYTES} bytes)."
        )

    fmt_lower = fmt.strip().lower()
    if fmt_lower == "auto":
        stripped = content.lstrip()
        fmt_lower = "json" if stripped.startswith("{") or stripped.startswith("[") else "yaml"

    if fmt_lower == "json":
        try:
            return json.loads(content, parse_float=str)
        except json.JSONDecodeError as exc:
            raise ConfigurationError(
                f"Invalid JSON in '{source}' at line {exc.lineno}, column {exc.colno}: {exc.msg}"
            ) from exc

    if fmt_lower in {"yaml", "yml"}:
        try:
            import yaml
        except ImportError as exc:
            raise ConfigurationError(
                "PyYAML is required to load YAML configuration files. Install with: pip install pyyaml"
            ) from exc
        loader_cls = _make_exact_yaml_loader()
        try:
            data = yaml.load(content, Loader=loader_cls)
        except yaml.YAMLError as exc:
            raise ConfigurationError(f"Invalid YAML in '{source}': {exc}") from exc
        if data is None:
            raise ConfigurationError(f"Configuration '{source}' is empty.")
        return data

    raise ConfigurationError(f"Unsupported configuration format '{fmt}'. Use 'json' or 'yaml'.")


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

    size = path.stat().st_size
    if size > MAX_CONFIG_BYTES:
        raise ConfigurationError(
            f"Configuration file '{path}' ({size} bytes) exceeds limit ({MAX_CONFIG_BYTES} bytes)."
        )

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


def load_yaml_exact(file_path: str | Path) -> object:
    """Read a YAML file safely while preserving decimal literals as strings."""
    path = Path(file_path)
    if not path.exists():
        raise ConfigurationError(f"Configuration file not found: {path}")
    if not path.is_file():
        raise ConfigurationError(f"Configuration path is not a file: {path}")
    size = path.stat().st_size
    if size > MAX_CONFIG_BYTES:
        raise ConfigurationError(
            f"Configuration file '{path}' ({size} bytes) exceeds limit ({MAX_CONFIG_BYTES} bytes)."
        )
    try:
        content = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigurationError(f"Unable to read file '{path}': {exc}") from exc
    return parse_config_text(content, fmt="yaml", source=str(path))


def compute_config_checksum(raw_data: object) -> str:
    """Compute a deterministic SHA-256 hex digest of canonical JSON."""
    canonical = json.dumps(raw_data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_against_json_schema(raw_data: object, schema_path: str | Path | None = None) -> None:
    """Validate raw configuration dict against ``config/pricing_schema.json``."""
    try:
        import jsonschema
    except ImportError:
        return  # Optional runtime check when jsonschema is not installed

    target = Path(schema_path) if schema_path is not None else DEFAULT_SCHEMA_PATH
    if not target.exists():
        return
    schema = json.loads(target.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=raw_data, schema=schema)
    except jsonschema.ValidationError as exc:
        loc = ".".join(str(p) for p in exc.absolute_path) or "root"
        raise SchemaValidationError(f"Schema validation error at '{loc}': {exc.message}") from exc


def clear_config_cache() -> None:
    """Clear the in-memory validated configuration cache."""
    with _CACHE_LOCK:
        _CONFIG_CACHE.clear()


def export_config_text(raw_data: dict[str, Any], fmt: str = "json") -> str:
    """Serialize a configuration dictionary as formatted JSON or safe YAML."""
    fmt_lower = fmt.strip().lower()
    if fmt_lower == "json":
        return json.dumps(raw_data, indent=2, ensure_ascii=False)
    if fmt_lower in {"yaml", "yml"}:
        import yaml

        return yaml.safe_dump(raw_data, sort_keys=False, allow_unicode=True)
    raise ConfigurationError(f"Unsupported export format '{fmt}'. Use 'json' or 'yaml'.")


def load_config(
    config_path: str | Path | None = None,
    *,
    use_cache: bool = False,
    validate_schema: bool = False,
) -> PricingConfig:
    """Load, parse, and validate a JSON or YAML pricing rules configuration."""
    target = Path(config_path) if config_path is not None else DEFAULT_CONFIG_PATH
    if not target.exists():
        raise ConfigurationError(f"Configuration file not found: {target}")
    if not target.is_file():
        raise ConfigurationError(f"Configuration path is not a file: {target}")

    cache_key: tuple[str, int, int] | None = None
    if use_cache:
        stat = target.stat()
        cache_key = (str(target.resolve()), stat.st_mtime_ns, stat.st_size)
        with _CACHE_LOCK:
            cached = _CONFIG_CACHE.get(cache_key)
            if cached is not None:
                return cached

    suffix = target.suffix.lower()
    if suffix in {".yaml", ".yml"}:
        raw_data = load_yaml_exact(target)
    else:
        raw_data = load_json_exact(target)

    if validate_schema:
        validate_against_json_schema(raw_data)

    cfg = validate_config_dict(raw_data)
    if use_cache and cache_key is not None:
        with _CACHE_LOCK:
            _CONFIG_CACHE[cache_key] = cfg
    return cfg
