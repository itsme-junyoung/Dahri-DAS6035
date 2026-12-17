"""Safe OS file preview (O_NOFOLLOW/inode/magic-bytes/Seatbelt) and Finder reveal."""

from __future__ import annotations

import asyncio
import base64
import errno
import os
import sys
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    DahriError,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.policy.seatbelt import (
    resize_image_1280px_sandboxed,
    run_in_file_mole_sandbox,
)
from dahri_core.ports.platform import InMemoryFakePlatformAdapter
from dahri_core.schemas import ActionBatchPlan, FileRevealRequest, FileRevealResponse
from dahri_core.steward.agent_paths import in_agent_data
from dahri_core.storage.exclusions import STEWARD_QUARANTINE_CACHE_ROOTS

PREVIEW_IMAGE_EXTS: frozenset[str] = frozenset({"png", "jpg", "jpeg", "webp", "gif"})
MAX_PREVIEW_BYTES = 15 * 1024 * 1024


@dataclass(frozen=True)
class FilePreviewData:
    """Rendered preview payload, verified MIME type, and security headers."""

    payload: bytes
    media_type: str
    headers: dict[str, str]


def _not_found(message: str, *, param: str | None = None) -> ValidationDahriError:
    err = ValidationDahriError(message, param=param, details={"subcode": SUBCODE_NOT_FOUND})
    err.http_status = 404
    return err


def _dataless_conflict(message: str) -> PolicyDeniedError:
    err = PolicyDeniedError(message, details={"subcode": "E_DATALESS"})
    err.http_status = 409
    return err


def detect_image_media_type(header: bytes) -> str | None:
    """Identify supported preview image MIME types from magic bytes."""
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "image/webp"
    return None


def _read_and_render_preview_real_disk(
    file_path: Path,
    *,
    file_id: str,
    expected_inode: int,
    mtime_ns: int,
    contains_pii: bool,
    size: Literal["thumb", "full"],
    state: Any,
) -> tuple[bytes, str]:
    """Open file safely with O_NOFOLLOW + (st_dev, st_ino) + magic bytes; thumb via Process-3 Seatbelt."""
    try:
        lstat_res = os.lstat(file_path)
    except FileNotFoundError as exc:
        raise _not_found(f"Preview file missing on disk: {file_id}", param="file_id") from exc
    except OSError as exc:
        raise _not_found(f"Preview file inaccessible: {file_id}", param="file_id") from exc

    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(file_path), open_flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise PolicyDeniedError(
                f"Symlink blocked during preview open: {file_id}",
                param="file_id",
                details={"subcode": "E_SYMLINK_ESCAPE"},
            ) from exc
        if exc.errno == errno.ENOENT:
            raise _not_found(f"Preview file missing on disk: {file_id}", param="file_id") from exc
        raise PolicyDeniedError(
            f"Cannot open preview file safely: {file_id}",
            param="file_id",
        ) from exc

    try:
        fstat_res = os.fstat(fd)
        if (
            fstat_res.st_ino != expected_inode
            or fstat_res.st_ino != lstat_res.st_ino
            or fstat_res.st_dev != lstat_res.st_dev
        ):
            raise ToctouAnchorDriftError(
                f"Preview file (st_dev, st_ino) drifted before read: {file_id}",
                param="file_id",
            )
        if fstat_res.st_size > MAX_PREVIEW_BYTES:
            raise ValidationDahriError(
                "Preview image exceeds maximum allowed size (15 MiB)",
                param="file_id",
            )

        header = os.read(fd, 16)
        media_type = detect_image_media_type(header)
        if media_type is None:
            raise ValidationDahriError(
                "File header magic bytes do not match a supported image format",
                param="file_id",
            )

        if size == "full":
            chunks = [header]
            total = len(header)
            while True:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PREVIEW_BYTES:
                    raise ValidationDahriError(
                        "Preview image exceeds maximum allowed size (15 MiB)",
                        param="file_id",
                    )
                chunks.append(chunk)
            return b"".join(chunks), media_type
    finally:
        os.close(fd)

    # size == "thumb": ADR-0002 Process-3 Seatbelt isolated thumbnail generation (<=480px JPEG)
    state.config.ensure_data_dirs()
    if contains_pii:
        # ADR-0010: Never write PII thumbnail bytes to tmp_dir; stream resized JPEG in-memory via Process-3 stdout
        with tempfile.TemporaryDirectory(
            dir=state.config.tmp_dir, prefix="thumb-pii-"
        ) as tmp_dir:
            resize_stdout_script = (
                "import base64, io, sys; from PIL import Image; "
                "img = Image.open(sys.argv[1]).convert('RGB'); "
                "img.thumbnail((int(sys.argv[2]), int(sys.argv[2])), Image.Resampling.LANCZOS); "
                "buf = io.BytesIO(); "
                "img.save(buf, format='JPEG', quality=int(sys.argv[3]), optimize=True); "
                "sys.stdout.write(base64.b64encode(buf.getvalue()).decode('ascii'))"
            )
            src_resolved = file_path.resolve()
            res = run_in_file_mole_sandbox(
                [
                    sys.executable,
                    "-c",
                    resize_stdout_script,
                    str(src_resolved),
                    "480",
                    "82",
                ],
                config=state.config,
                read_roots=[src_resolved.parent],
                worker_tmp_dir=Path(tmp_dir),
                timeout_s=15.0,
            )
            if res.returncode != 0 or not res.stdout.strip():
                raise PolicyDeniedError(
                    f"PII preview could not be rendered safely in memory: {file_id}",
                    param="file_id",
                )
            thumb_bytes = base64.b64decode(res.stdout.strip())
        return thumb_bytes, "image/jpeg"

    thumbs_dir = state.config.tmp_dir / "thumbs"
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    cache_path = thumbs_dir / f"{file_id}_{mtime_ns}.jpg"
    if cache_path.is_file():
        return cache_path.read_bytes(), "image/jpeg"

    tmp_out = thumbs_dir / f".{file_id}_{uuid.uuid4().hex[:8]}.jpg"
    try:
        resize_image_1280px_sandboxed(
            file_path,
            config=state.config,
            output_jpeg_path=tmp_out,
            max_edge=480,
            jpeg_quality=82,
        )
        thumb_bytes = tmp_out.read_bytes()
        os.replace(tmp_out, cache_path)
        return thumb_bytes, "image/jpeg"
    except BaseException:
        tmp_out.unlink(missing_ok=True)
        raise


