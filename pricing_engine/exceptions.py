"""Custom exception classes for the NGO Config-Driven Pricing Engine.

Having specific exception types helps callers handle configuration problems,
bad user inputs, and runtime calculation errors cleanly without silent failures.
"""


class PricingEngineError(Exception):
    """Base exception for all errors raised by the pricing engine."""


class ConfigurationError(PricingEngineError):
    """Raised when the configuration file is missing, unreadable, or invalid JSON/YAML."""


class ConfigValidationError(PricingEngineError):
    """Raised when configuration values violate business or schema rules."""


class SchemaValidationError(ConfigValidationError):
    """Raised when configuration fails JSON Schema validation."""


class ConflictError(ConfigValidationError):
    """Raised when a configuration contains blocking ERROR-level rule conflicts."""


class OrderValidationError(PricingEngineError):
    """Raised when an incoming order contains missing or invalid data."""


class CalculationError(PricingEngineError):
    """Raised when an internal pricing or GST calculation cannot be completed."""
