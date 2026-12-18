"""Shared opt-ins for workflows paused in the submission build."""

import pytest

from dahri_core import product_scope


@pytest.fixture
def enable_screenshots(monkeypatch):
    # Exercise the paused workflow only in tests that stage screenshots.
    monkeypatch.setattr(product_scope, "SCREENSHOTS", True)