async def load_file_preview(
    file_id: str,
    state: Any,
    *,
    size: Literal["thumb", "full"] = "thumb",
) -> FilePreviewData:
    """Validate anchor/fence/magic-bytes and render an image preview for `file_id`."""
    with state.db.read_connection() as conn:
        row = conn.execute(
            """
            SELECT file_id, volume_uuid, inode, current_path, ext, mtime_ns,
                   is_dataless, contains_pii
            FROM files
            WHERE file_id = ? AND is_purged = 0 AND is_stale = 0
            """,
            (file_id,),
        ).fetchone()

    if row is None or in_agent_data(str(row["current_path"])):
        raise _not_found(f"Preview file not found: {file_id}", param="file_id")

    ext_norm = str(row["ext"]).lstrip(".").lower()
    if ext_norm not in PREVIEW_IMAGE_EXTS:
        raise _not_found(f"File is not a previewable image: {file_id}", param="file_id")

    contains_pii = int(row["contains_pii"]) == 1
    db_dataless = int(row["is_dataless"]) == 1
    expected_vol = str(row["volume_uuid"])
    expected_ino = int(row["inode"])
    mtime_ns = int(row["mtime_ns"])
    file_path = Path(str(row["current_path"])).expanduser()

    if db_dataless:
        raise _dataless_conflict(
            f"iCloud에만 있는 파일은 자동으로 내려받지 않아 미리보기를 생략해요: {file_id}"
        )

    is_fake_platform = isinstance(state.platform, InMemoryFakePlatformAdapter)
    if not is_fake_platform and file_path.is_symlink():
        raise PolicyDeniedError(
            f"Symlink preview rejected: {file_id}",
            param="file_id",
            details={"subcode": "E_SYMLINK_ESCAPE"},
        )

    try:
        stat = state.platform.stat_identity(file_path)
    except (DahriError, OSError, FileNotFoundError) as exc:
        raise _not_found(f"Preview file missing on disk: {file_id}", param="file_id") from exc

    if stat.is_dataless:
        raise _dataless_conflict(
            f"iCloud에만 있는 파일은 자동으로 내려받지 않아 미리보기를 생략해요: {file_id}"
        )

    allowed_roots: list[Path] = [
        *state.config.w1_managed_roots,
        *state.config.canonical_destinations.values(),
        state.config.sample_inbox_dir,
    ]
    if stat.is_symlink or state.policy.check_symlink_escape(file_path, stat, allowed_roots):
        raise PolicyDeniedError(
            f"Symlink or scope escape blocked during preview: {file_id}",
            param="file_id",
            details={"subcode": "E_SYMLINK_ESCAPE"},
        )
    if not state.policy.is_under_any_root(file_path, allowed_roots):
        raise PolicyDeniedError(
            f"Preview file is outside authorized roots: {file_id}",
            param="file_id",
        )
    fence_reason = state.policy.check_sacred_fence(
        file_path,
        stat=stat,
        managed_roots=allowed_roots,
    )
    if fence_reason is not None:
        raise PolicyDeniedError(
            f"Preview blocked by Sacred Workspace Fence: {fence_reason}",
            param="file_id",
            details={"subcode": "E_SACRED_FENCE"},
        )

    if stat.volume_uuid != expected_vol or stat.inode != expected_ino:
        raise ToctouAnchorDriftError(
            f"Preview file anchor (volume_uuid, inode) drifted: {file_id}",
            param="file_id",
        )
    if stat.size_bytes > MAX_PREVIEW_BYTES:
        raise ValidationDahriError(
            "Preview image exceeds maximum allowed size (15 MiB)",
            param="file_id",
        )

    async with state.preview_semaphore:
        if isinstance(state.platform, InMemoryFakePlatformAdapter):
            raw_bytes = state.platform._get_entry(file_path).content
            detected_type = detect_image_media_type(raw_bytes[:16])
            if detected_type is None:
                raise ValidationDahriError(
                    "File header magic bytes do not match a supported image format",
                    param="file_id",
                )
            payload = raw_bytes
            media_type = detected_type
        else:
            payload, media_type = await asyncio.to_thread(
                _read_and_render_preview_real_disk,
                file_path,
                file_id=file_id,
                expected_inode=expected_ino,
                mtime_ns=mtime_ns,
                contains_pii=contains_pii,
                size=size,
                state=state,
            )

    headers = {
        "Cache-Control": "private, no-store" if contains_pii else "private, max-age=30",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox",
        "Cross-Origin-Resource-Policy": "same-origin",
    }
    return FilePreviewData(payload=payload, media_type=media_type, headers=headers)


