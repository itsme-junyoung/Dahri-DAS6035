"""Integration E2E tests for MacOSPlatformAdapter (Swift 6 DahriHelperCLI 3 modes) & live Mole X-Ray."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
from pathlib import Path

import pytest

from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DahriConfig
from dahri_core.db.connection import Database
from dahri_core.errors import (
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.schemas import QuarantineMoveOp, RenameOp, TagAndMoveRenameOp, WriteTagsOp
from dahri_core.steward.sampler import walk_path_size
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS native Swift helper E2E")


def _generate_korean_png_and_pdf(out_dir: Path) -> tuple[Path, Path]:
    png_path = out_dir / "korean_ocr.png"
    pdf_path = out_dir / "sample_doc.pdf"
    swift_code = f'''
import AppKit
import CoreGraphics
import Foundation
import ImageIO

let size = CGSize(width: 820, height: 240)
let cs = CGColorSpaceCreateDeviceRGB()
let ctx = CGContext(data: nil, width: Int(size.width), height: Int(size.height), bitsPerComponent: 8, bytesPerRow: 0, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
ctx.setFillColor(NSColor.white.cgColor)
ctx.fill(CGRect(origin: .zero, size: size))
NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
let attrs: [NSAttributedString.Key: Any] = [
    .font: NSFont.systemFont(ofSize: 36, weight: .bold),
    .foregroundColor: NSColor.black
]
("DAS6035 PyTorch OOM" as NSString).draw(at: NSPoint(x: 40, y: 150), withAttributes: attrs)
("영수증 강의자료 2026" as NSString).draw(at: NSPoint(x: 40, y: 70), withAttributes: attrs)
let img = ctx.makeImage()!
let dest = CGImageDestinationCreateWithURL(URL(fileURLWithPath: "{png_path}") as CFURL, "public.png" as CFString, 1, nil)!
CGImageDestinationAddImage(dest, img, nil)
CGImageDestinationFinalize(dest)

var mediaBox = CGRect(x: 0, y: 0, width: 612, height: 792)
let pdfCtx = CGContext(URL(fileURLWithPath: "{pdf_path}") as CFURL, mediaBox: &mediaBox, nil)!
pdfCtx.beginPDFPage(nil)
NSGraphicsContext.current = NSGraphicsContext(cgContext: pdfCtx, flipped: false)
("Dahri E2E PDFKit Text" as NSString).draw(at: NSPoint(x: 50, y: 700), withAttributes: attrs)
pdfCtx.endPDFPage()
pdfCtx.closePDF()
'''
    subprocess.run(["swift", "-e", swift_code], check=True)
    return png_path, pdf_path


def test_macos_helper_mutator_ops_and_crash_respawn(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "dahri_data")
    cfg.ensure_data_dirs()

    sample = tmp_path / "note.txt"
    sample.write_text("dahri e2e content\n", encoding="utf-8")

    with MacOSPlatformAdapter(config=cfg) as adapter:
        # 1. stat_identity
        anchor = adapter.stat_identity(sample)
        assert anchor.inode > 0
        assert anchor.sha256_head64k is not None and len(anchor.sha256_head64k) == 64
        assert anchor.is_dataless is False and anchor.is_symlink is False

        first_pid = adapter.mutator_pid
        assert first_pid is not None

        # 2. Simulate mutator crash (SIGKILL) and verify automatic clean respawn
        os.kill(first_pid, signal.SIGKILL)
        anchor_after = adapter.stat_identity(sample)
        assert anchor_after.inode == anchor.inode
        assert adapter.mutator_pid is not None and adapter.mutator_pid != first_pid
        assert adapter.respawn_count >= 1

        # 3. write_tags + tag_and_move_rename + Undo
        tag_res = adapter.apply_file_op(
            WriteTagsOp(path=str(sample), tags=["DAS6035"]),
            expected_anchor=anchor_after,
        )
        assert tag_res.ok is True
        assert "DAS6035" in tag_res.post_tags

        st2 = adapter.stat_identity(sample)
        dst = tmp_path / "sorted" / "note_moved.txt"
        move_res = adapter.apply_file_op(
            TagAndMoveRenameOp(
                src=str(sample),
                dst=str(dst),
                tags=["DAS6035", "Done"],
                dahri_id_xattr="0194f000-0000-7000-8000-000000000099",
            ),
            expected_anchor=st2,
        )
        assert move_res.ok is True and dst.is_file() and not sample.exists()
        st_moved = adapter.stat_identity(dst)
        assert st_moved.dahri_id_xattr == "0194f000-0000-7000-8000-000000000099"

        # 4. Same-parent collision refusal (-32002 -> PolicyDeniedError) & cross-parent rename refusal
        occupier = tmp_path / "sorted" / "occupier.txt"
        occupier.write_text("occupied", encoding="utf-8")
        with pytest.raises(PolicyDeniedError):
            adapter.apply_file_op(
                RenameOp(src=str(dst), dst=str(occupier)),
                expected_anchor=st_moved,
            )

        cross_parent_dst = tmp_path / "cross_parent.txt"
        with pytest.raises(ValidationDahriError):
            adapter.apply_file_op(
                RenameOp(src=str(dst), dst=str(cross_parent_dst)),
                expected_anchor=st_moved,
            )

        # 4b. Tag-aware RenameOp (sets tags) + tagless RenameOp (preserves tags) + Undo tags restore
        renamed_tagged = tmp_path / "sorted" / "note_semantic.txt"
        ren_res = adapter.apply_file_op(
            RenameOp(src=str(dst), dst=str(renamed_tagged), tags=["오류캡처", "Tagged"]),
            expected_anchor=st_moved,
        )
        assert ren_res.ok is True and renamed_tagged.is_file() and not dst.exists()
        assert set(ren_res.post_tags) == {"오류캡처", "Tagged"}

        st_tagged = adapter.stat_identity(renamed_tagged)
        renamed_preserved = tmp_path / "sorted" / "note_preserved.txt"
        ren_pres_res = adapter.apply_file_op(
            RenameOp(src=str(renamed_tagged), dst=str(renamed_preserved), tags=None),
            expected_anchor=st_tagged,
        )
        assert ren_pres_res.ok is True and renamed_preserved.is_file()
        assert set(ren_pres_res.post_tags) == {"오류캡처", "Tagged"}

        # Restore back to dst with original tags for subsequent checks
        st_pres = adapter.stat_identity(renamed_preserved)
        restore_res = adapter.apply_file_op(
            RenameOp(src=str(renamed_preserved), dst=str(dst), tags=["DAS6035", "Done"]),
            expected_anchor=st_pres,
        )
        assert restore_res.ok is True and dst.is_file()
        st_moved = adapter.stat_identity(dst)

        # 4c. Defense-in-depth opaque-package denial (.app denied always; .pkg allowed ONLY for quarantine_move)
        app_bundle = tmp_path / "FakeTool.app"
        (app_bundle / "Contents").mkdir(parents=True)
        a_app = adapter.stat_identity(app_bundle)
        with pytest.raises(PolicyDeniedError):
            adapter.apply_file_op(
                QuarantineMoveOp(
                    src=str(app_bundle),
                    quarantine_dst=str(cfg.quarantine_dir / "q1" / "FakeTool.app"),
                    entry_kind="directory",
                ),
                expected_anchor=a_app,
            )

        pkg_file = tmp_path / "Installer.pkg"
        pkg_file.write_bytes(b"fake-pkg-bytes")
        a_pkg = adapter.stat_identity(pkg_file)
        with pytest.raises(PolicyDeniedError):
            adapter.apply_file_op(
                WriteTagsOp(path=str(pkg_file), tags=["Nope"]),
                expected_anchor=a_pkg,
            )
        pkg_q_dst = cfg.quarantine_dir / "q2" / "Installer.pkg"
        pkg_q_res = adapter.apply_file_op(
            QuarantineMoveOp(
                src=str(pkg_file),
                quarantine_dst=str(pkg_q_dst),
                entry_kind="file",
            ),
            expected_anchor=a_pkg,
        )
        assert pkg_q_res.ok is True and pkg_q_dst.is_file() and not pkg_file.exists()

        # 5. TOCTOU refusal (-32004 -> ToctouAnchorDriftError)
        stale = st_moved.model_copy(update={"size_bytes": 123456})
        with pytest.raises(ToctouAnchorDriftError):
            adapter.apply_file_op(
                WriteTagsOp(path=str(dst), tags=["Stale"]),
                expected_anchor=stale,
            )

        # 6. APFS metrics & Host Governor
        apfs = adapter.probe_storage_metrics(Path("/"), [dst])
        assert apfs.literal_free_bytes is not None and apfs.literal_free_bytes > 0
        assert apfs.important_usage_available_bytes is not None
        assert str(dst) in apfs.private_sizes_by_path
        assert str(dst) in apfs.allocated_sizes_by_path
        assert apfs.scan_statuses_by_path.get(str(dst)) == "complete"

        gov = adapter.probe_host_governor()
        assert gov.ram_total_bytes > 0 and gov.ram_used_bytes > 0


def test_macos_helper_scan_path_tree_and_walk_path_size(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "dahri_data")
    cfg.ensure_data_dirs()

    scan_dir = tmp_path / "scan_tree"
    (scan_dir / "alpha").mkdir(parents=True)
    (scan_dir / "beta").mkdir(parents=True)
    (scan_dir / "excluded").mkdir(parents=True)
    (scan_dir / "alpha" / "big.bin").write_bytes(b"a" * (128 * 1024))
    (scan_dir / "beta" / "small.bin").write_bytes(b"b" * (16 * 1024))
    (scan_dir / "excluded" / "ignored.bin").write_bytes(b"c" * (256 * 1024))
    os.link(scan_dir / "alpha" / "big.bin", scan_dir / "alpha" / "hardlink.bin")

    excluded_real = os.path.realpath(str(scan_dir / "excluded"))
    with MacOSPlatformAdapter(config=cfg) as adapter:
        native = adapter.scan_path_tree(scan_dir, exclusions=[excluded_real])
        assert native.status == "complete"
        assert native.allocated_bytes is not None and native.allocated_bytes >= 128 * 1024
        assert native.private_footprint_bytes is not None
        assert [c.name for c in native.top_children][:2] == ["alpha", "beta"]

        delegated = walk_path_size(scan_dir, exclusions=[excluded_real], platform=adapter)
        python_walk = walk_path_size(scan_dir, exclusions=[excluded_real])
        assert delegated.status == python_walk.status == "complete"
        assert delegated.bytes == python_walk.bytes
        assert [c.name for c in delegated.top_children] == [
            c.name for c in python_walk.top_children
        ]

        metrics = adapter.probe_storage_metrics(Path("/"), [scan_dir / "alpha", scan_dir / "beta"])
        assert metrics.scan_statuses_by_path[str(scan_dir / "alpha")] == "complete"
        assert metrics.allocated_sizes_by_path[str(scan_dir / "alpha")] > 0


@pytest.mark.skip(reason="Document content classification tests are paused")
def test_macos_helper_sandboxed_extract_ocr_and_pdf(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "dahri_data")
    cfg.ensure_data_dirs()
    png_path, pdf_path = _generate_korean_png_and_pdf(tmp_path)

    with MacOSPlatformAdapter(config=cfg, sandbox_extract=True) as adapter:
        ocr = adapter.run_native_ocr(png_path, languages=("ko-KR", "en-US"))
        assert "DAS6035" in ocr.text
        assert "영수증" in ocr.text
        assert ocr.line_count >= 2

        pdf = adapter.extract_pdf_text(pdf_path, max_pages=5)
        assert "Dahri E2E PDFKit Text" in pdf.text
        assert pdf.page_count == 1
        assert pdf.is_image_only is False


@pytest.mark.asyncio
async def test_macos_helper_watch_mode_streams_fsevents(tmp_path: Path) -> None:
    cfg = DahriConfig(data_dir=tmp_path / "dahri_data")
    cfg.ensure_data_dirs()
    watch_dir = Path(os.path.realpath(str(tmp_path / "watched")))
    watch_dir.mkdir(parents=True, exist_ok=True)

    adapter = MacOSPlatformAdapter(config=cfg)
    stream = adapter.watch_roots([watch_dir])

    async def _trigger_file() -> None:
        await asyncio.sleep(0.4)
        (watch_dir / "fsevents_probe.txt").write_text("hello watch", encoding="utf-8")

    trigger_task = asyncio.create_task(_trigger_file())
    matched_path: str | None = None
    try:
        async def _consume() -> str:
            async for ev in stream:
                if "fsevents_probe.txt" in ev.path:
                    return ev.path
            raise AssertionError("watch stream ended before event")

        matched_path = await asyncio.wait_for(_consume(), timeout=5.0)
    finally:
        await trigger_task
        await stream.aclose()
        adapter.close()

    assert matched_path is not None and "fsevents_probe.txt" in matched_path


def test_live_mole_xray_in_isolated_temp_home(tmp_path: Path) -> None:
    scan_root = tmp_path / "scan_target"
    scan_root.mkdir()
    (scan_root / "old_archive.dmg").write_bytes(b"0" * 8192)

    cfg = DahriConfig(
        data_dir=tmp_path / "dahri_data",
        w3_diagnostic_roots=[scan_root],
    )
    cfg.ensure_data_dirs()
    db = Database(cfg.db_path)
    db.apply_migrations()

    host_wl = Path.home() / ".config" / "mole" / "whitelist"
    host_existed = host_wl.exists()
    host_before = host_wl.read_text(encoding="utf-8") if host_existed else None

    with MacOSPlatformAdapter(config=cfg) as platform:
        adapter = MoleDiagnosticAdapter(platform=platform, db=db, config=cfg)
        report, _ = adapter.run_storage_xray([scan_root], include_dry_run=False)

    assert report.mole_version is None
    assert report.scan_status == "complete"
    assert report.isolated_temp_home_used is True
    assert report.trash_whitelist_enforced is True
    assert report.important_usage_available_bytes is not None and report.important_usage_available_bytes > 0
    assert report.literal_free_bytes is not None and report.literal_free_bytes > 0
    assert host_wl.exists() == host_existed
    if host_existed:
        assert host_wl.read_text(encoding="utf-8") == host_before
