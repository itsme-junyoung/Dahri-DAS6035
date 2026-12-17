"""Integrity tests for Issue #31 (Brand-A): committed Dahri Hangul 'ㄷ' brand assets."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_ASSETS: list[tuple[str, int, tuple[int, int] | None]] = [
    ("packages/dahri-mac-helper/Resources/AppIconSource.png", 450_000, (1024, 1024)),
    ("packages/dahri-mac-helper/Resources/MenuBarRest.png", 4_000, (18, 18)),
    ("packages/dahri-mac-helper/Resources/MenuBarRest@2x.png", 4_000, (36, 36)),
    ("packages/dahri-mac-helper/Resources/MenuBarActive.png", 4_000, (18, 18)),
    ("packages/dahri-mac-helper/Resources/MenuBarActive@2x.png", 4_000, (36, 36)),
    ("packages/dahri-ui/public/favicon.svg", 2_000, None),
    ("packages/dahri-ui/public/favicon-32x32.png", 6_000, (32, 32)),
    ("packages/dahri-ui/public/apple-touch-icon.png", 60_000, (180, 180)),
    ("docs/assets/brand/dahri-wordmark-hero.png", 220_000, (512, 512)),
    ("docs/assets/brand/dahri-idle-bounce.gif", 450_000, (260, 260)),
]


@pytest.mark.parametrize(("rel_path", "max_bytes", "expected_size"), EXPECTED_ASSETS)
def test_committed_brand_assets_exist_with_dimensions_and_budgets(
    rel_path: str,
    max_bytes: int,
    expected_size: tuple[int, int] | None,
) -> None:
    asset = REPO_ROOT / rel_path
    assert asset.is_file(), f"Missing generated brand asset: {rel_path}"
    byte_size = asset.stat().st_size
    assert 0 < byte_size < max_bytes, (
        f"{rel_path} size {byte_size} bytes exceeds budget {max_bytes}"
    )
    if expected_size is not None:
        with Image.open(asset) as img:
            assert img.size == expected_size, (
                f"{rel_path} size {img.size} != expected {expected_size}"
            )


def test_app_icon_source_is_squircle_masked_rgba() -> None:
    path = REPO_ROOT / "packages/dahri-mac-helper/Resources/AppIconSource.png"
    with Image.open(path) as img:
        rgba = img.convert("RGBA")
        # Outer corners outside the 896x896 squircle must be fully transparent
        assert rgba.getpixel((0, 0))[3] == 0
        assert rgba.getpixel((1023, 0))[3] == 0
        assert rgba.getpixel((0, 1023))[3] == 0
        assert rgba.getpixel((1023, 1023))[3] == 0
        # Center must be opaque
        assert rgba.getpixel((512, 512))[3] == 255


@pytest.mark.parametrize(
    "rel_path",
    [
        "packages/dahri-mac-helper/Resources/MenuBarRest.png",
        "packages/dahri-mac-helper/Resources/MenuBarRest@2x.png",
        "packages/dahri-mac-helper/Resources/MenuBarActive.png",
        "packages/dahri-mac-helper/Resources/MenuBarActive@2x.png",
    ],
)
def test_menubar_templates_are_pure_black_with_clean_alpha(rel_path: str) -> None:
    path = REPO_ROOT / rel_path
    with Image.open(path) as img:
        rgba = img.convert("RGBA")
        raw_bytes = rgba.tobytes()
        pixels = [
            (raw_bytes[i], raw_bytes[i + 1], raw_bytes[i + 2], raw_bytes[i + 3])
            for i in range(0, len(raw_bytes), 4)
        ]
        opaque_pixels = [px for px in pixels if px[3] > 20]
        assert len(opaque_pixels) > 20, f"{rel_path} has unexpectedly empty alpha"
        # Transparent corners
        assert rgba.getpixel((0, 0))[3] == 0
        # Pure black RGB on every visible pixel for macOS isTemplate tinting
        for r, g, b, _a in opaque_pixels:
            assert (r, g, b) == (0, 0, 0), f"Non-black template pixel in {rel_path}"


def test_menubar_rest_and_active_feet_alignment_prevents_jitter() -> None:
    rest_path = REPO_ROOT / "packages/dahri-mac-helper/Resources/MenuBarRest@2x.png"
    active_path = REPO_ROOT / "packages/dahri-mac-helper/Resources/MenuBarActive@2x.png"

    def alpha_bbox(path: Path) -> tuple[int, int, int, int]:
        with Image.open(path) as img:
            bbox = img.convert("RGBA").getchannel("A").getbbox()
            assert bbox is not None
            return bbox

    rest_box = alpha_bbox(rest_path)
    active_box = alpha_bbox(active_path)
    # Feet (bottom edge) and horizontal span must align within 2px at 36x36 (@2x)
    assert abs(rest_box[3] - active_box[3]) <= 2
    assert abs(rest_box[0] - active_box[0]) <= 2
    assert abs(rest_box[2] - active_box[2]) <= 2


def test_favicon_svg_contains_dahri_brand_palette() -> None:
    svg = (REPO_ROOT / "packages/dahri-ui/public/favicon.svg").read_text(encoding="utf-8")
    assert "<svg" in svg
    assert "#1B4D7E" in svg
    assert "#E07A2F" in svg


def test_readme_idle_bounce_gif_is_animated_and_looping() -> None:
    gif_path = REPO_ROOT / "docs/assets/brand/dahri-idle-bounce.gif"
    with Image.open(gif_path) as img:
        assert getattr(img, "is_animated", False) is True
        assert getattr(img, "n_frames", 1) >= 20
        assert img.info.get("loop", -1) == 0
