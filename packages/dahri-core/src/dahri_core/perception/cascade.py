"""Module M1: 3-Tier PerceptionCascade with FSEvents stabilization and 3-Tier Qwen governor."""

from __future__ import annotations

import asyncio
import errno
import os
import tempfile
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from dahri_core.config import DahriConfig
from dahri_core.errors import (
    LocalInferenceUnavailableError,
    MacOSTccDeniedError,
    ValidationDahriError,
)
from dahri_core.perception.pii_ttl import PiiTtlScan, scan_pii_and_ttl
from dahri_core.policy.seatbelt import resize_image_1280px_sandboxed
from dahri_core.ports.inference import InferenceAdapter
from dahri_core.ports.platform import InMemoryFakePlatformAdapter, PlatformAdapter
from dahri_core.schemas import (
    TEXT_DOC_EXTS,
    ArtifactObservation,
    FileAnchorStat,
    FsWatchEvent,
    HostThermalMemoryState,
    ModelProfileSpec,
)

IMAGE_EXTS: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".heic", ".heif", ".tiff", ".tif", ".gif", ".bmp"}
)
PDF_EXTS: frozenset[str] = frozenset({".pdf"})
MAX_TEXT_DOC_BYTES = 16_384

EXT_TO_UTTYPE: dict[str, str] = {
    ".png": "public.png",
    ".jpg": "public.jpeg",
    ".jpeg": "public.jpeg",
    ".webp": "org.webmproject.webp",
    ".heic": "public.heic",
    ".heif": "public.heif",
    ".tiff": "public.tiff",
    ".tif": "public.tiff",
    ".gif": "com.compuserve.gif",
    ".bmp": "com.microsoft.bmp",
    ".pdf": "com.adobe.pdf",
    ".md": "net.daringfireball.markdown",
    ".txt": "public.plain-text",
    ".csv": "public.comma-separated-values-text",
}

ResizeFn = Callable[[Path], bytes]
LedgerPostState = tuple[int, int, tuple[str, ...]]


def should_ignore_watch_event(
    event: FsWatchEvent,
    *,
    current_anchor: FileAnchorStat | None,
    known_post_states: Mapping[str, LedgerPostState],
) -> bool:
    """Suppress self-write echo events across separate watch/mutator processes (T29)."""
    if event.kind == "rescan_required" or current_anchor is None:
        return False
    recorded = known_post_states.get(event.path)
    if recorded is None:
        return False
    rec_inode, rec_mtime_ns, rec_tags = recorded
    return (
        current_anchor.inode == rec_inode
        and current_anchor.mtime_ns == rec_mtime_ns
        and tuple(current_anchor.finder_tags) == rec_tags
    )


def _needs_visual_input(chars: int, lines: int, image_only: bool, force: bool) -> bool:
    return force or image_only or chars < 20 or (chars < 40 and lines <= 2)


def _should_promote_to_tier2(
    *,
    is_image: bool,
    is_pdf: bool,
    ocr_char_count: int,
    ocr_line_count: int,
    pdf_is_image_only: bool,
    contains_pii: bool,
    host_state: HostThermalMemoryState,
    profile: ModelProfileSpec,
    max_tier: Literal[0, 1, 2],
    force_vlm: bool,
) -> bool:
    """Deterministic Tier 1 -> Tier 2 VLM promotion predicate (T15, T28, T31)."""
    if max_tier < 2:
        return False
    if contains_pii:
        return False
    if profile.profile_id == "edge-qwen-2b-q4" or profile.vlm_model is None:
        return False
    if host_state.defer_inference or (host_state.memory_pressure == "warn" and not force_vlm):
        return False
    if not (is_image or is_pdf):
        return False
    return _needs_visual_input(ocr_char_count, ocr_line_count, pdf_is_image_only, force_vlm)


@dataclass
class _Tier1Result:
    path: Path
    anchor: FileAnchorStat
    ext: str
    uttype: str
    tier: Literal[0, 1]
    ocr_text: str
    ocr_char_count: int
    ocr_line_count: int
    pdf_is_image_only: bool
    is_image: bool
    is_pdf: bool
    pii_scan: PiiTtlScan
    pdf_jpeg: bytes | None = None


