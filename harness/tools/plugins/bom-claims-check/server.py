# ruff: noqa: E402
"""Claude plugin stdio entry for bom_claims_check (reuses existing MCP server module)."""
from __future__ import annotations

from harness.tools.mcp.bom_claims_check.main import mcp

if __name__ == "__main__":
    mcp.run()
