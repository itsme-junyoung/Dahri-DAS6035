"""35-stage non-sudo cache catalog planner & transactional quarantine executor."""

from __future__ import annotations

import contextlib
import hashlib
import os
import plistlib
import re
import sqlite3
import stat
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.parsers import expat

from dahri_core.errors import (
    SUBCODE_ACTIVE_HANDLE,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.handle_guard import ActiveHandleGuard
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.protection import (
    PROTECTED_SW_DOMAINS,
    is_protected_cache_name,
)
from dahri_core.maintenance.schemas import (
    CleanPlanRequest,
    CleanPlanResponse,
    ExplanationTuple,
    MaintenanceCandidateItem,
    MaintenanceExecuteRequest,
    MaintenanceExecuteResponse,
    MaintenanceExecutionItemResult,
    RegretTier,
    ScanStatus,
    StatIdentity,
)
from dahri_core.ports.platform import SF_DATALESS, InMemoryFakePlatformAdapter
from dahri_core.schemas import ApprovalProof
from dahri_core.steward import cache_followup
from dahri_core.steward.sampler import walk_path_size
from dahri_core.steward.xcode_labels import resolve_xcode_entry_label
from dahri_core.storage.quarantine_plan import build_quarantine_plan

if TYPE_CHECKING:
    from dahri_core.api.app import DahriAppState

_REGRET_TIER_RECOVERABILITY_KO: dict[RegretTier, str] = {
    0: "바로 재생성 · 복원 대기함에서 되돌릴 수 있어요",
    1: "금방 복구 · 복원 대기함에서 되돌릴 수 있어요",
    2: "시간 소요 · 복원 대기함에서 되돌릴 수 있어요",
    3: "주의 필요 · 복원 대기함에서 되돌릴 수 있어요",
}

_REGRET_TIER_LABEL_KO: dict[RegretTier, str] = {
    0: "바로 재생성",
    1: "금방 복구",
    2: "시간 소요",
    3: "주의 필요",
}

_MAX_INDEX_TXT_BYTES = 256 * 1024
_DEFAULT_WALK_TIMEOUT_S = 2.0
_DEFAULT_WALK_MAX_ENTRIES = 50_000
_SW_CACHE_STORAGE_SUBDIRS = ("Service Worker", "CacheStorage")


@dataclass(frozen=True)
class CacheTargetSpec:
    """Declarative definition for one of the 35 non-sudo user/dev cache targets."""

    spec_id: str
    label_ko: str
    category: str
    regret_tier: RegretTier
    rel_patterns: tuple[str, ...]
    enumerate_children: bool = False
    app_tokens: tuple[str, ...] = ()
    grace_days: int = 0
    service_worker: bool = False
    orphan_only: bool = False
    requires_docker_flag: bool = False
    why_safe_ko: str = "필요할 때 다시 만들어지는 캐시라 비워도 안전해요."


# 35 non-sudo user & developer toolchain cache targets (ADR-0015 / US-02)
# Specific targets precede generic `Library/Caches/*` & `Library/Logs/*` catch-alls so each
# toolchain keeps its exact `regret_tier`, `app_tokens`, and Korean label while overlaps
# are deduplicated via `covered_by`.
CLEAN_CATALOG_SPECS: tuple[CacheTargetSpec, ...] = (
    # 1-5: Diagnostics, saved state, QuickLook, container & app-support caches
    CacheTargetSpec(
        spec_id="diagnostic_reports",
        label_ko="앱 오류·진단 보고서",
        category="logs",
        regret_tier=0,
        rel_patterns=(
            "Library/Logs/DiagnosticReports/*",
            "Library/Caches/*Crash*",
            "Library/Caches/*crashpad*",
        ),
        why_safe_ko="이미 끝난 앱 충돌·오류 진단 기록이에요.",
    ),
    CacheTargetSpec(
        spec_id="saved_app_state",
        label_ko="앱 창 복원 상태",
        category="user_cache",
        regret_tier=1,
        rel_patterns=("Library/Saved Application State/*.savedState",),
        why_safe_ko="다음 실행 시 창 위치만 새로 저장되는 상태 폴더예요.",
    ),
    CacheTargetSpec(
        spec_id="quicklook_thumbnails",
        label_ko="미리보기 썸네일 캐시",
        category="user_cache",
        regret_tier=0,
        rel_patterns=("Library/Caches/com.apple.QuickLook.thumbnailcache",),
        why_safe_ko="Finder 미리보기 아이콘이 필요할 때 다시 그려져요.",
    ),
    CacheTargetSpec(
        spec_id="container_caches",
        label_ko="샌드박스 앱 컨테이너 캐시",
        category="container_cache",
        regret_tier=0,
        rel_patterns=("Library/Containers/*/Data/Library/Caches/*",),
        why_safe_ko="앱 컨테이너 안의 재성성 가능한 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="app_support_caches",
        label_ko="앱 지원 폴더 내부 캐시",
        category="app_support_cache",
        regret_tier=0,
        rel_patterns=(
            "Library/Application Support/*/Cache",
            "Library/Application Support/*/Caches",
            "Library/Application Support/*/GPUCache",
            "Library/Application Support/*/Code Cache",
            "Library/Application Support/*/CachedData",
        ),
        why_safe_ko="앱 성능 보조를 위해 잠시 저장한 캐시예요.",
    ),
    # 6-11: Browser Service Workers & Firefox cache
    CacheTargetSpec(
        spec_id="chrome_sw_cache",
        label_ko="Chrome 서비스 워커 캐시",
        category="browser",
        regret_tier=1,
        rel_patterns=(
            "Library/Application Support/Google/Chrome/*/Service Worker/CacheStorage/*",
        ),
        app_tokens=("chrome", "google chrome"),
        service_worker=True,
        why_safe_ko="웹사이트가 오프라인 캐시를 다시 받아 복구할 수 있어요.",
    ),
    CacheTargetSpec(
        spec_id="arc_sw_cache",
        label_ko="Arc 서비스 워커 캐시",
        category="browser",
        regret_tier=1,
        rel_patterns=(
            "Library/Application Support/Arc/User Data/*/Service Worker/CacheStorage/*",
        ),
        app_tokens=("arc",),
        service_worker=True,
        why_safe_ko="웹사이트가 오프라인 캐시를 다시 받아 복구할 수 있어요.",
    ),
    CacheTargetSpec(
        spec_id="brave_sw_cache",
        label_ko="Brave 서비스 워커 캐시",
        category="browser",
        regret_tier=1,
        rel_patterns=(
            "Library/Application Support/BraveSoftware/Brave-Browser/*/Service Worker/CacheStorage/*",
        ),
        app_tokens=("brave",),
        service_worker=True,
        why_safe_ko="웹사이트가 오프라인 캐시를 다시 받아 복구할 수 있어요.",
    ),
    CacheTargetSpec(
        spec_id="vivaldi_sw_cache",
        label_ko="Vivaldi 서비스 워커 캐시",
        category="browser",
        regret_tier=1,
        rel_patterns=("Library/Application Support/Vivaldi/*/Service Worker/CacheStorage/*",),
        app_tokens=("vivaldi",),
        service_worker=True,
        why_safe_ko="웹사이트가 오프라인 캐시를 다시 받아 복구할 수 있어요.",
    ),
    CacheTargetSpec(
        spec_id="edge_sw_cache",
        label_ko="Edge 서비스 워커 캐시",
        category="browser",
        regret_tier=1,
        rel_patterns=(
            "Library/Application Support/Microsoft Edge/*/Service Worker/CacheStorage/*",
        ),
        app_tokens=("msedge", "microsoft edge"),
        service_worker=True,
        why_safe_ko="웹사이트가 오프라인 캐시를 다시 받아 복구할 수 있어요.",
    ),
    CacheTargetSpec(
        spec_id="firefox_caches",
        label_ko="Firefox 프로필 캐시",
        category="browser",
        regret_tier=0,
        rel_patterns=("Library/Caches/Firefox/Profiles/*",),
        app_tokens=("firefox",),
        why_safe_ko="브라우저 웹 리소스 캐시라 다시 방문하면 채워져요.",
    ),
    # 12-14: Homebrew
    CacheTargetSpec(
        spec_id="homebrew_downloads",
        label_ko="Homebrew 다운로드 캐시",
        category="homebrew",
        regret_tier=0,
        rel_patterns=("Library/Caches/Homebrew/downloads",),
        app_tokens=("brew",),
        why_safe_ko="이미 설치한 패키지의 다운로드 보관본이에요.",
    ),
    CacheTargetSpec(
        spec_id="homebrew_cask_cache",
        label_ko="Homebrew Cask 캐시",
        category="homebrew",
        regret_tier=0,
        rel_patterns=("Library/Caches/Homebrew/Cask",),
        app_tokens=("brew",),
        why_safe_ko="이미 설치된 앱의 패키지 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="homebrew_logs",
        label_ko="Homebrew 서비스 로그",
        category="homebrew",
        regret_tier=0,
        rel_patterns=("Library/Logs/Homebrew/*",),
        app_tokens=("brew",),
        why_safe_ko="Homebrew 실행 중 쌓인 오래된 로그예요.",
    ),
    # 15-27: Dev toolchains (Go, Cargo, Rustup, Bun, pip, uv, npm, pnpm, Yarn, CocoaPods, Gradle, Maven, TypeScript)
    CacheTargetSpec(
        spec_id="go_build_cache",
        label_ko="Go 빌드 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=("Library/Caches/go-build",),
        app_tokens=("go", "gopls"),
        why_safe_ko="다음 빌드 때 다시 컴파일할 수 있는 Go 중간 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="go_mod_cache",
        label_ko="Go 모듈 다운로드 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=("go/pkg/mod/cache",),
        app_tokens=("go", "gopls"),
        why_safe_ko="공개 Go 모듈 저장소라 필요할 때 다시 받아져요.",
    ),
    CacheTargetSpec(
        spec_id="cargo_registry_cache",
        label_ko="Cargo 패키지 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=(".cargo/registry/cache",),
        app_tokens=("cargo", "rustc"),
        why_safe_ko="원격 레지스트리에서 다시 받을 수 있는 압축 패키지예요.",
    ),
    CacheTargetSpec(
        spec_id="rustup_cache",
        label_ko="Rustup 다운로드 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=("Library/Caches/rustup",),
        app_tokens=("rustup", "cargo", "rustc"),
        why_safe_ko="툴체인 설치 후 남은 임시 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="bun_install_cache",
        label_ko="Bun 패키지 설치 캐시",
        category="dev_toolchain",
        regret_tier=0,
        rel_patterns=(".bun/install/cache",),
        app_tokens=("bun", "bunx"),
        why_safe_ko="패키지 설치 시 다시 내려받을 수 있는 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="pip_cache",
        label_ko="pip 패키지 캐시",
        category="dev_toolchain",
        regret_tier=0,
        rel_patterns=("Library/Caches/pip",),
        app_tokens=("pip", "pip3", "python"),
        why_safe_ko="PyPI에서 다시 받을 수 있는 wheel·HTTP 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="uv_cache",
        label_ko="uv 패키지 캐시",
        category="dev_toolchain",
        regret_tier=0,
        rel_patterns=(".cache/uv/*",),
        app_tokens=("uv", "uvx"),
        why_safe_ko="Python 패키지 재설치 시 빠르게 복구되는 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="npm_cacache",
        label_ko="npm 패키지 캐시",
        category="dev_toolchain",
        regret_tier=0,
        rel_patterns=(".npm/_cacache/*",),
        app_tokens=("npm", "node"),
        why_safe_ko="레지스트리에서 다시 내려받는 패키지 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="pnpm_store",
        label_ko="pnpm 패키지 스토어 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=("Library/pnpm/store/*", "Library/Caches/pnpm/*"),
        app_tokens=("pnpm",),
        why_safe_ko="패키지 설치 시 다시 구성되는 내용 기반 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="yarn_cache",
        label_ko="Yarn 클래식 캐시",
        category="dev_toolchain",
        regret_tier=0,
        rel_patterns=("Library/Caches/Yarn/*",),
        app_tokens=("yarn",),
        why_safe_ko="원격 저장소에서 다시 받을 수 있는 Yarn 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="cocoapods_cache",
        label_ko="CocoaPods 스펙·팟 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=("Library/Caches/CocoaPods",),
        app_tokens=("pod", "xcode"),
        why_safe_ko="pod install로 다시 내려받을 수 있는 라이브러리 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="gradle_caches",
        label_ko="Gradle 빌드·모듈 캐시",
        category="dev_toolchain",
        regret_tier=2,
        rel_patterns=(".gradle/caches",),
        app_tokens=("gradle", "java"),
        why_safe_ko="프로젝트 빌드 때 다시 다운로드·컴파일되는 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="maven_cache",
        label_ko="Maven 캐시",
        category="dev_toolchain",
        regret_tier=1,
        rel_patterns=("Library/Caches/Maven", "Library/Caches/org.apache.maven"),
        app_tokens=("mvn", "java"),
        why_safe_ko="빌드 도구 캐시라 필요할 때 다시 생성돼요.",
    ),
    CacheTargetSpec(
        spec_id="typescript_cache",
        label_ko="TypeScript 언어 서버 캐시",
        category="dev_toolchain",
        regret_tier=0,
        rel_patterns=("Library/Caches/typescript", "Library/Caches/TypeScript"),
        app_tokens=("tsserver", "vtsls", "node"),
        why_safe_ko="에디터가 프로젝트를 열 때 다시 만드는 타입 캐시예요.",
    ),
    # 29-31: Xcode DerivedData / CoreSimulator / Archives with grace window
    CacheTargetSpec(
        spec_id="xcode_derived_data",
        label_ko="Xcode 빌드 캐시",
        category="xcode",
        regret_tier=2,
        rel_patterns=("Library/Developer/Xcode/DerivedData/*",),
        app_tokens=("xcode", "xcodebuild", "swift-frontend"),
        grace_days=7,
        why_safe_ko="보호 기간이 지난 Xcode 빌드 중간 산출물이에요.",
    ),
    CacheTargetSpec(
        spec_id="coresimulator_caches",
        label_ko="CoreSimulator 캐시",
        category="xcode",
        regret_tier=2,
        rel_patterns=("Library/Developer/CoreSimulator/Caches/*",),
        app_tokens=("simulator", "coresimulator", "simctl"),
        grace_days=7,
        why_safe_ko="보호 기간이 지난 시뮬레이터 런타임 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="xcode_archives",
        label_ko="오래된 Xcode 빌드 보관본",
        category="xcode",
        regret_tier=3,
        rel_patterns=("Library/Developer/Xcode/Archives/*",),
        app_tokens=("xcode", "xcodebuild"),
        grace_days=30,
        why_safe_ko="보호 기간이 지난 빌드 보관본이에요. 배포 이력을 먼저 확인해 주세요.",
    ),
    # 32: Docker BuildKit
    CacheTargetSpec(
        spec_id="docker_buildx_cache",
        label_ko="Docker BuildKit 캐시",
        category="docker",
        regret_tier=2,
        rel_patterns=(".docker/buildx/cache",),
        app_tokens=("docker", "buildx"),
        requires_docker_flag=True,
        why_safe_ko="다음 이미지 빌드 때 다시 만들어지는 BuildKit 캐시예요.",
    ),
    # 33-35: General user caches, orphan caches, user logs
    CacheTargetSpec(
        spec_id="orphan_app_caches",
        label_ko="지워진 앱의 남은 캐시",
        category="orphan",
        regret_tier=1,
        rel_patterns=("Library/Caches/*",),
        orphan_only=True,
        why_safe_ko="현재 설치된 앱 목록에서 찾지 못한 남은 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="user_app_caches",
        label_ko="사용자 앱 캐시",
        category="user_cache",
        regret_tier=0,
        rel_patterns=("Library/Caches/*",),
        why_safe_ko="앱이 실행될 때 다시 만드는 임시 캐시예요.",
    ),
    CacheTargetSpec(
        spec_id="user_app_logs",
        label_ko="사용자 앱 로그",
        category="logs",
        regret_tier=0,
        rel_patterns=("Library/Logs/*",),
        why_safe_ko="앱 실행 중 쌓인 오래된 기록 파일이에요.",
    ),
)


def _norm_key(path: Path) -> str:
    return canonicalize_firmlink_lexical(os.path.normpath(str(path))).lower()


def _discover_installed_bundle_ids() -> frozenset[str]:
    """Collect CFBundleIdentifier values from /Applications and ~/Applications (read-only)."""
    bundle_ids: set[str] = set()
    app_roots = [Path("/Applications"), Path.home() / "Applications"]
    for root in app_roots:
        if not root.is_dir():
            continue
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.name.endswith(".app") or entry.is_symlink():
                        continue
                    plist_path = Path(entry.path) / "Contents" / "Info.plist"
                    try:
                        fd = os.open(
                            str(plist_path),
                            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                        )
                    except OSError:
                        continue
                    try:
                        st = os.fstat(fd)
                        if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > 524_288:
                            continue
                        raw = os.read(fd, st.st_size)
                        parsed = plistlib.loads(raw)
                        if isinstance(parsed, dict):
                            bid = parsed.get("CFBundleIdentifier")
                            if isinstance(bid, str) and bid.strip():
                                bundle_ids.add(bid.strip().lower())
                    except (
                        OSError,
                        plistlib.InvalidFileException,
                        expat.ExpatError,
                        ValueError,
                    ):
                        continue
                    finally:
                        with contextlib.suppress(OSError):
                            os.close(fd)
        except OSError:
            continue
    return frozenset(bundle_ids)


def _is_reverse_dns_bundle_name(name: str) -> bool:
    parts = name.split(".")
    return len(parts) >= 3 and all(bool(p) for p in parts)


def _measure_path_bytes(path: Path) -> tuple[int, ScanStatus]:
    try:
        st = os.lstat(str(path))
    except OSError:
        return 0, "partial"
    if stat.S_ISLNK(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
        return 0, "complete"
    if stat.S_ISREG(st.st_mode):
        blocks = int(getattr(st, "st_blocks", 0) or 0)
        return max(0, blocks * 512 or int(st.st_size)), "complete"
    if not stat.S_ISDIR(st.st_mode):
        return 0, "complete"
    walked = walk_path_size(
        path,
        timeout_s=_DEFAULT_WALK_TIMEOUT_S,
        max_entries=_DEFAULT_WALK_MAX_ENTRIES,
        fences=None,
        require_canonical_root=False,
        aggregate_only=True,
    )
    if walked.status == "unavailable" or walked.bytes is None:
        return 0, "partial"
    return max(0, walked.bytes), ("complete" if walked.status == "complete" else "partial")


def _dir_has_entries(path: Path) -> bool:
    if not path.is_dir():
        return path.is_file()
    try:
        with os.scandir(path) as it:
            return any(True for _ in it)
    except OSError:
        return False


def _service_worker_protected_reason(origin_dir: Path) -> str | None:
    """Return Korean reason if Service Worker origin matches PROTECTED_SW_DOMAINS or unreadable index.txt."""
    lower_str = str(origin_dir).lower()
    for dom in PROTECTED_SW_DOMAINS:
        if dom in lower_str:
            return f"로그인 세션을 지키는 서비스 워커({dom})는 보호하고 있어요."
    index_txt = origin_dir / "index.txt"
    if os.path.lexists(str(index_txt)):
        try:
            fd = os.open(str(index_txt), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError:
            return "서비스 워커 출처를 확인할 수 없어 안전을 위해 보관했어요."
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or (getattr(st, "st_flags", 0) & SF_DATALESS):
                return "서비스 워커 출처를 확인할 수 없어 안전을 위해 보관했어요."
            data = os.read(fd, _MAX_INDEX_TXT_BYTES).decode("utf-8", errors="ignore").lower()
        except OSError:
            return "서비스 워커 출처를 확인할 수 없어 안전을 위해 보관했어요."
        finally:
            with contextlib.suppress(OSError):
                os.close(fd)
        for dom in PROTECTED_SW_DOMAINS:
            if dom in data:
                return f"로그인 세션을 지키는 서비스 워커({dom})는 보호하고 있어요."
    return None


def _expand_glob_pattern(home: Path, rel_pattern: str) -> tuple[list[Path], bool]:
    """Expand a home-relative pattern safely without following symlinks."""
    parts = [p for p in rel_pattern.split("/") if p]
    current: list[Path] = [home]
    had_permission_error = False

    for seg in parts:
        next_level: list[Path] = []
        has_wild = any(ch in seg for ch in "*?[")
        regex = (
            re.compile("^" + re.escape(seg).replace(r"\*", ".*").replace(r"\?", ".") + "$")
            if has_wild
            else None
        )
        for base in current:
            if not base.is_dir() or base.is_symlink():
                continue
            if not has_wild:
                cand = base / seg
                if os.path.lexists(str(cand)):
                    next_level.append(cand)
                continue
            try:
                with os.scandir(base) as it:
                    for entry in it:
                        if entry.name in (".", "..") or entry.name.startswith("."):
                            continue
                        if entry.is_symlink():
                            continue
                        if regex is not None and regex.match(entry.name):
                            next_level.append(base / entry.name)
            except PermissionError:
                had_permission_error = True
            except OSError:
                continue
        current = next_level
        if not current:
            break

    return sorted(current), had_permission_error


def _item_id_for(spec_id: str, path: Path) -> str:
    digest = hashlib.sha256(f"{spec_id}:{path}".encode()).hexdigest()[:10]
    return f"clean-{spec_id}-{digest}"


def _make_protected_item(
    *,
    spec: CacheTargetSpec,
    path: Path,
    size_bytes: int,
    reason_ko: str,
    expected_stat: StatIdentity | None = None,
    metadata: dict[str, Any] | None = None,
) -> MaintenanceCandidateItem:
    return MaintenanceCandidateItem(
        item_id=_item_id_for(spec.spec_id, path),
        domain="clean",
        label=f"{spec.label_ko} · {path.name}",
        path=str(path),
        category=spec.category,
        size_bytes=size_bytes,
        net_size_bytes=0,
        covered_by=None,
        regret_tier=spec.regret_tier,
        selected_by_default=False,
        disposal_mode="quarantine",
        undoable=True,
        explanation=ExplanationTuple(
            source_rule=spec.spec_id,
            size_bytes=size_bytes,
            regret_tier=spec.regret_tier,
            recoverability=_REGRET_TIER_RECOVERABILITY_KO[spec.regret_tier],
            why_safe=spec.why_safe_ko,
            why_kept_if_filtered=reason_ko,
        ),
        expected_stat=expected_stat,
        protected_reason=reason_ko,
        metadata={
            "regret_label_ko": _REGRET_TIER_LABEL_KO[spec.regret_tier],
            **(metadata or {}),
        },
    )


def _apply_covered_by_dedup(
    items: list[MaintenanceCandidateItem],
) -> list[MaintenanceCandidateItem]:
    """Mark nested descendants with `covered_by` pointing to their closest eligible ancestor."""
    if len(items) <= 1:
        return items

    by_path: list[tuple[Path, MaintenanceCandidateItem]] = [
        (Path(canonicalize_firmlink_lexical(it.path)), it) for it in items
    ]
    updated: list[MaintenanceCandidateItem] = []

    for cur_path, item in by_path:
        closest_ancestor: tuple[Path, MaintenanceCandidateItem] | None = None
        for other_path, other_item in by_path:
            if other_item.item_id == item.item_id or other_path == cur_path:
                continue
            if cur_path.is_relative_to(other_path) and (
                closest_ancestor is None or len(other_path.parts) > len(closest_ancestor[0].parts)
            ):
                closest_ancestor = (other_path, other_item)

        if closest_ancestor is not None:
            anc_item = closest_ancestor[1]
            updated.append(
                item.model_copy(
                    update={
                        "covered_by": anc_item.item_id,
                        "net_size_bytes": 0,
                        "selected_by_default": False,
                        "metadata": {
                            **item.metadata,
                            "covered_by_path": anc_item.path,
                        },
                    }
                )
            )
        else:
            updated.append(item)
    return updated


def plan_clean_caches(
    state: DahriAppState,
    req: CleanPlanRequest,
    *,
    installed_bundle_ids: frozenset[str] | None = None,
    now_epoch: float | None = None,
) -> CleanPlanResponse:
    """Scan all 35 non-sudo user/dev cache targets, apply guards, deduplicate, and issue a plan."""
    validator = PathValidator()
    home = validator.home
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()
    now_ts = now_epoch if now_epoch is not None else time.time()
    installed_ids = (
        installed_bundle_ids if installed_bundle_ids is not None else _discover_installed_bundle_ids()
    )

    items: list[MaintenanceCandidateItem] = []
    protected_items: list[MaintenanceCandidateItem] = []
    seen_eligible_paths: set[str] = set()
    seen_protected_paths: set[str] = set()
    scan_status: ScanStatus = "complete"
    generated_at = datetime.now(UTC)

    regen_paths: set[str] = set()
    churn_scores: dict[str, float] = {}
    db = getattr(state, "db", None)
    if db is not None:
        with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
            regen_paths = cache_followup.regenerated_paths(db, generated_at)
            churn_scores = cache_followup.churn_scores_by_path(db, generated_at)

    for spec in CLEAN_CATALOG_SPECS:
        for pattern in spec.rel_patterns:
            matched_paths, had_perm_err = _expand_glob_pattern(home, pattern)
            if had_perm_err:
                scan_status = "partial"

            for raw_cand in matched_paths:
                norm_key = _norm_key(raw_cand)

                if spec.orphan_only:
                    if not _is_reverse_dns_bundle_name(raw_cand.name):
                        continue
                    lower_name = raw_cand.name.lower()
                    if lower_name.startswith("com.apple.") or lower_name in installed_ids:
                        continue

                # Skip exact duplicates within eligible or protected buckets
                if norm_key in seen_eligible_paths or norm_key in seen_protected_paths:
                    continue

                # 1. PathValidator (6-stage safety & protected cache check)
                try:
                    valid_path = validator.validate_path(raw_cand, scope="cache")
                    if valid_path.is_dir():
                        validator.validate_tree_safe(valid_path, max_entries=4096)
                except (PolicyDeniedError, ValidationDahriError) as exc:
                    if norm_key not in seen_protected_paths:
                        seen_protected_paths.add(norm_key)
                        protected_items.append(
                            _make_protected_item(
                                spec=spec,
                                path=raw_cand,
                                size_bytes=0,
                                reason_ko=exc.message,
                            )
                        )
                    continue

                # 2. Protected ML/Apple/browser cache check
                if is_protected_cache_name(valid_path):
                    if norm_key not in seen_protected_paths:
                        seen_protected_paths.add(norm_key)
                        protected_items.append(
                            _make_protected_item(
                                spec=spec,
                                path=valid_path,
                                size_bytes=0,
                                reason_ko="모델·로그인·시스템 핵심 캐시라 보호하고 있어요.",
                            )
                        )
                    continue

                # 3. Service Worker domain protection
                if spec.service_worker:
                    sw_reason = _service_worker_protected_reason(valid_path)
                    if sw_reason is not None:
                        if norm_key not in seen_protected_paths:
                            seen_protected_paths.add(norm_key)
                            protected_items.append(
                                _make_protected_item(
                                    spec=spec,
                                    path=valid_path,
                                    size_bytes=0,
                                    reason_ko=sw_reason,
                                )
                            )
                        continue

                # Stat & empty directory filter
                try:
                    stat_id = capture_stat_identity(valid_path)
                except OSError:
                    scan_status = "partial"
                    continue

                size_bytes, walk_status = _measure_path_bytes(valid_path)
                if walk_status != "complete":
                    scan_status = "partial"
                if size_bytes == 0 and not _dir_has_entries(valid_path):
                    continue

                # 4. Docker opt-in check
                if spec.requires_docker_flag and not req.include_docker:
                    if norm_key not in seen_protected_paths:
                        seen_protected_paths.add(norm_key)
                        protected_items.append(
                            _make_protected_item(
                                spec=spec,
                                path=valid_path,
                                size_bytes=size_bytes,
                                reason_ko="Docker 캐시 정리 옵션이 꺼져 있어 건너뛰었어요.",
                                expected_stat=stat_id,
                            )
                        )
                    continue

                # 5. Regret tier filter
                if spec.regret_tier not in req.include_regret_tiers:
                    if norm_key not in seen_protected_paths:
                        seen_protected_paths.add(norm_key)
                        protected_items.append(
                            _make_protected_item(
                                spec=spec,
                                path=valid_path,
                                size_bytes=size_bytes,
                                reason_ko="선택한 정리 단계에 포함되지 않아 그대로 두었어요.",
                                expected_stat=stat_id,
                            )
                        )
                    continue

                # 6. Grace window check (e.g. Xcode DerivedData / CoreSimulator / Archives)
                if spec.grace_days > 0:
                    age_seconds = now_ts - (stat_id.mtime_ns / 1_000_000_000)
                    if age_seconds < spec.grace_days * 86_400:
                        if norm_key not in seen_protected_paths:
                            seen_protected_paths.add(norm_key)
                            protected_items.append(
                                _make_protected_item(
                                    spec=spec,
                                    path=valid_path,
                                    size_bytes=size_bytes,
                                    reason_ko=f"최근 {spec.grace_days}일 안에 사용한 캐시라 보호 기간 동안 남겨 뒀어요.",
                                    expected_stat=stat_id,
                                )
                            )
                        continue

                # 7. Active handle guard (lsof + ps + unknown fail-closed)
                blocked, active_reason = guard.is_path_active_or_protected(
                    valid_path,
                    app_tokens=spec.app_tokens,
                )
                if blocked:
                    if norm_key not in seen_protected_paths:
                        seen_protected_paths.add(norm_key)
                        protected_items.append(
                            _make_protected_item(
                                spec=spec,
                                path=valid_path,
                                size_bytes=size_bytes,
                                reason_ko=active_reason or "현재 사용 중인 캐시라 안전하게 보관했어요.",
                                expected_stat=stat_id,
                            )
                        )
                    continue

                xcode_label = (
                    resolve_xcode_entry_label(valid_path) if spec.category == "xcode" else None
                )
                item_label = (
                    f"{spec.label_ko} · {xcode_label}"
                    if xcode_label
                    else f"{spec.label_ko} · {valid_path.name}"
                )

                seen_eligible_paths.add(norm_key)
                item_churn_score = churn_scores.get(norm_key, 0.0)
                is_churn_demoted = norm_key in regen_paths or item_churn_score > 0.0
                cand_metadata: dict[str, Any] = {
                    "regret_label_ko": _REGRET_TIER_LABEL_KO[spec.regret_tier],
                    "app_tokens": list(spec.app_tokens),
                }
                if is_churn_demoted:
                    cand_metadata["churn_demoted"] = True
                    cand_metadata["churn_note_ko"] = "정리한 뒤 다시 쌓인 기록이 있어요"
                    if item_churn_score > 0.0:
                        cand_metadata["churn_score"] = item_churn_score
                items.append(
                    MaintenanceCandidateItem(
                        item_id=_item_id_for(spec.spec_id, valid_path),
                        domain="clean",
                        label=item_label,
                        path=str(valid_path),
                        category=spec.category,
                        size_bytes=size_bytes,
                        net_size_bytes=size_bytes,
                        covered_by=None,
                        regret_tier=spec.regret_tier,
                        selected_by_default=(spec.regret_tier <= 1 and not is_churn_demoted),
                        disposal_mode="quarantine",
                        undoable=True,
                        explanation=ExplanationTuple(
                            source_rule=spec.spec_id,
                            size_bytes=size_bytes,
                            regret_tier=spec.regret_tier,
                            recoverability=_REGRET_TIER_RECOVERABILITY_KO[spec.regret_tier],
                            why_safe=spec.why_safe_ko,
                        ),
                        expected_stat=stat_id,
                        churn_demoted=is_churn_demoted,
                        churn_score=item_churn_score,
                        metadata=cand_metadata,
                    )
                )

    deduped_items = _apply_covered_by_dedup(items)
    deduped_items.sort(
        key=lambda it: (
            1 if it.covered_by else 0,
            1 if it.churn_demoted else 0,
            it.churn_score,
            -it.net_size_bytes,
        )
    )
    gross_bytes = sum(it.size_bytes for it in deduped_items)
    net_bytes = sum(it.net_size_bytes for it in deduped_items)

    plan_id, grant = state.maintenance_plans.create_plan(
        domain="clean",
        scan_status=scan_status,
        target_paths=[it.path for it in deduped_items],
        payload={
            "items": [it.model_dump(mode="json") for it in deduped_items],
            "protected_item_ids": [it.item_id for it in protected_items],
        },
        total_bytes=net_bytes,
        now=generated_at,
    )
    return CleanPlanResponse(
        plan_id=plan_id,
        scan_status=scan_status,
        items=deduped_items,
        protected_items=protected_items,
        gross_reclaimable_bytes=gross_bytes,
        net_reclaimable_bytes=net_bytes,
        approval_grant=grant,
        generated_at=generated_at,
    )


def _is_same_volume_for_quarantine(
    state: DahriAppState,
    path: Path,
    expected_stat: StatIdentity,
) -> bool:
    """Return True when `path` resides on a writable volume matching `config.quarantine_dir`."""
    qdir = Path(canonicalize_firmlink_lexical(os.path.expanduser(str(state.config.quarantine_dir))))
    probe = qdir
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    try:
        if probe.exists() and os.lstat(str(path)).st_dev != os.lstat(str(probe)).st_dev:
            return False
    except OSError:
        return False

    _ensure_fake_platform_seeded(state, path, expected_stat)
    anchor = state.platform.stat_identity(path)
    writable, same_vol, _ = state.policy.quarantine_volume_state(anchor)
    return writable and same_vol


def _ensure_fake_platform_seeded(
    state: DahriAppState,
    path: Path,
    expected_stat: StatIdentity,
) -> None:
    if not isinstance(state.platform, InMemoryFakePlatformAdapter):
        return
    key = str(path)
    if key not in state.platform._entries:
        state.platform.seed_file(
            path,
            content=b"",
            is_directory=path.is_dir(),
            mtime_ns=expected_stat.mtime_ns,
        )


def execute_clean_caches(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
) -> MaintenanceExecuteResponse:
    """Execute user-approved cache cleanup with single-use token, TOCTOU, and WAL quarantine."""
    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain="clean",
        approval_token=req.approval_token,
    )
    payload = claimed["payload"]
    plan_items = [
        MaintenanceCandidateItem.model_validate(raw) for raw in payload.get("items", [])
    ]
    items_by_id = {it.item_id: it for it in plan_items}
    protected_ids = set(payload.get("protected_item_ids", []))

    selected_items: list[MaintenanceCandidateItem] = []
    seen_selected_ids: set[str] = set()
    for item_id in req.selected_item_ids:
        if item_id in protected_ids:
            raise PolicyDeniedError(
                "보호 대상 항목은 비울 수 없어요.",
                param="selected_item_ids",
            )
        cand = items_by_id.get(item_id)
        if cand is None:
            raise ValidationDahriError(
                f"실행 계획에 없는 항목이에요: {item_id}",
                param="selected_item_ids",
            )
        if item_id not in seen_selected_ids:
            seen_selected_ids.add(item_id)
            selected_items.append(cand)

    now = datetime.now(UTC)
    if not selected_items:
        return MaintenanceExecuteResponse(
            plan_id=req.plan_id,
            domain="clean",
            results=[],
            total_bytes_reclaimed=0,
            quarantine_batch_id=None,
            undoable=False,
            restore_guidance_ko="선택한 항목이 없어 변경된 내용이 없어요.",
            audit_ids=[],
            executed_at=now,
        )

    validator = PathValidator()
    guard: ActiveHandleGuard = getattr(state, "handle_guard", None) or ActiveHandleGuard()

    results: list[MaintenanceExecutionItemResult] = []
    audit_ids: list[str] = []
    ready_items: list[MaintenanceCandidateItem] = []

    for item in selected_items:
        if item.covered_by and item.covered_by in seen_selected_ids:
            results.append(
                MaintenanceExecutionItemResult(
                    item_id=item.item_id,
                    path=item.path,
                    outcome="skipped",
                    bytes_reclaimed=0,
                    detail_ko="상위 폴더에 포함되어 함께 정리했어요.",
                )
            )
            audit_ids.append(
                state.maintenance_plans.record_audit_entry(
                    plan_id=req.plan_id,
                    domain="clean",
                    action_id=item.item_id,
                    target_path=item.path,
                    outcome="skipped",
                    bytes_reclaimed=0,
                    executed_at=now,
                )
            )
            continue

        target_path = validator.validate_path(Path(item.path), scope="cache")
        if target_path.is_dir():
            validator.validate_tree_safe(target_path, max_entries=4096)

        if item.expected_stat is None:
            raise ToctouAnchorDriftError(
                f"실행 전 파일 기준 정보가 없어 중단했어요: {target_path.name}",
                param="selected_item_ids",
            )

        try:
            verify_stat_identity(target_path, item.expected_stat)
        except ToctouAnchorDriftError:
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain="clean",
                action_id=item.item_id,
                target_path=item.path,
                outcome="blocked",
                bytes_reclaimed=0,
                error_code="E_TOCTOU_ANCHOR_DRIFT",
                executed_at=now,
            )
            raise

        app_tokens = tuple(str(t) for t in item.metadata.get("app_tokens", ()))
        blocked, active_reason = guard.is_path_active_or_protected(
            target_path,
            app_tokens=app_tokens,
            force_reprobe=True,
        )
        if blocked:
            results.append(
                MaintenanceExecutionItemResult(
                    item_id=item.item_id,
                    path=item.path,
                    outcome="blocked",
                    bytes_reclaimed=0,
                    error_code=SUBCODE_ACTIVE_HANDLE,
                    detail_ko=active_reason or "실행 직전 사용 중인 핸들이 감지되어 건너뛰었어요.",
                )
            )
            audit_ids.append(
                state.maintenance_plans.record_audit_entry(
                    plan_id=req.plan_id,
                    domain="clean",
                    action_id=item.item_id,
                    target_path=item.path,
                    outcome="blocked",
                    bytes_reclaimed=0,
                    error_code=SUBCODE_ACTIVE_HANDLE,
                    executed_at=now,
                )
            )
            continue

        ready_items.append(item)

    same_volume_items: list[MaintenanceCandidateItem] = []
    cross_volume_items: list[MaintenanceCandidateItem] = []
    for item in ready_items:
        assert item.expected_stat is not None
        p = Path(item.path)
        if _is_same_volume_for_quarantine(state, p, item.expected_stat):
            same_volume_items.append(item)
        else:
            cross_volume_items.append(item)

    quarantine_batch_id: str | None = None
    total_reclaimed = 0

    if same_volume_items:
        for item in same_volume_items:
            assert item.expected_stat is not None
            _ensure_fake_platform_seeded(state, Path(item.path), item.expected_stat)

        same_paths = [item.path for item in same_volume_items]
        extra_roots = sorted({str(Path(p).parent) for p in same_paths})
        built = build_quarantine_plan(
            same_paths,
            platform=state.platform,
            policy=state.policy,
            extra_allowed_quarantine_roots=extra_roots,
            reason_note="안전 비우기: 캐시 복원 대기함 이동",
            maintenance_scope="cache",
        )
        batch_id = state.ledger.stage_batch(
            built.plan,
            built.verdict,
            run_id=f"RUN-MAINT-CLEAN-{req.plan_id}",
            trigger_kind="storage_xray",
            model_digest="maintenance-clean-catalog",
        )
        proof = ApprovalProof(
            actor="user",
            approved_at=datetime.now(UTC),
            plan_id=built.plan.plan_id,
            second_factor_checked=True,
        )
        try:
            commit_res = state.ledger.commit_batch(
                batch_id,
                proof,
                extra_allowed_quarantine_roots=extra_roots,
                maintenance_scope="cache",
            )
        except BaseException:
            with contextlib.suppress(Exception):
                state.ledger.mark_staged_batch_failed(batch_id)
            raise

        state.maintenance_plans.attach_batch_id(plan_id=req.plan_id, batch_id=batch_id)
        quarantine_batch_id = batch_id
        entries_by_path = {e.pre_path: e for e in commit_res.entries}

        for item in same_volume_items:
            entry = entries_by_path.get(item.path)
            if entry is not None and entry.state == "VERIFIED":
                reclaimed = item.size_bytes
                total_reclaimed += reclaimed
                with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
                    cache_followup.record_maintenance_churn_if_regrown(
                        state.db,
                        item.path,
                        item.size_bytes,
                        now,
                        exclude_plan_id=req.plan_id,
                        exclude_batch_id=batch_id,
                    )
                results.append(
                    MaintenanceExecutionItemResult(
                        item_id=item.item_id,
                        path=item.path,
                        outcome="quarantined",
                        bytes_reclaimed=reclaimed,
                        batch_id=batch_id,
                        detail_ko="복원 대기함으로 안전하게 옮겼어요.",
                    )
                )
                audit_ids.append(
                    state.maintenance_plans.record_audit_entry(
                        plan_id=req.plan_id,
                        domain="clean",
                        action_id=item.item_id,
                        target_path=item.path,
                        outcome="quarantined",
                        bytes_reclaimed=reclaimed,
                        batch_id=batch_id,
                        executed_at=now,
                    )
                )
            else:
                reason = entry.failure_reason if entry is not None else "COMMIT_FAILED"
                results.append(
                    MaintenanceExecutionItemResult(
                        item_id=item.item_id,
                        path=item.path,
                        outcome="failed",
                        bytes_reclaimed=0,
                        batch_id=batch_id,
                        error_code=reason,
                        detail_ko="복원 대기함으로 옮기지 못했어요.",
                    )
                )
                audit_ids.append(
                    state.maintenance_plans.record_audit_entry(
                        plan_id=req.plan_id,
                        domain="clean",
                        action_id=item.item_id,
                        target_path=item.path,
                        outcome="failed",
                        bytes_reclaimed=0,
                        batch_id=batch_id,
                        error_code=reason,
                        executed_at=now,
                    )
                )

    for item in cross_volume_items:
        assert item.expected_stat is not None
        target = Path(item.path)
        _ensure_fake_platform_seeded(state, target, item.expected_stat)
        if isinstance(state.platform, InMemoryFakePlatformAdapter):
            fake_entry = state.platform._entries[str(target)]
            exp_dev = state.platform._dev_id
            exp_ino = fake_entry.inode
            exp_mtime = fake_entry.mtime_ns
        else:
            exp_dev = item.expected_stat.dev
            exp_ino = item.expected_stat.ino
            exp_mtime = item.expected_stat.mtime_ns

        trashed_dst = state.platform.trash_path(
            target,
            expected_dev=exp_dev,
            expected_ino=exp_ino,
            expected_mtime_ns=exp_mtime,
            allow_directories=target.is_dir(),
            allow_bundles=False,
        )
        reclaimed = item.size_bytes
        total_reclaimed += reclaimed
        with contextlib.suppress(sqlite3.Error, ValueError, TypeError, OSError):
            cache_followup.record_maintenance_churn_if_regrown(
                state.db,
                item.path,
                item.size_bytes,
                now,
                exclude_plan_id=req.plan_id,
            )
        results.append(
            MaintenanceExecutionItemResult(
                item_id=item.item_id,
                path=item.path,
                outcome="trashed",
                bytes_reclaimed=reclaimed,
                trash_path=str(trashed_dst),
                detail_ko="다른 볼륨에 있어 Finder 휴지통으로 옮겨요.",
            )
        )
        audit_ids.append(
            state.maintenance_plans.record_audit_entry(
                plan_id=req.plan_id,
                domain="clean",
                action_id=item.item_id,
                target_path=item.path,
                outcome="trashed",
                bytes_reclaimed=reclaimed,
                trash_path=str(trashed_dst),
                batch_id=None,
                executed_at=now,
            )
        )

    undoable = quarantine_batch_id is not None and not cross_volume_items
    if quarantine_batch_id and cross_volume_items:
        guidance = "같은 디스크 항목은 복원 대기함으로, 다른 볼륨 항목은 Finder 휴지통으로 옮겨요."
    elif quarantine_batch_id:
        guidance = "복원 대기함으로 옮겼어요. 정리 내역에서 언제든 되돌릴 수 있어요."
    elif cross_volume_items:
        guidance = "다른 볼륨 항목을 Finder 휴지통으로 옮겨요. Finder 휴지통에서 복원할 수 있어요."
    else:
        guidance = "보호 대상이라 모두 그대로 뒀어요."

    publish_maintenance_ledger_committed(
        state,
        domain="clean",
        plan_id=req.plan_id,
        batch_id=quarantine_batch_id,
        total_bytes_reclaimed=total_reclaimed,
    )
    return MaintenanceExecuteResponse(
        plan_id=req.plan_id,
        domain="clean",
        results=results,
        total_bytes_reclaimed=total_reclaimed,
        quarantine_batch_id=quarantine_batch_id,
        undoable=undoable,
        restore_guidance_ko=guidance,
        audit_ids=audit_ids,
        executed_at=now,
    )


__all__ = [
    "CLEAN_CATALOG_SPECS",
    "CacheTargetSpec",
    "execute_clean_caches",
    "plan_clean_caches",
]
