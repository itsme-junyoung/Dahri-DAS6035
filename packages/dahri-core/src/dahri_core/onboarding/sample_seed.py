"""Isolated, offline-resilient 3-file onboarding sandbox seeder and 1-click cleanup."""

from __future__ import annotations

import asyncio
import io
import json
import os
import unicodedata
from collections.abc import Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from PIL import Image, ImageDraw, ImageFont

from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import (
    ActionBatchPlan,
    SampleCleanupResponse,
    SampleSeedResponse,
)

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

SAMPLE_PROMPT_HASH = "sha256:sample-seed"

SAMPLE_ASSET_NAMES: tuple[str, str, str] = (
    "DAS6035_lecture_week12_agentops.png",
    "PyTorch_CUDA_OOM_traceback_20261207.png",
    "Yonsei_AI_Lab_Seminar_Receipt_202612.pdf",
)

_MACOS_FONT_CANDIDATES: tuple[Path, ...] = (
    Path("/System/Library/Fonts/AppleSDGothicNeo.ttc"),
    Path("/Library/Fonts/Arial Unicode.ttf"),
    Path("/System/Library/Fonts/Supplemental/AppleGothic.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
)


def _load_font(size: int = 32) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in _MACOS_FONT_CANDIDATES:
        if candidate.is_file():
            try:
                return ImageFont.truetype(str(candidate), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _render_sample_png(
    *,
    lines: Sequence[str],
    bg: tuple[int, int, int],
    fg: tuple[int, int, int],
    accent: tuple[int, int, int],
) -> bytes:
    width, height = 1080, 640
    img = Image.new("RGB", (width, height), color=bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, width, 22], fill=accent)

    title_font = _load_font(36)
    body_font = _load_font(28)
    y = 64
    for idx, line in enumerate(lines):
        font = title_font if idx == 0 else body_font
        color = accent if idx == 0 else fg
        draw.text((56, y), line, fill=color, font=font)
        y += 78 if idx == 0 else 64

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()


def _build_sample_pdf(lines: Sequence[str]) -> bytes:
    """Build a valid minimal PDF 1.4 with Korean+English ToUnicode CMap."""
    normalized = [unicodedata.normalize("NFC", ln) for ln in lines if ln]
    if not normalized:
        normalized = ["Dahri Sample Receipt"]

    unique_chars = sorted({ch for line in normalized for ch in line if ord(ch) <= 0xFFFF})
    bf_blocks: list[str] = []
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
    for idx, line in enumerate(normalized):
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


def _sample_asset_specs() -> list[tuple[str, bytes, str, bool]]:
    """Return (filename, bytes_payload, text_content, is_pdf) for the 3 sandbox assets."""
    lecture_lines = [
        "DAS6035 AI AgentOps - Week 12 Lecture Slide",
        "연세대학교 DAS6035 강의: 무유출 로컬 에이전트 아키텍처",
        "CaMeL Data/Control Separation & Inode WAL Undo",
        "기말 발표 및 평가 루브릭 안내 (2026-12-07)",
    ]
    oom_lines = [
        "Traceback (most recent call last): PyTorch CUDA OOM",
        "RuntimeError: CUDA out of memory. Tried to allocate 2.40 GiB",
        "File train_eval.py, line 142, in forward()",
        "Action: reduce batch_size=16 or switch to Q4_K_M profile",
    ]
    receipt_lines = [
        "Yonsei AI Lab Seminar Receipt (2026-12)",
        "연세대학교 AI 연구실 세미나 다과 영수증",
        "결제 금액: 48,000원 / 승인번호: 20261207",
        "구분: 연구실 세미나 행정 정산 (영수증)",
    ]
    return [
        (
            SAMPLE_ASSET_NAMES[0],
            _render_sample_png(
                lines=lecture_lines,
                bg=(250, 249, 246),
                fg=(25, 24, 22),
                accent=(27, 77, 126),
            ),
            "\n".join(lecture_lines),
            False,
        ),
        (
            SAMPLE_ASSET_NAMES[1],
            _render_sample_png(
                lines=oom_lines,
                bg=(18, 24, 38),
                fg=(241, 245, 249),
                accent=(248, 113, 113),
            ),
            "\n".join(oom_lines),
            False,
        ),
        (
            SAMPLE_ASSET_NAMES[2],
            _build_sample_pdf(receipt_lines),
            "\n".join(receipt_lines),
            True,
        ),
    ]


def materialize_sample_files(sample_dir: Path, platform: PlatformAdapter) -> list[Path]:
    """Create the 3 isolated onboarding sample assets inside `sample_dir` (and seed fake platform if used)."""
    sample_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for filename, payload, text, is_pdf in _sample_asset_specs():
        target = sample_dir / filename
        target.write_bytes(payload)
        if isinstance(platform, InMemoryFakePlatformAdapter):
            platform.seed_file(
                target,
                content=payload,
                ocr_text="" if is_pdf else text,
                pdf_text=text if is_pdf else "",
                pdf_pages=1 if is_pdf else 0,
                pdf_is_image_only=False,
            )
        paths.append(target)
    return paths


def _sample_files_intact(sample_dir: Path, platform: PlatformAdapter) -> bool:
    for name in SAMPLE_ASSET_NAMES:
        p = sample_dir / name
        if isinstance(platform, InMemoryFakePlatformAdapter):
            try:
                platform.stat_identity(p)
            except Exception:
                return False
        else:
            if not p.is_file():
                return False
    return True


async def seed_onboarding_samples(state: DahriAppState) -> SampleSeedResponse:
    """Idempotently seed 3 isolated sandbox assets and stage a Soft-Organize (write_tags) batch."""
    sample_dir = state.config.sample_inbox_dir

    # Idempotency check: return existing active staged sandbox batch if files are intact
    with state.db.read_connection() as conn:
        existing = conn.execute(
            """
            SELECT batch_id, plan_id, run_id, plan_json
            FROM action_batches
            WHERE prompt_hash = ?
              AND status IN ('AWAITING_ANSWER', 'AWAITING_APPROVAL', 'AUTO_READY')
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (SAMPLE_PROMPT_HASH,),
        ).fetchone()

        if existing is not None and _sample_files_intact(sample_dir, state.platform):
            existing_run_id = str(existing["run_id"])
            plan = ActionBatchPlan.model_validate_json(str(existing["plan_json"]))
            plan_span = conn.execute(
                """
                SELECT payload_summary_json
                FROM trace_spans
                WHERE run_id = ? AND phase = 'PLAN'
                ORDER BY step_index DESC
                LIMIT 1
                """,
                (existing_run_id,),
            ).fetchone()
            was_fallback = False
            if plan_span is not None and plan_span["payload_summary_json"]:
                try:
                    parsed = json.loads(str(plan_span["payload_summary_json"]))
                    was_fallback = bool(isinstance(parsed, dict) and parsed.get("demo_fallback"))
                except json.JSONDecodeError:
                    was_fallback = False
            mode: Literal["local_llm", "offline_demo_fallback"] = (
                "offline_demo_fallback" if was_fallback else "local_llm"
            )
            return SampleSeedResponse(
                sample_dir=str(sample_dir),
                seeded_files=[str(sample_dir / name) for name in SAMPLE_ASSET_NAMES],
                run_id=existing_run_id,
                batch_id=str(existing["batch_id"]),
                plan_id=str(existing["plan_id"]),
                staged_count=len(plan.actions),
                already_seeded=True,
                mode=mode,
            )

    seeded_paths = await asyncio.to_thread(materialize_sample_files, sample_dir, state.platform)
    result = await state.orchestrator.scan_and_stage(
        seeded_paths,
        trigger_kind="manual",
        soft_only=True,
        skip_double_stat=True,
        max_tier=1,
        prompt_hash_override=SAMPLE_PROMPT_HASH,
        allow_offline_fallback=True,
    )
    for obs in result.observations:
        await asyncio.to_thread(state.index.upsert_observation, obs)

    state.broadcaster.publish(
        "batch_staged",
        run_id=result.run_id,
        data={
            "batch_id": result.batch_id,
            "plan_id": result.plan.plan_id,
            "status": result.status,
            "action_count": len(result.plan.actions),
            "is_sandbox": True,
        },
    )
    return SampleSeedResponse(
        sample_dir=str(sample_dir),
        seeded_files=[str(p) for p in seeded_paths],
        run_id=result.run_id,
        batch_id=result.batch_id,
        plan_id=result.plan.plan_id,
        staged_count=len(result.plan.actions),
        already_seeded=False,
        mode="offline_demo_fallback" if result.demo_fallback else "local_llm",
    )


async def cleanup_onboarding_samples(state: DahriAppState) -> SampleCleanupResponse:
    """Clean sandbox batches, purge sandbox index rows (is_purged=1, is_stale=1), and delete sandbox files."""
    sample_dir = state.config.sample_inbox_dir
    sample_prefixes = {
        str(sample_dir.expanduser()).rstrip("/"),
        os.path.realpath(str(sample_dir.expanduser())).rstrip("/"),
    }

    def _is_sandbox_path(raw_path: str) -> bool:
        norm = str(Path(raw_path).expanduser()).rstrip("/")
        real = os.path.realpath(norm).rstrip("/")
        for pref in sample_prefixes:
            if norm == pref or norm.startswith(f"{pref}/"):
                return True
            if real == pref or real.startswith(f"{pref}/"):
                return True
        return False

    # 1. Identify sandbox file_ids and sandbox batch_ids
    with state.db.read_connection() as conn:
        all_files = conn.execute("SELECT file_id, current_path FROM files").fetchall()
        sandbox_file_ids = [
            str(r["file_id"]) for r in all_files if _is_sandbox_path(str(r["current_path"]))
        ]
        sandbox_batches = conn.execute(
            "SELECT batch_id FROM action_batches WHERE prompt_hash = ?",
            (SAMPLE_PROMPT_HASH,),
        ).fetchall()
        sandbox_batch_ids = [str(r["batch_id"]) for r in sandbox_batches]

    # 2. Purge sandbox files from FTS/vec/short tokens & mark BOTH is_purged = 1 AND is_stale = 1
    for fid in sandbox_file_ids:
        await asyncio.to_thread(state.index.purge_file, fid)

    with state.db.write_transaction() as conn:
        if sandbox_file_ids:
            conn.executemany(
                """
                UPDATE files
                SET is_purged = 1,
                    is_stale = 1,
                    updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
                WHERE file_id = ?
                """,
                [(fid,) for fid in sandbox_file_ids],
            )
        if sandbox_batch_ids:
            placeholders = ",".join("?" for _ in sandbox_batch_ids)
            conn.execute(
                f"DELETE FROM undo_ledger WHERE batch_id IN ({placeholders})",
                tuple(sandbox_batch_ids),
            )
            conn.execute(
                f"DELETE FROM action_batches WHERE batch_id IN ({placeholders})",
                tuple(sandbox_batch_ids),
            )

    # 3. Remove physical files in sample_inbox_dir (and virtual entries in InMemoryFakePlatformAdapter)
    removed_paths: set[str] = set()
    if sample_dir.is_dir():
        for child in list(sample_dir.iterdir()):
            if child.is_file() or child.is_symlink():
                child.unlink(missing_ok=True)
                removed_paths.add(child.name)
    if isinstance(state.platform, InMemoryFakePlatformAdapter):
        for key in list(state.platform._entries.keys()):
            if _is_sandbox_path(key):
                state.platform.remove_file(key)
                removed_paths.add(Path(key).name)

    state.broadcaster.publish(
        "step_completed",
        run_id="sample-cleanup",
        data={
            "cleaned": True,
            "removed_files": len(removed_paths),
            "cleaned_batches": len(sandbox_batch_ids),
        },
    )
    return SampleCleanupResponse(
        cleaned=True,
        removed_files=len(removed_paths),
        cleaned_batches=len(sandbox_batch_ids),
    )


__all__ = [
    "SAMPLE_ASSET_NAMES",
    "SAMPLE_PROMPT_HASH",
    "cleanup_onboarding_samples",
    "materialize_sample_files",
    "seed_onboarding_samples",
]
