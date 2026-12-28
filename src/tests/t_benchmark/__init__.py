"""Integration tests for the optional, unversioned benchmark scripts."""

from pathlib import Path

import pytest

if not (Path(__file__).resolve().parents[3] / ".benchmark").is_dir():
    pytest.skip("Local .benchmark/ suite is not installed", allow_module_level=True)
