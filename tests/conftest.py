"""Shared opt-ins and isolated live inference fixtures."""

import shutil
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from dahri_core import product_scope
from dahri_core.config import DahriConfig, load_config, update_chat_provider
from dahri_core.models.optional_chat import OptionalChat


@pytest.fixture
def enable_screenshots(monkeypatch):
    # Exercise the paused workflow only in tests that stage screenshots.
    monkeypatch.setattr(product_scope, "SCREENSHOTS", True)


@pytest.fixture
def live_qwen_config(tmp_path: Path) -> Iterator[DahriConfig]:
    """Only copy the private engine and weights, never the user's state or keys."""
    source = load_config()
    pack = OptionalChat(source)
    if source.conversation_provider != "local" or not pack.installed:
        pytest.skip("Live inference requires an activated private Qwen3.5 4B pack")
    # pytest retains tmp_path across runs. Release the multi-GB copies even on failure.
    with TemporaryDirectory(dir=tmp_path, prefix="dahri-live-") as data_dir:
        cfg = load_config(Path(data_dir))
        local = OptionalChat(cfg)
        shutil.copytree(pack.engine, local.engine)
        shutil.copytree(pack.models, local.models)
        yield update_chat_provider(cfg, "local")
