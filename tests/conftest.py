"""Shared test configuration.

Qt must run headless in CI and on machines without a display; set the platform
before any Qt plugin instantiates a QApplication (conftest is imported before
test modules).
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
