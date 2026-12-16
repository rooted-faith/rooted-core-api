"""
Pytest: ensure project root is on sys.path when running from repo root.
"""

import os
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

# A developer's .env may hold a real DSN, and importing `portal.main` starts Sentry with it.
os.environ["SENTRY_URL"] = ""

import pytest

from portal.container import Container


@pytest.fixture
def container() -> Container:
    """Root DI container for tests."""
    return Container()
