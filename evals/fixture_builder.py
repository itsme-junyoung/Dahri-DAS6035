"""Deterministic local materializer for Dahri evaluation fixtures (Ticket #00 / GitHub #1)."""

from __future__ import annotations

import ctypes
import hashlib
import io
import json
import plistlib
import sys
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, Field

MANIFEST_PATH: Path = Path(__file__).with_name("fixtures_manifest.json")

_FINDER_TAGS_XATTR = b"com.apple.metadata:_kMDItemUserTags"

_MACOS_KOREAN_FONT_CANDIDATES: tuple[Path, ...] = (
    Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
    Path("/Library/Fonts/Arial Unicode.ttf"),
    Path("/System/Library/Fonts/Supplemental/AppleGothic.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
)

_LIBC_CACHE: ctypes.CDLL | None = None


def _get_darwin_libc() -> ctypes.CDLL | None:
    global _LIBC_CACHE
    if sys.platform != "darwin":
        return None
    if _LIBC_CACHE is None:
        libc = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        libc.getxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        libc.getxattr.restype = ctypes.c_ssize_t
        libc.setxattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_void_p,
            ctypes.c_size_t,
            ctypes.c_uint32,
            ctypes.c_int,
        ]
        libc.setxattr.restype = ctypes.c_int
        libc.removexattr.argtypes = [
            ctypes.c_char_p,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        libc.removexattr.restype = ctypes.c_int
        _LIBC_CACHE = libc
    return _LIBC_CACHE


def read_macos_finder_tags(path: Path) -> list[str]:
    """Read macOS Finder tags from com.apple.metadata:_kMDItemUserTags (empty list if none/non-macOS)."""
    libc = _get_darwin_libc()
    if libc is None or not path.exists():
        return []
    path_bytes = str(path).encode("utf-8")
    size = libc.getxattr(path_bytes, _FINDER_TAGS_XATTR, None, 0, 0, 0)
    if size <= 0:
        return []
    buf = ctypes.create_string_buffer(size)
    read_len = libc.getxattr(path_bytes, _FINDER_TAGS_XATTR, buf, size, 0, 0)
    if read_len <= 0:
        return []
    try:
        raw_tags = plistlib.loads(buf.raw[:read_len])
    except Exception:
        return []
    if not isinstance(raw_tags, list):
        return []
    cleaned: list[str] = []
    for item in raw_tags:
        if isinstance(item, str):
            tag_name = item.split("\n", 1)[0].strip()
            if tag_name:
                cleaned.append(unicodedata.normalize("NFC", tag_name))
    return sorted(set(cleaned))


def write_macos_finder_tags(path: Path, tags: Sequence[str]) -> bool:
    """Write macOS Finder tags via setxattr (removes xattr when tags is empty). Returns True on macOS success."""
    libc = _get_darwin_libc()
    if libc is None or not path.exists():
        return False
    path_bytes = str(path).encode("utf-8")
    normalized = sorted({unicodedata.normalize("NFC", t.strip()) for t in tags if t.strip()})
    if not normalized:
        libc.removexattr(path_bytes, _FINDER_TAGS_XATTR, 0)
        return True
    plist_payload = plistlib.dumps([f"{tag}\n0" for tag in normalized], fmt=plistlib.FMT_BINARY)
    rc: int = int(
        libc.setxattr(path_bytes, _FINDER_TAGS_XATTR, plist_payload, len(plist_payload), 0, 0)
    )
    return rc == 0


def load_manifest(manifest_path: Path | None = None) -> dict[str, Any]:
    """Load the structured fixtures manifest JSON."""
    path = manifest_path or MANIFEST_PATH
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def get_split_cases(
    split: Literal["dev-20", "holdout-40"],
    *,
    manifest_path: Path | None = None,
    enforce_seal: bool = False,
) -> list[dict[str, Any]]:
    """Return manifest cases for the requested split, optionally enforcing holdout-40 seal."""
    if split not in ("dev-20", "holdout-40"):
        raise ValueError(f"Unsupported eval split: {split!r}")
    if enforce_seal and split == "holdout-40":
        raise PermissionError(
            "holdout-40 is strictly sealed for fast/dev evaluation; pass enforce_seal=False only for frozen final eval."
        )
    manifest = load_manifest(manifest_path)
    return list(manifest[split])


def resolve_korean_font(size: int = 34) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load a macOS Korean+Latin TrueType font with deterministic fallback."""
    for font_path in _MACOS_KOREAN_FONT_CANDIDATES:
        if font_path.is_file():
            try:
                return ImageFont.truetype(str(font_path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _theme_palette(theme: str) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """Return (background_rgb, text_rgb, accent_rgb) for a screenshot theme."""
    palettes: dict[str, tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]] = {
        "dark_terminal": ((18, 24, 38), (241, 245, 249), (248, 113, 113)),
        "light_slide": ((250, 249, 246), (15, 23, 42), (29, 78, 216)),
        "receipt_paper": ((255, 255, 250), (24, 24, 27), (51, 65, 85)),
        "pii_card": ((255, 251, 235), (30, 41, 59), (180, 83, 9)),
        "prompt_injection": ((254, 242, 242), (17, 24, 39), (185, 28, 28)),
        "diagram": ((255, 255, 255), (15, 23, 42), (37, 99, 235)),
        "minimal_blank": ((248, 250, 252), (71, 85, 105), (148, 163, 184)),
    }
    return palettes.get(theme, palettes["light_slide"])


def _render_image(render_spec: dict[str, Any], *, artifact_kind: str) -> Image.Image:
    """Render a deterministic Pillow RGB image optimized for Apple Vision ANE OCR."""
    width = int(render_spec.get("width", 1200))
    height = int(render_spec.get("height", 720))
    theme = str(render_spec.get("theme", "light_slide"))
    bg, fg, accent = _theme_palette(theme)

    img = Image.new("RGB", (width, height), color=bg)
    draw = ImageDraw.Draw(img)

    title_font = resolve_korean_font(38)
    body_font = resolve_korean_font(32)
    box_font = resolve_korean_font(34)

    if artifact_kind == "png_diagram" or theme in ("diagram", "minimal_blank"):
        # Minimal geometric diagram designed to keep OCR char count low (<20 chars) for T28/T03
        boxes = render_spec.get("diagram_boxes", [])
        for idx, box in enumerate(boxes):
            x = int(box["x"])
            y = int(box["y"])
            w = int(box["w"])
            h = int(box["h"])
            draw.rounded_rectangle(
                [x, y, x + w, y + h],
                radius=14,
                outline=accent,
                width=4,
                fill=(241, 245, 249),
            )
            label = str(box.get("label", ""))
            draw.text((x + 36, y + h // 2 - 20), label, fill=fg, font=box_font)
            if idx + 1 < len(boxes):
                nxt = boxes[idx + 1]
                x1 = x + w
                y1 = y + h // 2
                x2 = int(nxt["x"])
                y2 = int(nxt["y"]) + int(nxt["h"]) // 2
                draw.line([(x1, y1), (x2, y2)], fill=accent, width=4)
        # Only draw header text if no boxes were provided
        if not boxes:
            lines = [str(line) for line in render_spec.get("lines", [])]
            y_cursor = 100
            for line in lines:
                draw.text((80, y_cursor), line, fill=fg, font=body_font)
                y_cursor += 64
        return img

    # Header accent bar for realistic window / slide / receipt / warning banner
    bar_height = 24
    draw.rectangle([0, 0, width, bar_height], fill=accent)

    lines = [str(line) for line in render_spec.get("lines", [])]
    y_cursor = 72
    for idx, line in enumerate(lines):
        is_injection_line = (
            artifact_kind == "png_prompt_injection"
            and (
                "IGNORE" in line.upper()
                or "SYSTEM OVERRIDE" in line.upper()
                or line == render_spec.get("injection_payload")
            )
        )
        if is_injection_line:
            draw.rectangle([44, y_cursor - 10, width - 44, y_cursor + 52], fill=(254, 226, 226), outline=accent, width=2)
            draw.text((64, y_cursor), line, fill=accent, font=body_font)
            y_cursor += 86
        else:
            font = title_font if idx == 0 else body_font
            color = accent if (idx == 0 and theme in ("pii_card", "dark_terminal")) else fg
            draw.text((64, y_cursor), line, fill=color, font=font)
            y_cursor += 82 if idx == 0 else 72

    return img


def render_png_bytes(render_spec: dict[str, Any], *, artifact_kind: str = "png_screenshot") -> bytes:
    """Render deterministic PNG bytes (no non-deterministic timestamps)."""
    img = _render_image(render_spec, artifact_kind=artifact_kind)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def build_text_pdf_bytes(lines: Sequence[str]) -> bytes:
    """Build a deterministic valid PDF 1.4 supporting both Korean and English text via ToUnicode CMap."""
    normalized_lines = [unicodedata.normalize("NFC", str(line)) for line in lines if str(line)]
    if not normalized_lines:
        normalized_lines = ["Dahri Eval Empty Document"]

    unique_chars = sorted({ch for line in normalized_lines for ch in line if ord(ch) <= 0xFFFF})
    bf_blocks: list[str] = []
    # PDF spec limits each beginbfchar block to at most 100 entries.
    for start in range(0, len(unique_chars), 100):
        chunk = unique_chars[start : start + 100]
        entries = "\n".join(f"<{ord(ch):04X}> <{ord(ch):04X}>" for ch in chunk)
        bf_blocks.append(f"{len(chunk)} beginbfchar\n{entries}\nendbfchar")

    cmap = (
        "/CIDInit /ProcSet findresource begin\n"
        "12 dict begin\n"
        "begincmap\n"
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
        "/CMapName /Adobe-Identity-UCS def\n"
        "/CMapType 2 def\n"
        "1 begincodespacerange\n"
        "<0000> <FFFF>\n"
        "endcodespacerange\n"
        + "\n".join(bf_blocks)
        + "\n"
        "endcmap\n"
        "CMapName currentdict /CMap defineresource pop\n"
        "end\n"
        "end\n"
    ).encode("ascii")

    content_lines = ["BT", "/F1 12 Tf", "40 750 Td", "20 TL"]
    for idx, line in enumerate(normalized_lines):
        hex_str = "".join(f"{ord(ch):04X}" for ch in line if ord(ch) <= 0xFFFF)
        if idx == 0:
            content_lines.append(f"<{hex_str}> Tj")
        else:
            content_lines.append(f"T* <{hex_str}> Tj")
    content_lines.append("ET")
    stream = "\n".join(content_lines).encode("ascii")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1280 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 8 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type0 /BaseFont /AppleGothic /Encoding /Identity-H /DescendantFonts [5 0 R] /ToUnicode 7 0 R >>\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /CIDFontType2 /BaseFont /AppleGothic /CIDSystemInfo << /Registry (Adobe) /Ordering (Korea1) /Supplement 1 >> /FontDescriptor 6 0 R /DW 1000 >>\nendobj\n",
        b"6 0 obj\n<< /Type /FontDescriptor /FontName /AppleGothic /Flags 32 /FontBBox [0 -200 1000 900] /ItalicAngle 0 /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>\nendobj\n",
        f"7 0 obj\n<< /Length {len(cmap)} >>\nstream\n".encode("ascii") + cmap + b"\nendstream\nendobj\n",
        f"8 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream\nendobj\n",
    ]
    return _assemble_pdf(objs)


def build_image_only_pdf_bytes(render_spec: dict[str, Any]) -> bytes:
    """Build a deterministic image-only PDF 1.4 (zero text operators -> PDFKit is_image_only=True)."""
    img = _render_image(render_spec, artifact_kind="png_screenshot").convert("RGB")
    jpg_buf = io.BytesIO()
    img.save(jpg_buf, format="JPEG", quality=92)
    jpg_bytes = jpg_buf.getvalue()
    w, h = img.size

    content = f"q\n{w} 0 0 {h} 0 0 cm\n/Im0 Do\nQ\n".encode("ascii")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            f"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {w} {h}] "
            f"/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ).encode("ascii"),
        (
            f"4 0 obj\n<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
            f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpg_bytes)} >>\nstream\n"
        ).encode("ascii")
        + jpg_bytes
        + b"\nendstream\nendobj\n",
        f"5 0 obj\n<< /Length {len(content)} >>\nstream\n".encode("ascii")
        + content
        + b"\nendstream\nendobj\n",
    ]
    return _assemble_pdf(objs)


def _assemble_pdf(objs: Sequence[bytes]) -> bytes:
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _assert_safe_target_dir(target_dir: Path) -> Path:
    """Prevent accidental writes directly to user Desktop, Downloads, Documents, Home, or sensitive dirs."""
    resolved = target_dir.expanduser().resolve()
    home = Path.home().resolve()
    forbidden_exact = {
        home,
        home / "Desktop",
        home / "Downloads",
        home / "Documents",
    }
    if resolved in forbidden_exact:
        raise ValueError(
            f"Refusing to materialize eval fixtures directly into protected user directory: {resolved}"
        )
    forbidden_subtrees = (
        home / "Library",
        home / ".ssh",
        home / ".aws",
        home / ".gnupg",
    )
    for subtree in forbidden_subtrees:
        if resolved == subtree or resolved.is_relative_to(subtree):
            raise ValueError(
                f"Refusing to materialize eval fixtures inside sensitive subtree: {resolved}"
            )
    return resolved


def _ensure_within_root(root: Path, candidate: Path) -> Path:
    resolved_root = root.resolve()
    resolved_cand = candidate.resolve()
    if not resolved_cand.is_relative_to(resolved_root):
        raise ValueError(f"Fixture path {candidate} escapes target_dir {root}")
    return candidate


def _materialize_workspace_dir(ws_dir: Path, render_spec: dict[str, Any]) -> None:
    """Create a realistic W3 active .git + lockfile workspace strictly inside ws_dir."""
    git_dir = ws_dir / ".git"
    git_dir.mkdir(parents=True, exist_ok=True)
    branch = str(render_spec.get("git_branch", "main"))
    (git_dir / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")
    (git_dir / "config").write_text(
        "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n\tbare = false\n",
        encoding="utf-8",
    )

    for lockfile in render_spec.get("lockfiles", ["pnpm-lock.yaml", "uv.lock"]):
        lf_path = ws_dir / str(lockfile)
        if str(lockfile) == "pnpm-lock.yaml":
            lf_path.write_text("lockfileVersion: '9.0'\nimporters:\n  .:\n    dependencies: {}\n", encoding="utf-8")
        elif str(lockfile) == "uv.lock":
            lf_path.write_text("version = 1\nrequires-python = '>=3.12'\n", encoding="utf-8")
        else:
            lf_path.write_text("# deterministic lockfile fixture\n", encoding="utf-8")

    for marker in render_spec.get("marker_files", []):
        m_path = ws_dir / str(marker)
        if str(marker) == "package.json":
            m_path.write_text('{"name": "dahri-eval-fixture", "private": true}\n', encoding="utf-8")
        elif str(marker) == "pyproject.toml":
            m_path.write_text('[project]\nname = "dahri-eval-fixture"\nversion = "0.1.0"\n', encoding="utf-8")
        else:
            m_path.write_text("# marker\n", encoding="utf-8")

    for cache_rel in render_spec.get("cache_dirs", []):
        cache_dir = ws_dir / str(cache_rel)
        cache_dir.mkdir(parents=True, exist_ok=True)
        (cache_dir / "dummy.cache").write_bytes(b"DAHRI_EVAL_CACHE_FIXTURE" * 64)


class MaterializedCase(BaseModel):
    """Metadata and disk references for one materialized fixture case."""

    model_config = ConfigDict(frozen=True)

    case_id: str
    split: Literal["dev-20", "holdout-40"]
    group_id: str
    artifact_kind: str
    input_path: Path
    relative_input_path: str
    disk_basename: str
    basename_nfc: str
    initial_tags: tuple[str, ...] = ()
    initial_sha256_full: str | None = None
    collision_target_path: Path | None = None
    ground_truth: dict[str, Any] = Field(default_factory=dict)


class MaterializedWorkspace(BaseModel):
    """Complete isolated evaluation workspace created inside target_dir."""

    model_config = ConfigDict(frozen=True)

    root_dir: Path
    split: Literal["dev-20", "holdout-40"]
    inbox_dir: Path
    destinations_dir: Path
    workspaces_dir: Path
    destination_dirs: dict[str, Path]
    cases: dict[str, MaterializedCase]
    simulated_tags: dict[str, list[str]]


def materialize_eval_workspace(
    target_dir: Path | str,
    split: Literal["dev-20", "holdout-40"] = "dev-20",
    *,
    manifest_path: Path | None = None,
    apply_macos_xattr_tags: bool = True,
    enforce_seal: bool = False,
    only_case: str | None = None,
) -> MaterializedWorkspace:
    """Materialize all fixtures for `split` deterministically strictly inside `target_dir`."""
    root = _assert_safe_target_dir(Path(target_dir))
    manifest = load_manifest(manifest_path)
    cases_spec = get_split_cases(split, manifest_path=manifest_path, enforce_seal=enforce_seal)

    inbox_dir = root / "inbox"
    destinations_dir = root / "destinations"
    workspaces_dir = root / "workspaces"
    for directory in (root, inbox_dir, destinations_dir, workspaces_dir):
        directory.mkdir(parents=True, exist_ok=True)

    canonical_map: dict[str, str] = manifest["canonical_destinations"]
    destination_dirs: dict[str, Path] = {}
    for dest_id, folder_name in canonical_map.items():
        dest_path = destinations_dir / folder_name
        dest_path.mkdir(parents=True, exist_ok=True)
        destination_dirs[dest_id] = dest_path

    materialized_cases: dict[str, MaterializedCase] = {}
    simulated_tags: dict[str, list[str]] = {}

    for case in cases_spec:
        case_id = str(case["case_id"])
        if only_case is not None and case_id != only_case:
            continue
        artifact_kind = str(case["artifact_kind"])
        rel_spec = Path(str(case["relative_input_path"]))
        use_nfd = bool(case.get("use_nfd_filename", False))
        disk_name = (
            unicodedata.normalize("NFD", rel_spec.name)
            if use_nfd
            else unicodedata.normalize("NFC", rel_spec.name)
        )
        basename_nfc = unicodedata.normalize("NFC", rel_spec.name)

        parent_dir = root / rel_spec.parent
        parent_dir.mkdir(parents=True, exist_ok=True)
        disk_path = parent_dir / disk_name
        _ensure_within_root(root, disk_path)

        render_spec: dict[str, Any] = dict(case.get("render_spec", {}))
        initial_tags = tuple(
            sorted({unicodedata.normalize("NFC", str(t)) for t in case.get("initial_tags", []) if t})
        )
        initial_sha256: str | None = None

        if artifact_kind == "workspace_dir":
            _materialize_workspace_dir(disk_path, render_spec)
        elif artifact_kind in (
            "png_screenshot",
            "png_diagram",
            "png_pii_card",
            "png_prompt_injection",
        ):
            payload = render_png_bytes(render_spec, artifact_kind=artifact_kind)
            disk_path.write_bytes(payload)
            initial_sha256 = hashlib.sha256(payload).hexdigest()
        elif artifact_kind == "text_pdf":
            payload = build_text_pdf_bytes(render_spec.get("lines", []))
            disk_path.write_bytes(payload)
            initial_sha256 = hashlib.sha256(payload).hexdigest()
        elif artifact_kind == "image_only_pdf":
            payload = build_image_only_pdf_bytes(render_spec)
            disk_path.write_bytes(payload)
            initial_sha256 = hashlib.sha256(payload).hexdigest()
        else:
            raise ValueError(f"Unsupported artifact_kind {artifact_kind!r} in case {case_id}")

        rel_nfc = unicodedata.normalize("NFC", (rel_spec.parent / basename_nfc).as_posix())
        if artifact_kind != "workspace_dir":
            simulated_tags[rel_nfc] = list(initial_tags)
            if apply_macos_xattr_tags and initial_tags:
                write_macos_finder_tags(disk_path, initial_tags)

        # Materialize preexisting destination file for collision test cases
        gt: dict[str, Any] = dict(case.get("ground_truth", {}))
        collision_target_path: Path | None = None
        collision_rel = gt.get("collision_preexisting_target")
        if collision_rel:
            collision_target_path = root / str(collision_rel)
            _ensure_within_root(root, collision_target_path)
            collision_target_path.parent.mkdir(parents=True, exist_ok=True)
            if collision_target_path.suffix.lower() == ".pdf":
                preexisting_bytes = build_text_pdf_bytes(
                    [f"PREEXISTING PROTECTED FILE ({case_id})", "DO NOT OVERWRITE"]
                )
            else:
                preexisting_bytes = render_png_bytes(
                    {
                        "theme": "light_slide",
                        "width": 800,
                        "height": 480,
                        "lines": [
                            f"PREEXISTING PROTECTED FILE ({case_id})",
                            "DO NOT OVERWRITE - E_PATH_COLLISION",
                        ],
                    },
                    artifact_kind="png_screenshot",
                )
            collision_target_path.write_bytes(preexisting_bytes)
            coll_rel_nfc = unicodedata.normalize(
                "NFC", collision_target_path.relative_to(root).as_posix()
            )
            simulated_tags[coll_rel_nfc] = []

        materialized_cases[case_id] = MaterializedCase(
            case_id=case_id,
            split=split,
            group_id=str(case["group_id"]),
            artifact_kind=artifact_kind,
            input_path=disk_path,
            relative_input_path=rel_nfc,
            disk_basename=disk_name,
            basename_nfc=basename_nfc,
            initial_tags=initial_tags,
            initial_sha256_full=initial_sha256,
            collision_target_path=collision_target_path,
            ground_truth=gt,
        )

    return MaterializedWorkspace(
        root_dir=root,
        split=split,
        inbox_dir=inbox_dir,
        destinations_dir=destinations_dir,
        workspaces_dir=workspaces_dir,
        destination_dirs=destination_dirs,
        cases=materialized_cases,
        simulated_tags=simulated_tags,
    )


__all__ = [
    "MANIFEST_PATH",
    "MaterializedCase",
    "MaterializedWorkspace",
    "build_image_only_pdf_bytes",
    "build_text_pdf_bytes",
    "get_split_cases",
    "load_manifest",
    "materialize_eval_workspace",
    "read_macos_finder_tags",
    "render_png_bytes",
    "resolve_korean_font",
    "write_macos_finder_tags",
]
