#!/usr/bin/env python3
"""Deterministic brand asset pipeline for Dahri ('다리'/'따리', Issue #31).

Transforms the user's Hangul 'ㄷ' Archivist Risograph Stamp master PNGs and GIF
into the 10 lean, byte-budgeted assets consumed by macOS Dahri.app, React
Control Center, and repository documentation.

Usage:
    uv run python scripts/build_brand_assets.py [--source-dir ~/Downloads]
"""

from __future__ import annotations

import argparse
import sys
import unicodedata
from pathlib import Path

from PIL import Image, ImageDraw, ImageSequence

REPO_ROOT = Path(__file__).resolve().parent.parent

# Exact shared crop box for MenuBarRest (-1) and MenuBarActive (-2)
# Keeps feet anchored on the identical pixel row so the 'ㄷ' body squishes
# cleanly without vertical bounce jitter when toggling in NSStatusBar.
MENU_BAR_SHARED_CROP = (226, 226, 1066, 1066)

SOURCE_FILES = {
    "mascot": "다리의 ㄷ 문서 보관 마스코트.png",
    "wordmark": "파란 ㄷ 마스코트와 Dahri 로고.png",
    "menubar_rest": "투명 배경의 검은 ㄷ자 마스코트-1.png",
    "menubar_active": "투명 배경의 정밀 검정 메뉴 아이콘-2.png",
    "idle_gif": "dahri-idle-bounce.gif",
}

FAVICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="64" height="64">
  <rect x="2" y="2" width="60" height="60" rx="14" fill="#F8F7F4" stroke="#E2DFD7" stroke-width="2" />
  <g fill="#1B4D7E">
    <path d="M23 12h22a6.5 6.5 0 0 1 0 13H26a3.5 3.5 0 0 0-3.5 3.5v11A3.5 3.5 0 0 0 26 43h19a6.5 6.5 0 0 1 0 13H23c-7.5 0-12-4.8-12-12.5v-19C11 16.8 15.5 12 23 12Z" />
    <rect x="19" y="51" width="8.5" height="9" rx="4.25" />
    <rect x="36.5" y="51" width="8.5" height="9" rx="4.25" />
  </g>
  <circle cx="36.5" cy="18.5" r="2.2" fill="#FFFFFF" />
  <circle cx="44.2" cy="18.5" r="2.2" fill="#FFFFFF" />
  <rect x="29" y="27" width="15" height="14" rx="3.5" fill="#E07A2F" />
