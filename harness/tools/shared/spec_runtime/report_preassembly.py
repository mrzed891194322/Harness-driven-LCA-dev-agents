"""Compatibility entry point for the product-specific report helper."""
from harness.tools.shared.lca_report import *  # noqa: F401,F403
from harness.tools.shared.lca_report import main

if __name__ == "__main__":
    raise SystemExit(main())
