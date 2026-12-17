"""Port P1: PlatformAdapter Protocol and InMemoryFakePlatformAdapter."""

from __future__ import annotations

import fnmatch
import hashlib
import os
import time
import unicodedata
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from dahri_core.errors import (
    SUBCODE_NOT_FOUND,
    SUBCODE_PATH_COLLISION,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.schemas import (
    ApfsStorageMetrics,
    ChildSizeEntry,
    FileAnchorStat,
    FileOp,
    FsWatchEvent,
    HostThermalMemoryState,
    MoveRenameOp,
    OcrExtraction,
    OpResult,
    PathTreeScanResult,
    PdfTextResult,
    QuarantineMoveOp,
    RenameOp,
    TagAndMoveRenameOp,
    WriteTagsOp,
)

if TYPE_CHECKING:
    from dahri_core.maintenance.schemas import StatIdentity

SF_DATALESS = 0x40000000


@runtime_checkable
class PlatformAdapter(Protocol):
    """OS seam implemented by MacOSPlatformAdapter and InMemoryFakePlatformAdapter."""

    def watch_roots(
        self,
        roots: list[Path],
        *,
        apps_roots: Sequence[Path] = (),
        trash_roots: Sequence[Path] = (),
    ) -> AsyncIterator[FsWatchEvent]: ...

    def stat_identity(self, path: Path) -> FileAnchorStat: ...

    def apply_file_op(
        self, op: FileOp, *, expected_anchor: FileAnchorStat
    ) -> OpResult: ...

    def trash_installer(self, path: Path, *, expected: os.stat_result) -> Path: ...

    def trash_path(
        self,
        path: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
        allow_directories: bool = False,
        allow_bundles: bool = False,
    ) -> Path: ...

    def swap_app_bundle(
        self,
        staged_app: Path,
        target_app: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
    ) -> dict[str, Any]: ...

    def clone_file_cow_to_trash(
        self,
        source_path: Path,
        target_path: Path,
        *,
        expected_source: StatIdentity,
        expected_target: StatIdentity,
    ) -> dict[str, Any]: ...

    def probe_system_status(self) -> dict[str, Any]: ...

    def run_native_ocr(
        self, image_path: Path, *, languages: tuple[str, ...] = ("ko-KR", "en-US")
    ) -> OcrExtraction: ...

    def extract_pdf_text(
        self, pdf_path: Path, *, max_pages: int = 10
    ) -> PdfTextResult: ...

    def render_pdf_page(self, pdf_path: Path) -> tuple[str, bytes]:
        """First page OCR and its JPEG thumbnail, produced inside the extract worker."""
        ...

    def probe_storage_metrics(
        self, volume_path: Path = Path("/"), candidate_paths: Sequence[Path] = ()
    ) -> ApfsStorageMetrics: ...

    def scan_path_tree(
        self,
        root: Path | str,
        *,
        timeout_s: float = 8.0,
        max_entries: int = 300_000,
        exclusions: Sequence[str] = (),
        blocked_suffixes: Sequence[str] = (),
        secret_globs: Sequence[str] = (),
        aggregate_only: bool = False,
        require_canonical_root: bool = False,
        max_workers: int | None = None,
    ) -> PathTreeScanResult: ...

    def probe_host_governor(self) -> HostThermalMemoryState: ...

    def reveal_in_finder(self, path: Path) -> bool: ...


@dataclass
class _VirtualEntry:
    path: Path
    volume_uuid: str
    inode: int
    content: bytes
    mtime_ns: int
    hard_link_count: int = 1
    dahri_id_xattr: str | None = None
    finder_tags: list[str] = field(default_factory=list)
    is_dataless: bool = False
    is_symlink: bool = False
    is_package_or_bundle: bool = False
    is_directory: bool = False
    ocr_text: str = ""
    pdf_text: str = ""
    pdf_pages: int = 0
    pdf_is_image_only: bool = False


class InMemoryFakePlatformAdapter:
    """Deterministic in-memory implementation of PlatformAdapter for pytest."""

    def __init__(
        self,
        *,
        volume_uuid: str = "FAKE-APFS-VOL-0001",
        host_state: HostThermalMemoryState | None = None,
    ) -> None:
        self.volume_uuid = volume_uuid
        self._entries: dict[str, _VirtualEntry] = {}
        self._next_inode = 10_000
        self._next_event_id = 1
        self._watch_queue: list[FsWatchEvent] = []
        self._host_state = host_state or HostThermalMemoryState(
            ram_total_bytes=64 * 1024**3,
            ram_used_bytes=20 * 1024**3,
            memory_pressure="normal",
            thermal_state="nominal",
        )
        self.literal_free_bytes: int | None = 500 * 1024**3
        self.important_usage_available_bytes: int | None = 540 * 1024**3
        self.local_snapshot_names: list[str] | None = ["com.apple.TimeMachine.2026-12-07-090000.local"]
        self.revealed_paths: list[str] = []
        self.trashed_paths: list[tuple[str, str]] = []
        self._cow_shared_paths: set[str] = set()
        self._system_status_override: dict[str, Any] | None = None
        self._dev_id: int = (abs(hash(volume_uuid)) % 900_000) + 100

    def set_system_status(self, snapshot: dict[str, Any]) -> None:
        self._system_status_override = dict(snapshot)

    def seed_file(
        self,
        path: Path | str,
        *,
        content: bytes = b"sample-bytes",
        finder_tags: list[str] | None = None,
        dahri_id_xattr: str | None = None,
        is_dataless: bool = False,
        is_symlink: bool = False,
        is_package_or_bundle: bool = False,
        is_directory: bool = False,
        hard_link_count: int = 1,
        mtime_ns: int | None = None,
        ocr_text: str = "",
        pdf_text: str = "",
        pdf_pages: int = 0,
        pdf_is_image_only: bool = False,
    ) -> FileAnchorStat:
        p = Path(path)
        key = str(p)
        inode = self._next_inode
        self._next_inode += 1
        entry = _VirtualEntry(
            path=p,
            volume_uuid=self.volume_uuid,
            inode=inode,
            content=content,
            mtime_ns=mtime_ns if mtime_ns is not None else time.time_ns(),
            hard_link_count=hard_link_count,
            dahri_id_xattr=dahri_id_xattr,
            finder_tags=list(finder_tags) if finder_tags else [],
            is_dataless=is_dataless,
            is_symlink=is_symlink,
            is_package_or_bundle=is_package_or_bundle,
            is_directory=is_directory,
            ocr_text=ocr_text,
            pdf_text=pdf_text,
            pdf_pages=pdf_pages,
            pdf_is_image_only=pdf_is_image_only,
        )
        self._entries[key] = entry
        return self._to_anchor(entry)

    def set_host_governor(self, state: HostThermalMemoryState) -> None:
        self._host_state = state

    def push_watch_event(
        self,
        path: Path | str,
        *,
        kind: Literal["created", "modified", "renamed", "removed", "rescan_required"] = "modified",
        stream_tag: Literal["w1", "apps", "trash"] = "w1",
    ) -> FsWatchEvent:
        ev = FsWatchEvent(
            path=str(Path(path)),
            kind=kind,
            event_id=self._next_event_id,
            timestamp_ns=time.time_ns(),
            stream_tag=stream_tag,
        )
        self._next_event_id += 1
        self._watch_queue.append(ev)
        return ev

    def _to_anchor(self, entry: _VirtualEntry) -> FileAnchorStat:
        head_hash: str | None = None
        full_hash: str | None = None
        if not entry.is_dataless and not entry.is_directory:
            head_hash = hashlib.sha256(entry.content[:65536]).hexdigest()
            full_hash = hashlib.sha256(entry.content).hexdigest()
        return FileAnchorStat(
            file_id=None,
            volume_uuid=entry.volume_uuid,
            inode=entry.inode,
            sha256_head64k=head_hash,
            sha256_full=full_hash,
            hard_link_count=entry.hard_link_count,
            dahri_id_xattr=entry.dahri_id_xattr,
            finder_tags=list(entry.finder_tags),
            path=str(entry.path),
            basename_nfc=unicodedata.normalize("NFC", entry.path.name),
            size_bytes=len(entry.content),
            mtime_ns=entry.mtime_ns,
            is_dataless=entry.is_dataless,
            is_symlink=entry.is_symlink,
            is_package_or_bundle=entry.is_package_or_bundle,
        )

    def _get_entry(self, path: Path | str) -> _VirtualEntry:
        key = str(Path(path))
        if key not in self._entries:
            raise ValidationDahriError(
                f"Virtual path does not exist: {key}",
                param="path",
                details={"subcode": SUBCODE_NOT_FOUND},
            )
        return self._entries[key]

    def _verify_anchor(self, entry: _VirtualEntry, expected: FileAnchorStat) -> None:
        current = self._to_anchor(entry)
        if (
            current.volume_uuid != expected.volume_uuid
            or current.inode != expected.inode
            or current.size_bytes != expected.size_bytes
            or current.mtime_ns != expected.mtime_ns
            or current.sha256_head64k != expected.sha256_head64k
        ):
            raise ToctouAnchorDriftError(
                f"File anchor drifted before executing op on {entry.path}"
            )

    def _check_no_collision(
        self,
        dst_path: Path,
        *,
        allow_inode: tuple[str, int] | None = None,
    ) -> None:
        dst_norm = unicodedata.normalize("NFC", str(dst_path)).lower()
        for existing_key, existing_entry in self._entries.items():
            if unicodedata.normalize("NFC", existing_key).lower() == dst_norm:
                if (
                    allow_inode is not None
                    and existing_entry.volume_uuid == allow_inode[0]
                    and existing_entry.inode == allow_inode[1]
                    and existing_key != str(dst_path)
                ):
                    continue
                raise PolicyDeniedError(
                    f"Destination path already exists (APFS case/NFC collision): {dst_path}",
                    details={"subcode": SUBCODE_PATH_COLLISION},
                )

    async def watch_roots(
        self,
        roots: list[Path],
        *,
        apps_roots: Sequence[Path] = (),
        trash_roots: Sequence[Path] = (),
    ) -> AsyncIterator[FsWatchEvent]:
        root_strs = [str(r) for r in (*roots, *apps_roots, *trash_roots)]
        remaining: list[FsWatchEvent] = []
        to_yield: list[FsWatchEvent] = []
        for ev in self._watch_queue:
            if not root_strs or any(ev.path.startswith(r) for r in root_strs):
                to_yield.append(ev)
            else:
                remaining.append(ev)
        self._watch_queue = remaining
        for ev in to_yield:
            yield ev

    def stat_identity(self, path: Path) -> FileAnchorStat:
        return self._to_anchor(self._get_entry(path))

    def apply_file_op(self, op: FileOp, *, expected_anchor: FileAnchorStat) -> OpResult:
        if isinstance(op, WriteTagsOp):
            entry = self._get_entry(op.path)
            self._verify_anchor(entry, expected_anchor)
            entry.finder_tags = list(op.tags)
            entry.mtime_ns += 1
            post = self._to_anchor(entry)
            return OpResult(
                ok=True,
                post_path=post.path,
                post_volume_uuid=post.volume_uuid,
                post_inode=post.inode,
                post_size_bytes=post.size_bytes,
                post_mtime_ns=post.mtime_ns,
                post_sha256_head64k=post.sha256_head64k,
                post_tags=post.finder_tags,
            )

        if isinstance(op, (RenameOp, MoveRenameOp, TagAndMoveRenameOp, QuarantineMoveOp)):
            src_key = str(Path(op.src))
            entry = self._get_entry(src_key)
            self._verify_anchor(entry, expected_anchor)
            dst_str = op.quarantine_dst if isinstance(op, QuarantineMoveOp) else op.dst
            dst_path = Path(dst_str)
            if str(dst_path) != src_key:
                self._check_no_collision(
                    dst_path,
                    allow_inode=(entry.volume_uuid, entry.inode),
                )
            del self._entries[src_key]
            entry.path = dst_path
            if isinstance(op, (MoveRenameOp, TagAndMoveRenameOp)):
                entry.dahri_id_xattr = op.dahri_id_xattr
            if isinstance(op, (TagAndMoveRenameOp, RenameOp)) and op.tags is not None:
                entry.finder_tags = list(op.tags)
            entry.mtime_ns += 1
            self._entries[str(dst_path)] = entry
            post = self._to_anchor(entry)
            return OpResult(
                ok=True,
                post_path=post.path,
                post_volume_uuid=post.volume_uuid,
                post_inode=post.inode,
                post_size_bytes=post.size_bytes,
                post_mtime_ns=post.mtime_ns,
                post_sha256_head64k=post.sha256_head64k,
                post_tags=post.finder_tags,
            )

        raise ValidationDahriError(f"Unsupported FileOp: {op!r}", param="op")

    def trash_installer(self, path: Path, *, expected: os.stat_result) -> Path:
        raise PolicyDeniedError("The in-memory platform cannot move files to the macOS Trash.")

    def trash_path(
        self,
        path: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
        allow_directories: bool = False,
        allow_bundles: bool = False,
    ) -> Path:
        target = Path(path)
        key = str(target)
        entry = self._entries.get(key)
        if entry is None:
            # Allow trashing a virtual directory subtree even if only descendants are seeded
            prefix = key.rstrip("/") + "/"
            descendants = [k for k in self._entries if k.startswith(prefix)]
            if not descendants:
                raise ValidationDahriError(
                    f"Virtual path does not exist: {key}",
                    param="path",
                    details={"subcode": SUBCODE_NOT_FOUND},
                )
            if not allow_directories:
                raise PolicyDeniedError("Directory trash disabled in fake adapter")
            if target.suffix.lower() == ".app" and not allow_bundles:
                raise PolicyDeniedError("Bundle trash disabled in fake adapter")
            for k in descendants:
                del self._entries[k]
            trash_dst = Path("/Users/fake/.Trash") / target.name
            self.trashed_paths.append((key, str(trash_dst)))
            return trash_dst

        if entry.is_symlink:
            raise PolicyDeniedError("Symlinks cannot be trashed directly")
        if entry.is_directory and not allow_directories:
            raise PolicyDeniedError("Directory trash disabled")
        if (entry.is_package_or_bundle or target.suffix.lower() == ".app") and not allow_bundles:
            raise PolicyDeniedError("Bundle trash disabled")
        if (
            self._dev_id != expected_dev
            or entry.inode != expected_ino
            or entry.mtime_ns != expected_mtime_ns
        ):
            raise ToctouAnchorDriftError(f"TOCTOU drift before fake trash on {target.name}")

        del self._entries[key]
        prefix = key.rstrip("/") + "/"
        for child_key in [k for k in self._entries if k.startswith(prefix)]:
            del self._entries[child_key]
        trash_dst = Path("/Users/fake/.Trash") / target.name
        self.trashed_paths.append((key, str(trash_dst)))
        return trash_dst

    def swap_app_bundle(
        self,
        staged_app: Path,
        target_app: Path,
        *,
        expected_dev: int,
        expected_ino: int,
        expected_mtime_ns: int,
    ) -> dict[str, Any]:
        target_key = str(Path(target_app))
        staged_key = str(Path(staged_app))
        target_entry = self._get_entry(target_key)
        staged_entry = self._get_entry(staged_key)
        if (
            self._dev_id != expected_dev
            or target_entry.inode != expected_ino
            or target_entry.mtime_ns != expected_mtime_ns
        ):
            raise ToctouAnchorDriftError(f"TOCTOU drift before bundle swap on {target_app}")
        del self._entries[target_key]
        del self._entries[staged_key]
        staged_entry.path = Path(target_key)
        staged_entry.mtime_ns += 1
        self._entries[target_key] = staged_entry
        trash_dst = f"/Users/fake/.Trash/{Path(target_key).name}"
        self.trashed_paths.append((target_key, trash_dst))
        return {
            "swapped": True,
            "trash_path": trash_dst,
            "target_stat": {
                "dev": self._dev_id,
                "ino": staged_entry.inode,
                "mtime_ns": staged_entry.mtime_ns,
                "size_bytes": len(staged_entry.content),
                "link_count": 1,
            },
        }

    def clone_file_cow_to_trash(
        self,
        source_path: Path,
        target_path: Path,
        *,
        expected_source: StatIdentity,
        expected_target: StatIdentity,
    ) -> dict[str, Any]:
        src_key = str(Path(source_path))
        dst_key = str(Path(target_path))
        if src_key == dst_key:
            raise ValidationDahriError("source_path and target_path must differ", param="target_path")
        src_entry = self._get_entry(src_key)
        dst_entry = self._get_entry(dst_key)
        for role, entry in (("source", src_entry), ("target", dst_entry)):
            if entry.is_symlink or entry.is_directory:
                raise PolicyDeniedError(f"APFS CoW requires regular file ({role}): {entry.path}")
            if entry.is_dataless:
                raise PolicyDeniedError(
                    f"Refusing APFS CoW on SF_DATALESS placeholder ({role}): {entry.path}",
                    details={"subcode": "E_DATALESS"},
                )
        if (
            self._dev_id != expected_source.dev
            or src_entry.inode != expected_source.ino
            or src_entry.mtime_ns != expected_source.mtime_ns
            or len(src_entry.content) != expected_source.size_bytes
        ):
            raise ToctouAnchorDriftError(f"TOCTOU drift on source before fake CoW: {source_path}")
        if (
            self._dev_id != expected_target.dev
            or dst_entry.inode != expected_target.ino
            or dst_entry.mtime_ns != expected_target.mtime_ns
            or len(dst_entry.content) != expected_target.size_bytes
        ):
            raise ToctouAnchorDriftError(f"TOCTOU drift on target before fake CoW: {target_path}")
        if src_entry.volume_uuid != dst_entry.volume_uuid:
            raise PolicyDeniedError("Cross-volume APFS CoW refused")
        if src_entry.inode == dst_entry.inode:
            raise PolicyDeniedError("Source and target already share the same inode")

        new_inode = self._next_inode
        self._next_inode += 1
        cloned_entry = _VirtualEntry(
            path=Path(dst_key),
            volume_uuid=dst_entry.volume_uuid,
            inode=new_inode,
            content=src_entry.content,
            mtime_ns=dst_entry.mtime_ns,
            hard_link_count=1,
            finder_tags=list(dst_entry.finder_tags),
        )
        del self._entries[dst_key]
        self._entries[dst_key] = cloned_entry
        self._cow_shared_paths.add(dst_key)
        trash_dst = f"/Users/fake/.Trash/{Path(dst_key).name}"
        self.trashed_paths.append((dst_key, trash_dst))
        return {
            "cloned": True,
            "source_path": src_key,
            "target_path": dst_key,
            "trash_path": trash_dst,
            "source_inode": src_entry.inode,
            "target_inode": new_inode,
            "target_stat": {
                "dev": self._dev_id,
                "ino": new_inode,
                "mtime_ns": cloned_entry.mtime_ns,
                "size_bytes": len(cloned_entry.content),
                "link_count": 1,
            },
        }

    def probe_system_status(self) -> dict[str, Any]:
        if self._system_status_override is not None:
            return dict(self._system_status_override)
        from datetime import UTC, datetime

        from dahri_core.maintenance.status_service import compute_oldest_snapshot_age_hours

        snap_count = len(self.local_snapshot_names) if self.local_snapshot_names is not None else 0
        free_b = self.literal_free_bytes or 0
        imp_b = self.important_usage_available_bytes or free_b
        return {
            "cpu_percent": 14.5,
            "cpu_per_core": [18.0, 12.0, 14.0, 14.0],
            "p_core_count": 6,
            "e_core_count": 12,
            "memory_total_bytes": self._host_state.ram_total_bytes,
            "memory_used_bytes": self._host_state.ram_used_bytes,
            "memory_wired_bytes": 4 * 1024**3,
            "memory_compressed_bytes": 2 * 1024**3,
            "swap_used_bytes": 0,
            "memory_pressure": self._host_state.memory_pressure,
            "thermal_state": self._host_state.thermal_state,
            "disk_total_bytes": 1000 * 1024**3,
            "disk_free_bytes": free_b,
            "disk_purgeable_bytes": max(0, imp_b - free_b),
            "local_snapshot_count": snap_count,
            "oldest_snapshot_age_hours": compute_oldest_snapshot_age_hours(self.local_snapshot_names),
            "battery_percent": 88.0,
            "battery_charging": False,
            "power_source": "ac",
            "trash_approx_bytes": 0,
            "trash_approx_complete": True,
            "zombie_count": 0,
            "zombie_parents": [],
            "zombie_parents_complete": True,
            "top_cpu_processes": [],
            "top_memory_processes": [],
            "top_memory_groups": [],
            "os_daemon_flags": [],
            "dangling_launch_agents": [],
            "launch_agents_complete": True,
            "captured_at": datetime.now(UTC).isoformat(),
        }

    def run_native_ocr(
        self, image_path: Path, *, languages: tuple[str, ...] = ("ko-KR", "en-US")
    ) -> OcrExtraction:
        del languages
        entry = self._get_entry(image_path)
        lines = [ln for ln in entry.ocr_text.splitlines() if ln.strip()]
        return OcrExtraction(
            text=entry.ocr_text,
            line_count=len(lines),
            char_count=len(entry.ocr_text),
            latency_ms=12,
        )

    def extract_pdf_text(
        self, pdf_path: Path, *, max_pages: int = 10
    ) -> PdfTextResult:
        del max_pages
        entry = self._get_entry(pdf_path)
        return PdfTextResult(
            text=entry.pdf_text,
            page_count=entry.pdf_pages,
            is_image_only=entry.pdf_is_image_only,
        )

    def render_pdf_page(self, pdf_path: Path) -> tuple[str, bytes]:
        entry = self._get_entry(pdf_path)
        return entry.ocr_text, entry.content

    def probe_storage_metrics(
        self, volume_path: Path = Path("/"), candidate_paths: Sequence[Path] = ()
    ) -> ApfsStorageMetrics:
        del volume_path
        private_sizes: dict[str, int] = {}
        allocated_sizes: dict[str, int] = {}
        scan_statuses: dict[str, Literal["complete", "partial", "unavailable"]] = {}
        for p in candidate_paths:
            key = str(p)
            if key in self._entries:
                entry = self._entries[key]
                key_prefix = "/" if key == "/" else key.rstrip("/") + "/"
                has_seeded_children = any(k.startswith(key_prefix) for k in self._entries)
                if entry.is_directory and len(entry.content) == 0 and has_seeded_children:
                    res = self.scan_path_tree(key, aggregate_only=True)
                    if res.allocated_bytes is not None:
                        allocated_sizes[key] = res.allocated_bytes
                    if res.private_footprint_bytes is not None:
                        private_sizes[key] = res.private_footprint_bytes
                    scan_statuses[key] = res.status
                else:
                    size = len(entry.content)
                    private_sizes[key] = 0 if key in self._cow_shared_paths else size
                    allocated_sizes[key] = size
                    scan_statuses[key] = "complete"
        from dahri_core.maintenance.status_service import compute_oldest_snapshot_age_hours

        return ApfsStorageMetrics(
            literal_free_bytes=self.literal_free_bytes,
            important_usage_available_bytes=self.important_usage_available_bytes,
            local_snapshot_names=list(self.local_snapshot_names)
            if self.local_snapshot_names is not None
            else None,
            oldest_snapshot_age_hours=compute_oldest_snapshot_age_hours(self.local_snapshot_names),
            private_sizes_by_path=private_sizes,
            allocated_sizes_by_path=allocated_sizes,
            scan_statuses_by_path=scan_statuses,
        )

    def scan_path_tree(
        self,
        root: Path | str,
        *,
        timeout_s: float = 8.0,
        max_entries: int = 300_000,
        exclusions: Sequence[str] = (),
        blocked_suffixes: Sequence[str] = (),
        secret_globs: Sequence[str] = (),
        aggregate_only: bool = False,
        require_canonical_root: bool = False,
        max_workers: int | None = None,
    ) -> PathTreeScanResult:
        del timeout_s, max_workers
        expanded = os.path.expanduser(str(root))
        root_str = str(Path(expanded))
        if root_str != "/" and root_str.endswith("/"):
            root_str = root_str.rstrip("/")
        if require_canonical_root and os.path.realpath(expanded) != expanded:
            return PathTreeScanResult(allocated_bytes=None, status="unavailable")

        root_entry = self._entries.get(root_str)
        root_prefix = "/" if root_str == "/" else root_str + "/"
        has_children = any(k.startswith(root_prefix) for k in self._entries)
        if root_entry is not None:
            if root_entry.is_symlink or root_entry.is_dataless or not root_entry.is_directory:
                return PathTreeScanResult(allocated_bytes=None, status="unavailable")
        elif not has_children:
            return PathTreeScanResult(allocated_bytes=None, status="unavailable")

        excluded = {
            str(Path(os.path.expanduser(p))).rstrip("/") or "/"
            for p in exclusions
            if p
        }
        if any(root_str == ex or ex == "/" or root_str.startswith(ex + "/") for ex in excluded):
            return PathTreeScanResult(allocated_bytes=None, status="unavailable")

        norm_suffixes = tuple(
            "/" + s.strip("/") for s in blocked_suffixes if s and s.strip("/")
        )
        globs_lower = tuple(g.lower() for g in secret_globs if g)

        def _is_blocked(path_str: str) -> bool:
            if any(path_str == ex or path_str.startswith(ex + "/") for ex in excluded):
                return True
            if norm_suffixes and path_str.endswith(norm_suffixes):
                return True
            if globs_lower:
                name_lower = Path(path_str).name.lower()
                if any(fnmatch.fnmatchcase(name_lower, pat) for pat in globs_lower):
                    return True
            return False

        def _has_blocked_or_skipped_ancestor(path_str: str) -> bool:
            rel = path_str[len(root_prefix):]
            parts = Path(rel).parts
            cur = root_str
            for idx, part in enumerate(parts):
                cur = f"/{part}" if cur == "/" else f"{cur}/{part}"
                if _is_blocked(cur):
                    return True
                if idx < len(parts) - 1:
                    anc = self._entries.get(cur)
                    if anc is not None and (anc.is_symlink or anc.is_dataless):
                        return True
            return False

        total = 0
        entries_counted = 0
        truncated_reason: str | None = None
        seen_links: set[tuple[str, int]] = set()
        child_bytes: dict[str, int] = {}

        for key in sorted(self._entries):
            if not key.startswith(root_prefix):
                continue
            if _has_blocked_or_skipped_ancestor(key):
                continue
            entry = self._entries[key]
            entries_counted += 1
            if entries_counted > max_entries:
                entries_counted = max_entries
                truncated_reason = "max_entries"
                break
            if entry.is_symlink or entry.is_dataless:
                continue
            if not entry.is_directory and entry.hard_link_count > 1:
                link_key = (entry.volume_uuid, entry.inode)
                if link_key in seen_links:
                    continue
                seen_links.add(link_key)
            size = 0 if entry.is_directory else len(entry.content)
            total += size
            if not aggregate_only:
                rel = key[len(root_prefix):]
                first_part = rel.split("/", 1)[0]
                child_path = f"/{first_part}" if root_str == "/" else f"{root_str}/{first_part}"
                child_bytes[child_path] = child_bytes.get(child_path, 0) + size

        top_children = [
            ChildSizeEntry(name=Path(p).name, path=p, bytes=b)
            for p, b in sorted(child_bytes.items(), key=lambda kv: (-kv[1], kv[0]))[:15]
        ]
        return PathTreeScanResult(
            allocated_bytes=total,
            private_footprint_bytes=total,
            status="partial" if truncated_reason is not None else "complete",
            entries=entries_counted,
            skipped_permission_dirs=0,
            top_children=top_children,
            truncated_reason=truncated_reason,
        )

    def probe_host_governor(self) -> HostThermalMemoryState:
        return self._host_state

    def reveal_in_finder(self, path: Path) -> bool:
        self.revealed_paths.append(str(Path(path)))
        return False

    def remove_file(self, path: Path | str) -> bool:
        key = str(Path(path))
        self._cow_shared_paths.discard(key)
        return self._entries.pop(key, None) is not None


__all__ = ["InMemoryFakePlatformAdapter", "PlatformAdapter"]