</svg>
"""


def resolve_nfc_file(source_dir: Path, target_name: str) -> Path:
    """Resolve Korean filenames reliably across macOS APFS NFD and NFC forms."""
    target_nfc = unicodedata.normalize("NFC", target_name)
    direct = source_dir / target_nfc
    if direct.exists():
        return direct
    if source_dir.is_dir():
        for entry in source_dir.iterdir():
            if unicodedata.normalize("NFC", entry.name) == target_nfc:
                return entry
    raise FileNotFoundError(
        f"Missing required brand source file '{target_nfc}' in {source_dir}"
    )


def build_app_icon_source(mascot_path: Path, out_path: Path) -> None:
    """Build 1024x1024 RGBA macOS squircle-masked AppIconSource.png."""
    canvas_size = 1024
    inset = 64
    inner_size = canvas_size - inset * 2  # 896
    radius = 204

    with Image.open(mascot_path) as raw:
        art = raw.convert("RGBA").resize(
            (inner_size, inner_size), Image.Resampling.LANCZOS
        )

    # Anti-aliased 4x supersampled squircle mask
    scale = 4
    mask_hi = Image.new("L", (inner_size * scale, inner_size * scale), 0)
    draw_hi = ImageDraw.Draw(mask_hi)
    draw_hi.rounded_rectangle(
        (0, 0, inner_size * scale - 1, inner_size * scale - 1),
        radius=radius * scale,
        fill=255,
    )
    mask = mask_hi.resize((inner_size, inner_size), Image.Resampling.LANCZOS)

    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 0))
    clipped = Image.new("RGBA", (inner_size, inner_size), (0, 0, 0, 0))
    clipped.paste(art, (0, 0), mask)
    canvas.paste(clipped, (inset, inset), clipped)

    # Subtle 2px warm-stone inner rim so the paper tile reads crisply on any Dock
    rim_hi = Image.new("RGBA", (canvas_size * 2, canvas_size * 2), (0, 0, 0, 0))
    rim_draw = ImageDraw.Draw(rim_hi)
    rim_draw.rounded_rectangle(
        (
            inset * 2 + 2,
            inset * 2 + 2,
            (canvas_size - inset) * 2 - 3,
            (canvas_size - inset) * 2 - 3,
        ),
        radius=radius * 2,
        outline=(216, 211, 200, 217),
        width=4,
    )
    rim = rim_hi.resize((canvas_size, canvas_size), Image.Resampling.LANCZOS)
    canvas = Image.alpha_composite(canvas, rim)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Quantized/optimized RGBA PNG stays well below 450 KB while preserving texture
    canvas.save(out_path, format="PNG", optimize=True)
    if out_path.stat().st_size >= 450_000:
        # Palette-assisted alpha quantization fallback if raw RGBA exceeds budget
        quant = canvas.quantize(colors=256, method=Image.Quantize.FASTOCTREE)
        quant.save(out_path, format="PNG", optimize=True)


def build_menubar_template(src_path: Path, out_1x: Path, out_2x: Path) -> None:
    """Crop with shared union square and output pure-black alpha template PNGs."""
    with Image.open(src_path) as raw:
        cropped = raw.convert("RGBA").crop(MENU_BAR_SHARED_CROP)

    for size, dst in ((18, out_1x), (36, out_2x)):
        resized = cropped.resize((size, size), Image.Resampling.LANCZOS)
        alpha = resized.getchannel("A")
        # Clean faint corner alpha dust (<= 3) while preserving smooth edges
        clean_alpha = alpha.point(lambda a: 0 if a <= 3 else a)
        pure_black = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        pure_black.putalpha(clean_alpha)
        dst.parent.mkdir(parents=True, exist_ok=True)
        pure_black.save(dst, format="PNG", optimize=True)


def build_rgb_png(src_path: Path, out_path: Path, size: int, max_bytes: int) -> None:
    """Resize RGB PNG with Lanczos and enforce strict byte budget."""
    with Image.open(src_path) as raw:
        img = raw.convert("RGB").resize((size, size), Image.Resampling.LANCZOS)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG", optimize=True)
    if out_path.stat().st_size >= max_bytes:
        quant = img.quantize(
            colors=128,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
        quant.save(out_path, format="PNG", optimize=True)


def build_optimized_gif(
    src_path: Path,
    out_path: Path,
    size: int = 260,
    max_bytes: int = 450_000,
) -> None:
    """Subsample & palette-optimize the 16 MB raw bounce GIF to < 450 KB."""
    with Image.open(src_path) as raw:
        all_frames = [
            (
                frame.convert("RGB").resize((size, size), Image.Resampling.LANCZOS),
                int(frame.info.get("duration", 40)),
            )
            for frame in ImageSequence.Iterator(raw)
        ]

    if not all_frames:
        raise ValueError(f"No frames decoded from {src_path}")

    # Try 2x then 3x subsampling (preserving real-time speed) and compact global palettes
    for step, color_count in ((2, 32), (2, 24), (3, 32), (3, 24), (3, 16)):
        sampled = all_frames[::step]
        if len(sampled) < 20:
            continue
        palette_img = sampled[0][0].quantize(
            colors=color_count,
            method=Image.Quantize.MEDIANCUT,
            dither=Image.Dither.NONE,
        )
        paletted = [
            frame.quantize(palette=palette_img, dither=Image.Dither.NONE)
            for frame, _ in sampled
        ]
        durations = [max(dur * step, 40) for _, dur in sampled]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        paletted[0].save(
            out_path,
            format="GIF",
            save_all=True,
            append_images=paletted[1:],
            duration=durations,
            loop=0,
            optimize=True,
        )
        if out_path.stat().st_size < max_bytes:
            return

    raise RuntimeError(
        f"GIF {out_path} remained {out_path.stat().st_size} bytes (>= {max_bytes})"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Dahri brand assets.")
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=Path.home() / "Downloads",
        help="Directory containing master PNG/GIF assets (default: ~/Downloads)",
    )
    args = parser.parse_args(argv)

    source_dir = args.source_dir.expanduser().resolve()
    resolved = {
        key: resolve_nfc_file(source_dir, fname) for key, fname in SOURCE_FILES.items()
    }

    mac_res = REPO_ROOT / "packages/dahri-mac-helper/Resources"
    web_pub = REPO_ROOT / "packages/dahri-ui/public"
    docs_brand = REPO_ROOT / "docs/assets/brand"

    # 1. AppIconSource.png (1024x1024 squircle RGBA)
    build_app_icon_source(resolved["mascot"], mac_res / "AppIconSource.png")

    # 2-5. MenuBarRest & MenuBarActive (1x 18x18 & @2x 36x36 pure-black templates)
    build_menubar_template(
        resolved["menubar_rest"],
        mac_res / "MenuBarRest.png",
        mac_res / "MenuBarRest@2x.png",
    )
    build_menubar_template(
        resolved["menubar_active"],
        mac_res / "MenuBarActive.png",
        mac_res / "MenuBarActive@2x.png",
    )

    # 6. favicon.svg
    web_pub.mkdir(parents=True, exist_ok=True)
    (web_pub / "favicon.svg").write_text(FAVICON_SVG, encoding="utf-8")

    # 7. favicon-32x32.png
    build_rgb_png(resolved["mascot"], web_pub / "favicon-32x32.png", 32, 6_000)

    # 8. apple-touch-icon.png
    build_rgb_png(resolved["mascot"], web_pub / "apple-touch-icon.png", 180, 60_000)

    # 9. docs/assets/brand/dahri-wordmark-hero.png
    build_rgb_png(
        resolved["wordmark"],
        docs_brand / "dahri-wordmark-hero.png",
        512,
        220_000,
    )

    # 10. docs/assets/brand/dahri-idle-bounce.gif
    build_optimized_gif(
        resolved["idle_gif"],
        docs_brand / "dahri-idle-bounce.gif",
        size=260,
        max_bytes=450_000,
    )

    outputs = [
        mac_res / "AppIconSource.png",
        mac_res / "MenuBarRest.png",
        mac_res / "MenuBarRest@2x.png",
        mac_res / "MenuBarActive.png",
        mac_res / "MenuBarActive@2x.png",
        web_pub / "favicon.svg",
        web_pub / "favicon-32x32.png",
        web_pub / "apple-touch-icon.png",
        docs_brand / "dahri-wordmark-hero.png",
        docs_brand / "dahri-idle-bounce.gif",
    ]
    for path in outputs:
        rel = path.relative_to(REPO_ROOT)
        print(f"OK  {rel} ({path.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
