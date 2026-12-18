"""Scanned PDFs must pass native OCR before a first-page image can reach a model."""

import io
import os
import sys
from pathlib import Path

import pytest
from PIL import Image

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DahriConfig
from dahri_core.errors import ValidationDahriError
from dahri_core.perception.cascade import PerceptionCascade
from dahri_core.ports.inference import FakeInferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter

if str(Path(__file__).resolve().parents[2]) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from evals.fixture_builder import build_image_only_pdf_bytes, build_text_pdf_bytes  # noqa: E402

pytestmark = pytest.mark.skip(reason="Document content classification tests are paused")


@pytest.mark.skipif(not os.getenv("DAHRI_HELPER_BIN"), reason="requires isolated macOS helper")
@pytest.mark.parametrize("pressure", ["normal", "warn"])
async def test_scanned_pdf_first_page_native_ocr_and_resize(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pressure: str
) -> None:
    class CheckImage(FakeInferenceAdapter):
        async def describe_image_1280px(self, resized_jpeg: bytes, *, keep_alive: str) -> str:
            with Image.open(io.BytesIO(resized_jpeg)) as image:
                assert image.format == "JPEG" and max(image.size) <= 1280
            return "lecture"

    cfg = DahriConfig(data_dir=tmp_path / "data")
    path = tmp_path / "scan.pdf"
    original = build_image_only_pdf_bytes({"width": 1500, "lines": ["COMPUTER SCIENCE"]})
    path.write_bytes(original)
    with MacOSPlatformAdapter(config=cfg) as platform:
        host = InMemoryFakePlatformAdapter().probe_host_governor()
        state = host.model_copy(update={"memory_pressure": pressure})
        monkeypatch.setattr(platform, "probe_host_governor", lambda: state)
        cascade = PerceptionCascade(
            platform=platform, inference=CheckImage(), config=cfg, double_stat_ms=0
        )
        obs = await cascade.perceive(path)
    assert "COMPUTER" in obs.ocr_text
    assert obs.vlm_summary == ("lecture" if pressure == "normal" else "")
    assert path.read_bytes() == original
    assert not list(cfg.tmp_dir.rglob("*.jpg"))


@pytest.mark.skipif(not os.getenv("DAHRI_HELPER_BIN"), reason="requires isolated macOS helper")
async def test_scanned_otp_and_short_pdf_in_same_batch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "data")
    sensitive = tmp_path / "sensitive.pdf"
    sensitive.write_bytes(build_image_only_pdf_bytes({"lines": ["인증번호 482910"]}))
    short = tmp_path / "short.pdf"
    short.write_bytes(build_text_pdf_bytes(["Example"]))
    model = FakeInferenceAdapter()
    with MacOSPlatformAdapter(config=cfg) as platform:
        # Keep native OCR and rendering, but isolate the PII decision from host load.
        monkeypatch.setattr(platform, "probe_host_governor", InMemoryFakePlatformAdapter().probe_host_governor)
        batch = PerceptionCascade(platform=platform, inference=model, config=cfg, double_stat_ms=0)
        private, ordinary = await batch.perceive_batch([sensitive, short])
    assert private.contains_pii and private.ttl_hint_hours == 24 and not private.vlm_summary
    assert "Example" in ordinary.ocr_text and ordinary.vlm_summary
    assert model.calls == ["describe_image_1280px"]


async def test_unreadable_pdf_holds_batch_before_any_model_call(tmp_path: Path) -> None:
    platform = InMemoryFakePlatformAdapter()
    normal, unreadable = tmp_path / "ordinary.pdf", tmp_path / "blank.pdf"
    platform.seed_file(normal, pdf_is_image_only=True, ocr_text="Notes", content=b"jpeg")
    platform.seed_file(unreadable, pdf_is_image_only=True, content=b"jpeg")
    model = FakeInferenceAdapter()
    cascade = PerceptionCascade(
        platform=platform, inference=model, config=DahriConfig(data_dir=tmp_path), double_stat_ms=0
    )
    with pytest.raises(ValidationDahriError):
        await cascade.perceive_batch([normal, unreadable])
    assert not model.calls