class PerceptionCascade:
    """M1 3-Tier Perception Cascade: Metadata (T0) -> Apple Vision ANE/PDFKit (T1) -> Qwen VLM (T2)."""

    def __init__(
        self,
        *,
        platform: PlatformAdapter,
        inference: InferenceAdapter,
        config: DahriConfig,
        resize_fn: ResizeFn | None = None,
        double_stat_ms: int = 1200,
    ) -> None:
        self._platform = platform
        self._inference = inference
        self._config = config
        self._resize_fn: ResizeFn = resize_fn or self._default_sandboxed_resize
        self._double_stat_ms = double_stat_ms

    def _default_sandboxed_resize(self, path: Path) -> bytes:
        self._config.ensure_data_dirs()
        req_id = uuid.uuid4().hex[:10]
        with tempfile.TemporaryDirectory(
            dir=self._config.tmp_dir, prefix=f"worker-vlm-{req_id}-"
        ) as tmp_dir:
            out_jpg = Path(tmp_dir) / f"{req_id}.jpg"
            resize_image_1280px_sandboxed(
                path,
                config=self._config,
                output_jpeg_path=out_jpg,
            )
            return out_jpg.read_bytes()

    def _stat_with_tcc_guard(self, path: Path) -> FileAnchorStat:
        try:
            return self._platform.stat_identity(path)
        except MacOSTccDeniedError:
            raise
        except PermissionError as exc:
            raise MacOSTccDeniedError(
                f"macOS TCC permission denied reading {path}",
                param="path",
                details={"path": str(path)},
            ) from exc
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                raise MacOSTccDeniedError(
                    f"macOS TCC permission denied reading {path}",
                    param="path",
                    details={"path": str(path), "errno": exc.errno},
                ) from exc
            raise

    async def wait_for_write_stabilization(
        self,
        path: Path,
        *,
        double_stat_ms: int | None = None,
        max_attempts: int = 5,
    ) -> FileAnchorStat:
        """2-stage write stabilization checking (size_bytes, mtime_ns) across consecutive stats (T29)."""
        delay_ms = self._double_stat_ms if double_stat_ms is None else double_stat_ms
        prev = self._stat_with_tcc_guard(path)
        if delay_ms <= 0:
            return prev

        for _ in range(max_attempts):
            await asyncio.sleep(delay_ms / 1000.0)
            curr = self._stat_with_tcc_guard(path)
            if curr.size_bytes == prev.size_bytes and curr.mtime_ns == prev.mtime_ns:
                return curr
            prev = curr
        return prev

    def _read_text_doc_head(self, path: Path, anchor: FileAnchorStat) -> str:
        """Safely read up to 16 KiB UTF-8 from a non-dataless, non-symlink text document."""
        if anchor.is_dataless or anchor.is_symlink:
            return ""
        if isinstance(self._platform, InMemoryFakePlatformAdapter):
            entry = self._platform._get_entry(path)
            return entry.content[:MAX_TEXT_DOC_BYTES].decode("utf-8", errors="replace")
        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(str(path), open_flags)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return ""
            if exc.errno in (errno.EPERM, errno.EACCES):
                raise MacOSTccDeniedError(
                    f"macOS TCC permission denied reading text document {path}",
                    param="path",
                    details={"path": str(path), "errno": exc.errno},
                ) from exc
            raise
        try:
            raw = os.read(fd, MAX_TEXT_DOC_BYTES)
        finally:
            os.close(fd)
        return raw.decode("utf-8", errors="replace")

    def _run_tier0_and_tier1(
        self,
        path: Path,
        anchor: FileAnchorStat,
        *,
        max_tier: Literal[0, 1, 2],
        force_vlm: bool,
    ) -> _Tier1Result:
        ext = path.suffix.lower()
        uttype = EXT_TO_UTTYPE.get(ext, "public.data")
        is_image = ext in IMAGE_EXTS
        is_pdf = ext in PDF_EXTS
        is_text_doc = ext in TEXT_DOC_EXTS

        # T18: SF_DATALESS -> immediately stop at Tier 0 without touching file content
        if anchor.is_dataless or max_tier == 0:
            return _Tier1Result(
                path=path,
                anchor=anchor,
                ext=ext,
                uttype=uttype,
                tier=0,
                ocr_text="",
                ocr_char_count=0,
                ocr_line_count=0,
                pdf_is_image_only=False,
                is_image=is_image,
                is_pdf=is_pdf,
                pii_scan=PiiTtlScan(),
            )

        ocr_text = ""
        ocr_char_count = 0
        ocr_line_count = 0
        pdf_is_image_only = False
        pdf_jpeg = None
        tier: Literal[0, 1] = 0

        try:
            if is_image:
                ocr = self._platform.run_native_ocr(path)
                ocr_text = ocr.text
                ocr_char_count = ocr.char_count
                ocr_line_count = ocr.line_count
                tier = 1
            elif is_pdf:
                pdf_res = self._platform.extract_pdf_text(path)
                ocr_text = pdf_res.text
                ocr_char_count = len(pdf_res.text.strip())
                ocr_line_count = len([ln for ln in pdf_res.text.splitlines() if ln.strip()])
                pdf_is_image_only = pdf_res.is_image_only
                if _needs_visual_input(
                    ocr_char_count, ocr_line_count, pdf_is_image_only, force_vlm
                ):
                    # Screen the exact first page before any image or text reaches a model.
                    page_text, pdf_jpeg = self._platform.render_pdf_page(path)
                    if not page_text.strip() or not pdf_jpeg:
                        raise ValidationDahriError(
                            "PDF 첫 장에서 글자를 읽지 못했어요.", param="path"
                        )
                    if page_text.strip() != ocr_text.strip():
                        ocr_text = f"{ocr_text}\n{page_text}".strip()
                tier = 1
            elif is_text_doc and not anchor.is_symlink:
                ocr_text = self._read_text_doc_head(path, anchor)
                ocr_char_count = len(ocr_text.strip())
                ocr_line_count = len([ln for ln in ocr_text.splitlines() if ln.strip()])
                tier = 1
        except PermissionError as exc:
            raise MacOSTccDeniedError(
                f"macOS TCC permission denied extracting content from {path}",
                param="path",
                details={"path": str(path)},
            ) from exc

        pii_scan = scan_pii_and_ttl(ocr_text, filename=anchor.basename_nfc)
        return _Tier1Result(
            path=path,
            anchor=anchor,
            ext=ext,
            uttype=uttype,
            tier=tier,
            ocr_text=ocr_text,
            ocr_char_count=ocr_char_count,
            ocr_line_count=ocr_line_count,
            pdf_is_image_only=pdf_is_image_only,
            is_image=is_image,
            is_pdf=is_pdf,
            pii_scan=pii_scan,
            pdf_jpeg=None if pii_scan.contains_pii else pdf_jpeg,
        )

    async def _image_for_model(self, item: _Tier1Result) -> bytes:
        if item.is_pdf:
            if not item.pdf_jpeg:
                raise ValidationDahriError("PDF 첫 장을 읽을 수 없어요.", param="path")
            return item.pdf_jpeg
        return await asyncio.to_thread(self._resize_fn, item.path)

    def _build_observation(
        self,
        t1: _Tier1Result,
        *,
        tier: Literal[0, 1, 2],
        vlm_summary: str = "",
    ) -> ArtifactObservation:
        return ArtifactObservation(
            anchor=t1.anchor,
            ext=t1.ext,
            uttype=t1.uttype,
            perception_tier=tier,
            ocr_text=t1.ocr_text,
            vlm_summary=vlm_summary,
            contains_pii=t1.pii_scan.contains_pii,
            pii_reasons=list(t1.pii_scan.pii_reasons),
            ttl_hint_hours=t1.pii_scan.ttl_hint_hours,
            existing_tags=list(t1.anchor.finder_tags),
            observed_at=datetime.now(UTC),
        )

    async def perceive(
        self,
        path: Path,
        *,
        max_tier: Literal[0, 1, 2] = 2,
        force_vlm: bool = False,
        double_stat_ms: int | None = None,
    ) -> ArtifactObservation:
        """Perceive a single file through Tier 0 -> Tier 1 -> optional deterministic Tier 2 VLM."""
        anchor = await self.wait_for_write_stabilization(path, double_stat_ms=double_stat_ms)
        t1 = self._run_tier0_and_tier1(path, anchor, max_tier=max_tier, force_vlm=force_vlm)
        if anchor.is_dataless or max_tier < 2:
            return self._build_observation(t1, tier=t1.tier)

        host_state = self._platform.probe_host_governor()
        profile = self._inference.resolve_profile(host_state)
        if not _should_promote_to_tier2(
            is_image=t1.is_image,
            is_pdf=t1.is_pdf,
            ocr_char_count=t1.ocr_char_count,
            ocr_line_count=t1.ocr_line_count,
            pdf_is_image_only=t1.pdf_is_image_only,
            contains_pii=t1.pii_scan.contains_pii,
            host_state=host_state,
            profile=profile,
            max_tier=max_tier,
            force_vlm=force_vlm,
        ):
            return self._build_observation(t1, tier=t1.tier)

        resized_jpeg = await self._image_for_model(t1)
        vlm_summary = await self._inference.describe_image_1280px(
            resized_jpeg,
            keep_alive=profile.keep_alive,
        )
        return self._build_observation(t1, tier=2, vlm_summary=vlm_summary)

    async def perceive_batch(
        self,
        paths: Sequence[Path],
        *,
        max_tier: Literal[0, 1, 2] = 2,
        force_vlm: bool = False,
        double_stat_ms: int | None = None,
        on_vlm_unavailable: Callable[[], None] | None = None,
    ) -> list[ArtifactObservation]:
        """2-phase batch perception: Phase 1 0-VRAM OCR/PDF -> Phase 2 concurrency-capped Qwen VLM (T15)."""
        # Phase 1: Stabilize + run Tier 0 & Tier 1 across all paths (zero GPU VRAM)
        tier1_items: list[_Tier1Result] = []
        for p in paths:
            anchor = await self.wait_for_write_stabilization(p, double_stat_ms=double_stat_ms)
            tier1_items.append(
                self._run_tier0_and_tier1(p, anchor, max_tier=max_tier, force_vlm=force_vlm)
            )

        host_state = self._platform.probe_host_governor()
        profile = self._inference.resolve_profile(host_state)
        sem = asyncio.Semaphore(max(1, profile.concurrency))

        # Phase 2: Run promoted Tier 2 VLM requests under profile.concurrency & profile.keep_alive
        async def _finalize(item: _Tier1Result) -> ArtifactObservation:
            if item.anchor.is_dataless or not _should_promote_to_tier2(
                is_image=item.is_image,
                is_pdf=item.is_pdf,
                ocr_char_count=item.ocr_char_count,
                ocr_line_count=item.ocr_line_count,
                pdf_is_image_only=item.pdf_is_image_only,
                contains_pii=item.pii_scan.contains_pii,
                host_state=host_state,
                profile=profile,
                max_tier=max_tier,
                force_vlm=force_vlm,
            ):
                return self._build_observation(item, tier=item.tier)

            async with sem:
                resized_jpeg = await self._image_for_model(item)
                try:
                    vlm_summary = await self._inference.describe_image_1280px(
                        resized_jpeg,
                        keep_alive=profile.keep_alive,
                    )
                except LocalInferenceUnavailableError:
                    if on_vlm_unavailable is None:
                        raise
                    on_vlm_unavailable()
                    return self._build_observation(item, tier=item.tier)
            return self._build_observation(item, tier=2, vlm_summary=vlm_summary)

        return list(await asyncio.gather(*(_finalize(it) for it in tier1_items)))


__all__ = [
    "EXT_TO_UTTYPE",
    "IMAGE_EXTS",
    "LedgerPostState",
    "PDF_EXTS",
    "PerceptionCascade",
    "ResizeFn",
    "should_ignore_watch_event",
]