async def reveal_file_in_finder(
    req: FileRevealRequest,
    state: Any,
) -> FileRevealResponse:
    """Validate authorization, SacredFences, and file anchor, then reveal target in Finder."""
    provided = [v for v in (req.file_id, req.entry_id, req.batch_id) if v is not None and v.strip()]
    if len(provided) != 1:
        raise ValidationDahriError(
            "Exactly one of file_id, entry_id, or batch_id must be provided",
            param="file_id",
        )

    target_path_str: str | None = None
    expected_identity: tuple[str, int] | None = None
    include_w3_roots = False

    with state.db.read_connection() as conn:
        if req.file_id:
            f_row = conn.execute(
                "SELECT current_path, is_purged, volume_uuid, inode FROM files WHERE file_id = ?",
                (req.file_id,),
            ).fetchone()
            if f_row is None or int(f_row["is_purged"]) == 1:
                raise _not_found(f"File not found: {req.file_id}", param="file_id")
            target_path_str = str(f_row["current_path"])
            expected_identity = str(f_row["volume_uuid"]), int(f_row["inode"])
        elif req.entry_id:
            e_row = conn.execute(
                "SELECT state, pre_path, post_path, op_kind FROM undo_ledger WHERE entry_id = ?",
                (req.entry_id,),
            ).fetchone()
            if e_row is None:
                raise _not_found(f"Ledger entry not found: {req.entry_id}", param="entry_id")
            use_post = str(e_row["state"]) in ("VERIFIED", "EXECUTED") and e_row["post_path"]
            target_path_str = str(e_row["post_path"]) if use_post else str(e_row["pre_path"])
            include_w3_roots = str(e_row["op_kind"]) == "quarantine_move"
        elif req.batch_id:
            e_row = conn.execute(
                """
                SELECT state, pre_path, post_path, op_kind
                FROM undo_ledger
                WHERE batch_id = ?
                ORDER BY seq_in_batch ASC
                LIMIT 1
                """,
                (req.batch_id,),
            ).fetchone()
            if e_row is not None:
                use_post = str(e_row["state"]) in ("VERIFIED", "EXECUTED") and e_row["post_path"]
                target_path_str = str(e_row["post_path"]) if use_post else str(e_row["pre_path"])
                include_w3_roots = str(e_row["op_kind"]) == "quarantine_move"
            else:
                b_row = conn.execute(
                    "SELECT plan_json, trigger_kind FROM action_batches WHERE batch_id = ?",
                    (req.batch_id,),
                ).fetchone()
                if b_row is None:
                    raise _not_found(f"Batch not found: {req.batch_id}", param="batch_id")
                plan = ActionBatchPlan.model_validate_json(str(b_row["plan_json"]))
                if not plan.actions:
                    raise _not_found(
                        f"Batch has no revealable action paths: {req.batch_id}",
                        param="batch_id",
                    )
                target_path_str = plan.actions[0].source_path
                include_w3_roots = (
                    str(b_row["trigger_kind"]) == "storage_xray"
                    or plan.actions[0].op == "quarantine_move"
                )

    assert target_path_str is not None
    target_path = Path(target_path_str).expanduser()
    if in_agent_data(target_path):
        raise PolicyDeniedError("코딩 도구 데이터는 열 수 없어요.")

    allowed_roots: list[Path] = [
        *state.config.w1_managed_roots,
        *state.config.canonical_destinations.values(),
        state.config.sample_inbox_dir,
        state.config.quarantine_dir,
    ]
    if include_w3_roots:
        allowed_roots.extend(state.config.w3_diagnostic_roots)
        # Proactive Steward `path_quarantine` sources live under the static cache roots.
        allowed_roots.extend(Path(r).expanduser() for r in STEWARD_QUARANTINE_CACHE_ROOTS)

    is_fake = isinstance(state.platform, InMemoryFakePlatformAdapter)
    if not is_fake and target_path.is_symlink():
        raise PolicyDeniedError(
            f"Symlink reveal rejected: {target_path}",
            details={"subcode": "E_SYMLINK_ESCAPE"},
        )

    fence_reason = state.policy.check_sacred_fence(
        target_path,
        stat=None,
        managed_roots=allowed_roots,
        op="quarantine_move" if include_w3_roots else None,
    )
    if fence_reason is not None:
        raise PolicyDeniedError(
            f"Reveal blocked by Sacred Workspace Fence: {fence_reason}",
            details={"subcode": "E_SACRED_FENCE"},
        )
    if not state.policy.is_under_any_root(target_path, allowed_roots):
        raise PolicyDeniedError(
            f"Reveal target is outside authorized roots: {target_path}",
        )

    try:
        stat = state.platform.stat_identity(target_path)
    except (DahriError, OSError, FileNotFoundError) as exc:
        raise _not_found(f"Reveal target does not exist: {target_path}") from exc

    if expected_identity is not None and expected_identity != (stat.volume_uuid, stat.inode):
        raise ToctouAnchorDriftError("파일이 바뀌었어요. 목록을 새로 확인해 주세요.", param="file_id")
    if stat.is_symlink or state.policy.check_symlink_escape(target_path, stat, allowed_roots):
        raise PolicyDeniedError(
            f"Symlink escape blocked during reveal: {target_path}",
            details={"subcode": "E_SYMLINK_ESCAPE"},
        )

    real_path = target_path if is_fake else Path(os.path.realpath(str(target_path)))
    executed = await asyncio.to_thread(state.platform.reveal_in_finder, real_path)
    return FileRevealResponse(revealed_path=str(real_path), executed=executed)


__all__ = [
    "MAX_PREVIEW_BYTES",
    "PREVIEW_IMAGE_EXTS",
    "FilePreviewData",
    "detect_image_media_type",
    "load_file_preview",
    "reveal_file_in_finder",
]
