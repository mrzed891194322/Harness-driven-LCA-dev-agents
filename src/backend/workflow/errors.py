"""Configuration error shared by the workflow loader and the spec runtime."""
from __future__ import annotations


class ConfigError(ValueError):
    """Invalid workflow package, spec package or rule."""
