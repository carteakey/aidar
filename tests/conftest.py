from __future__ import annotations

import pytest

from aidar.core import politeness


@pytest.fixture(autouse=True)
def _polite_defaults():
    """No real rate-limit sleeping in tests; fresh robots cache per test."""
    politeness.reset_state()
    politeness.set_host_delay(0.0)
    yield
    politeness.set_host_delay(None)
    politeness.reset_state()
