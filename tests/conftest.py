"""Shared opt-ins and isolated live inference fixtures."""

import shutil
from pathlib import Path

import pytest

from dahri_core import product_scope
from dahri_core.config import DahriConfig, load_config, update_chat_provider
from dahri_core.models.optional_chat import OptionalChat


@pytest.fixture
def enable_screenshots(monkeypatch):
    # Exercise the paused workflow only in tests that stage screenshots.
    monkeypatch.setattr(product_scope, "SCREENSHOTS", True)


@pytest.fixture
def live_qwen_config(tmp_path: Path) -> DahriConfig:
    """Only copy the private engine and weights, never the user's state or keys."""
    source = load_config()
    pack = OptionalChat(source)
    if source.conversation_provider != "local" or not pack.installed:
        pytest.skip("Live inference requires an activated private Qwen3.5 4B pack")
    cfg = load_config(tmp_path / "dahri-live")
    local = OptionalChat(cfg)
    shutil.copytree(pack.engine, local.engine)
    shutil.copytree(pack.models, local.models)
    return update_chat_provider(cfg, "local")
