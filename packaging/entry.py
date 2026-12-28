"""PyInstaller entry point — mirrors ``python -m vocabloom`` exactly.

Kept as a separate module so the spec never depends on package __main__
semantics (argparse argv handling stays in one place).
"""

from __future__ import annotations

import sys

from vocabloom.__main__ import main

if __name__ == "__main__":  # pragma: no cover - frozen entry only
    sys.exit(main())
