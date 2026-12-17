"""Clean-room 19-task macOS system optimization & audit engine (zero auto-sudo)."""

from __future__ import annotations

import contextlib
import os
import plistlib
import stat as stat_mod
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from dahri_core.api.app import DahriAppState
from dahri_core.errors import (
    SUBCODE_SUDO_HANDOFF_ONLY,
    PolicyDeniedError,
    ValidationDahriError,
)
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import publish_maintenance_ledger_committed
from dahri_core.maintenance.protection import PRESERVED_PLIST_PREFIXES
from dahri_core.maintenance.schemas import (
    MaintenanceExecuteRequest,
    OptimizeActionPreview,
    OptimizeActionResult,
    OptimizeExecuteResponse,
    OptimizeOutcome,
    OptimizePlanRequest,
    OptimizePlanResponse,
    StatIdentity,
    TerminalHandoff,
)
from dahri_core.steward.contracts import (
    CommandRunner,
    RealCommandRunner,
    build_clean_cli_env,
)

_MAX_PLIST_BYTES = 1_048_576
_PLUTIL_BATCH_SIZE = 512
_PLUTIL_BUDGET_SECONDS = 15.0
_SAVED_STATE_AGE_DAYS = 30
_SQLITE_MAX_BYTES = 100 * 1024 * 1024
_NOTIFICATION_MIN_BYTES = 50 * 1024 * 1024
_COREDUET_MIN_BYTES = 100 * 1024 * 1024
_COCOA_EPOCH_OFFSET = 978_307_200  # seconds between 1970-01-01 and 2001-01-01

RETIRED_OPTIMIZE_ACTIONS: frozenset[str] = frozenset(
    {
        "launch_services_rebuild",
        "dock_refresh",
        "memory_pressure_relief",
    }
)

NON_SUDO_OPTIMIZE_ACTIONS: tuple[str, ...] = (
    "broken_preferences_repair",
    "saved_state_cleanup",
    "cache_refresh",
    "idle_dmg_eject",
    "prevent_network_dsstore",
    "launch_agents_cleanup",
    "login_items_audit",
    "legacy_overrides_audit",
    "spotlight_orphan_rules_cleanup",
    "shared_file_list_repair",
    "quarantine_cleanup",
    "sqlite_vacuum",
    "notification_cleanup",
    "coreduet_cleanup",
)

SUDO_OPTIMIZE_ACTIONS: tuple[str, ...] = (
    "network_optimization",
    "network_stack_optimize",
    "disk_permissions_repair",
    "spotlight_index_optimize",
    "periodic_maintenance",
)

# Static read-only terminal handoffs for the 5 privileged tasks (zero string interpolation)
_STATIC_SUDO_HANDOFFS: dict[str, TerminalHandoff] = {
    "network_optimization": TerminalHandoff(
        action_id="network_optimization",
        title="DNS 캐시 초기화",
        reason="DNS 캐시와 mDNSResponder 재설정은 관리자 권한이 필요해요.",
        command="sudo dscacheutil -flushcache && sudo killall -HUP mDNSResponder",
        reversible_note="일시적으로 DNS 조회가 새로 수행되지만 설정이나 데이터 손실은 없어요.",
        requires_sudo=True,
    ),
    "network_stack_optimize": TerminalHandoff(
        action_id="network_stack_optimize",
        title="네트워크 라우팅·ARP 초기화",
        reason="라우팅 테이블과 ARP 캐시 초기화는 관리자 권한이 필요해요.",
        command="sudo route -n flush && sudo arp -a -d",
        reversible_note="현재 네트워크 연결이 잠시 끊겼다가 자동으로 다시 연결돼요.",
        requires_sudo=True,
    ),
    "disk_permissions_repair": TerminalHandoff(
        action_id="disk_permissions_repair",
        title="사용자 폴더 권한 복구",
        reason="홈 폴더 소유권과 기본 접근 권한 복구에는 관리자 권한이 필요해요.",
        command="sudo diskutil resetUserPermissions / $(id -u)",
        reversible_note="macOS 기본 사용자 홈 폴더 권한으로 안전하게 복원돼요.",
        requires_sudo=True,
    ),
    "spotlight_index_optimize": TerminalHandoff(
        action_id="spotlight_index_optimize",
        title="Spotlight 인덱스 재구성",
        reason="시스템 루트 볼륨의 Spotlight 검색 인덱스 재구성은 관리자 권한이 필요해요.",
        command="sudo mdutil -E /",
        reversible_note="백그라운드에서 검색 인덱스를 다시 만들며 개인 파일은 바뀌지 않아요.",
        requires_sudo=True,
    ),
    "periodic_maintenance": TerminalHandoff(
        action_id="periodic_maintenance",
        title="주기적 시스템 점검 스크립트",
        reason="시스템 일일·주간·월간 유지보수 스크립트 실행은 관리자 권한이 필요해요.",
        command="sudo periodic daily weekly monthly",
        reversible_note="표준 macOS 로그 회전과 시스템 점검 작업만 수행해요.",
        requires_sudo=True,
    ),
}


@dataclass(frozen=True)
class _OptimizeTaskSpec:
    action_id: str
    title_ko: str
    category_ko: str
    description_ko: str
    requires_sudo: bool = False
    read_only_audit: bool = False


OPTIMIZE_CATALOG: tuple[_OptimizeTaskSpec, ...] = (
    # 14 non-sudo tasks
    _OptimizeTaskSpec(
        action_id="broken_preferences_repair",
        title_ko="손상된 환경설정 복구",
        category_ko="환경설정 · 파일",
        description_ko="사용자 환경설정 파일의 문법 오류를 확인해 손상된 파일만 Finder 휴지통으로 옮겨요.",
    ),
    _OptimizeTaskSpec(
        action_id="saved_state_cleanup",
        title_ko="오래된 앱 상태 정리",
        category_ko="앱 상태 · 캐시",
        description_ko="30일 넘게 지나지 않은 최근 상태는 두고, 오래된 앱 창 상태만 Finder 휴지통으로 옮겨요.",
    ),
    _OptimizeTaskSpec(
        action_id="cache_refresh",
        title_ko="미리보기·아이콘 캐시 새로고침",
        category_ko="앱 상태 · 캐시",
        description_ko="QuickLook과 아이콘 캐시를 다시 생성할 수 있게 정리해요.",
    ),
    _OptimizeTaskSpec(
        action_id="idle_dmg_eject",
        title_ko="안 쓰는 디스크 이미지(DMG) 추출",
        category_ko="디스크 · 마운트",
        description_ko="열린 파일이 없는 안 쓰는 디스크 이미지(DMG)를 안전하게 추출해요.",
    ),
    _OptimizeTaskSpec(
        action_id="prevent_network_dsstore",
        title_ko="네트워크·USB .DS_Store 생성 억제",
        category_ko="Finder 설정",
        description_ko="네트워크 드라이브와 USB 저장소에 불필요한 .DS_Store 생성을 막아요.",
    ),
    _OptimizeTaskSpec(
        action_id="launch_agents_cleanup",
        title_ko="사용자 LaunchAgents 점검",
        category_ko="시작 항목 점검",
        description_ko="실행 파일이 사라진 사용자 LaunchAgent 설정이 있는지 읽기 전용으로 살펴봐요.",
        read_only_audit=True,
    ),
    _OptimizeTaskSpec(
        action_id="login_items_audit",
        title_ko="로그인 항목 점검",
        category_ko="시작 항목 점검",
        description_ko="로그인 시 자동 실행되는 항목 중 대상 앱이 없는 항목이 있는지 확인해요.",
        read_only_audit=True,
    ),
    _OptimizeTaskSpec(
        action_id="legacy_overrides_audit",
        title_ko="비권장 시스템 설정 점검",
        category_ko="환경설정 · 파일",
        description_ko="비권장 전역 잠자기 해제나 디스크 검증 건너뛰기 설정을 읽기 전용으로 확인해요.",
        read_only_audit=True,
    ),
    _OptimizeTaskSpec(
        action_id="spotlight_orphan_rules_cleanup",
        title_ko="지운 앱의 Spotlight 규칙 정리",
        category_ko="검색 · 인덱스",
        description_ko="삭제된 앱의 남아 있는 Spotlight 검색 규칙만 정리해요.",
    ),
    _OptimizeTaskSpec(
        action_id="shared_file_list_repair",
        title_ko="최근 항목 설정(.sfl) 복구",
        category_ko="환경설정 · 파일",
        description_ko="손상된 최근 항목(.sfl) 설정 파일을 확인해 Finder 휴지통으로 옮겨요.",
    ),
    _OptimizeTaskSpec(
        action_id="quarantine_cleanup",
        title_ko="다운로드 확인 이력 정리",
        category_ko="데이터베이스",
        description_ko="누적된 QuarantineEventsV2 데이터베이스의 오래된 다운로드 확인 이력을 정리해요.",
    ),
    _OptimizeTaskSpec(
        action_id="sqlite_vacuum",
        title_ko="앱 데이터베이스 최적화",
        category_ko="데이터베이스",
        description_ko="실행 중이지 않고 여유 공간이 큰 사용자 SQLite 데이터베이스만 압축해요.",
    ),
    _OptimizeTaskSpec(
        action_id="notification_cleanup",
        title_ko="알림 데이터베이스 정리",
        category_ko="데이터베이스",
        description_ko="50MB를 넘긴 오래된 알림 기록을 정리하고 알림 에이전트를 새로 시작해요.",
    ),
    _OptimizeTaskSpec(
        action_id="coreduet_cleanup",
        title_ko="사용 기록 데이터베이스 정리",
        category_ko="데이터베이스",
        description_ko="100MB 이상 커진 knowledgeC 데이터베이스의 90일 초과 기록만 정리해요.",
    ),
    # 5 sudo-required handoff tasks
    _OptimizeTaskSpec(
        action_id="network_optimization",
        title_ko="DNS 캐시 초기화",
        category_ko="터미널 직접 실행",
        description_ko="네트워크 DNS 캐시 초기화는 관리자 권한이 필요해 터미널 명령으로 안내해요.",
        requires_sudo=True,
    ),
    _OptimizeTaskSpec(
        action_id="network_stack_optimize",
        title_ko="네트워크 라우팅·ARP 초기화",
        category_ko="터미널 직접 실행",
        description_ko="네트워크 스택 초기화는 관리자 권한이 필요해 터미널 명령으로 안내해요.",
        requires_sudo=True,
    ),
    _OptimizeTaskSpec(
        action_id="disk_permissions_repair",
        title_ko="사용자 폴더 권한 복구",
        category_ko="터미널 직접 실행",
        description_ko="홈 폴더 권한 복구는 관리자 권한이 필요해 터미널 명령으로 안내해요.",
        requires_sudo=True,
    ),
    _OptimizeTaskSpec(
        action_id="spotlight_index_optimize",
        title_ko="Spotlight 인덱스 재구성",
        category_ko="터미널 직접 실행",
        description_ko="루트 볼륨 Spotlight 재색인은 관리자 권한이 필요해 터미널 명령으로 안내해요.",
        requires_sudo=True,
    ),
    _OptimizeTaskSpec(
        action_id="periodic_maintenance",
        title_ko="주기적 시스템 점검 스크립트",
        category_ko="터미널 직접 실행",
        description_ko="주기적 시스템 점검은 관리자 권한이 필요해 터미널 명령으로 안내해요.",
        requires_sudo=True,
    ),
)

_CATALOG_BY_ID: dict[str, _OptimizeTaskSpec] = {spec.action_id: spec for spec in OPTIMIZE_CATALOG}


def _resolve_home(home_dir: Path | None = None) -> Path:
    raw = home_dir if home_dir is not None else Path.home()
    return Path(canonicalize_firmlink_lexical(os.path.abspath(str(raw))))


def _is_preserved_plist(name: str) -> bool:
    lower = name.lower()
    return any(lower.startswith(pref.lower()) for pref in PRESERVED_PLIST_PREFIXES)


def _read_bounded_plist(plist_path: Path) -> dict[str, Any] | None:
    try:
        st = os.lstat(str(plist_path))
    except OSError:
        return None
    if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISREG(st.st_mode):
        return None
    if st.st_size <= 0 or st.st_size > _MAX_PLIST_BYTES:
        return None
    try:
        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(plist_path), open_flags)
        try:
            raw = os.read(fd, _MAX_PLIST_BYTES + 1)
        finally:
            os.close(fd)
        if len(raw) > _MAX_PLIST_BYTES:
            return None
        parsed = plistlib.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _measure_size(path: Path) -> int:
    try:
        st = os.lstat(str(path))
    except OSError:
        return 0
    if stat_mod.S_ISLNK(st.st_mode):
        return 0
    if not stat_mod.S_ISDIR(st.st_mode):
        return int(st.st_size)
    total = 0
    seen = 0
    stack: list[Path] = [path]
    while stack and seen < 2048:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    seen += 1
                    if seen > 2048:
                        break
                    try:
                        est = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat_mod.S_ISLNK(est.st_mode):
                        continue
                    if stat_mod.S_ISDIR(est.st_mode):
                        stack.append(Path(entry.path))
                    elif stat_mod.S_ISREG(est.st_mode):
                        total += int(est.st_size)
        except OSError:
            continue
    return total


def _probe_open_handles(
    state: DahriAppState,
    runner: CommandRunner,
) -> tuple[bool, frozenset[str], frozenset[str]]:
    """Return `(probe_ok, open_paths, running_commands)` combining HandleGuard & bounded `lsof`/`ps`."""
    open_paths: set[str] = set()
    running_cmds: set[str] = set()
    probe_ok = False

    if isinstance(runner, RealCommandRunner):
        try:
            hg_probe = state.handle_guard.probe(force=True)
            if hg_probe.state == "direct":
                probe_ok = True
                open_paths.update(hg_probe.open_paths)
                running_cmds.update(hg_probe.running_commands)
        except Exception:
            pass

    if not probe_ok:
        env = build_clean_cli_env()
        try:
            lsof_res = runner.run(
                ["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), "-F", "pn"],
                env=env,
                timeout_s=5.0,
                max_output_bytes=4 * 1024 * 1024,
            )
            if not lsof_res.timed_out and lsof_res.returncode in (0, 1):
                probe_ok = True
                for line in lsof_res.stdout.splitlines():
                    if line.startswith("n") and len(line) > 1:
                        p = line[1:].strip()
                        if p.startswith("/"):
                            open_paths.add(p)
        except Exception:
            probe_ok = False

        try:
            ps_res = runner.run(
                ["/bin/ps", "-ax", "-o", "comm="],
                env=env,
                timeout_s=3.0,
                max_output_bytes=1_048_576,
            )
            if not ps_res.timed_out and ps_res.returncode == 0:
                for line in ps_res.stdout.splitlines():
                    base = Path(line.strip()).name.lower()
                    if base:
                        running_cmds.add(base)
        except Exception:
            pass

    return probe_ok, frozenset(open_paths), frozenset(running_cmds)


def _is_path_held_open(
    path: Path,
    *,
    state: DahriAppState,
    probe_ok: bool,
    open_paths: frozenset[str],
    running_cmds: frozenset[str],
    app_tokens: tuple[str, ...] = (),
    check_state_guard: bool = True,
) -> bool:
    if not probe_ok:
        return True
    p_str = str(path)
    prefix = p_str.rstrip("/") + "/"
    if any(op == p_str or op.startswith(prefix) for op in open_paths):
        return True
    if (path / "SingletonLock").exists() or path.name == "SingletonLock":
        return True
    for cmd in running_cmds:
        if any(tok and tok in cmd for tok in app_tokens):
            return True
    if check_state_guard:
        try:
            hg_probe = state.handle_guard.probe(force=False)
            if hg_probe.state == "direct":
                blocked, _ = state.handle_guard.is_path_active_or_protected(path, app_tokens=app_tokens)
                if blocked:
                    return True
        except Exception:
            pass
    return False


# --- Task 1: broken_preferences_repair (plutil -lint batch + binary-split) ---


def _plutil_lint_batch(runner: CommandRunner, paths: Sequence[Path]) -> tuple[bool, bool]:
    """Return `(all_valid, timed_out)` for `/usr/bin/plutil -lint`."""
    if not paths:
        return True, False
    try:
        res = runner.run(
            ["/usr/bin/plutil", "-lint", *[str(p) for p in paths]],
            env=build_clean_cli_env(),
            timeout_s=5.0,
            max_output_bytes=1_048_576,
        )
    except Exception:
        return False, True
    if res.timed_out:
        return False, True
    return res.returncode == 0, False


def _binary_split_corrupt_plists(
    runner: CommandRunner,
    batch: Sequence[Path],
    *,
    deadline: float,
) -> tuple[list[Path], bool]:
    """Isolate corrupt plist leaves via binary splitting. Returns `(corrupt_paths, partial)`."""
    if not batch:
        return [], False
    if time.monotonic() >= deadline:
        return [], True
    valid, timed_out = _plutil_lint_batch(runner, batch)
    if timed_out:
        return [], True
    if valid:
        return [], False
    if len(batch) == 1:
        return [batch[0]], False
    mid = len(batch) // 2
    left_corrupt, left_partial = _binary_split_corrupt_plists(runner, batch[:mid], deadline=deadline)
    if left_partial:
        return left_corrupt, True
    right_corrupt, right_partial = _binary_split_corrupt_plists(runner, batch[mid:], deadline=deadline)
    return left_corrupt + right_corrupt, right_partial


def _inspect_broken_preferences(
    home: Path,
    runner: CommandRunner,
) -> tuple[OptimizeOutcome, list[Path], bool, str]:
    prefs_dir = home / "Library" / "Preferences"
    if not prefs_dir.is_dir():
        return "unchanged", [], False, "확인할 사용자 환경설정 파일이 없어요."

    validator = PathValidator(home_dir=home)
    candidates: list[Path] = []
    try:
        with os.scandir(prefs_dir) as it:
            for entry in it:
                if not entry.name.lower().endswith(".plist"):
                    continue
                if _is_preserved_plist(entry.name):
                    continue
                p = Path(entry.path)
                try:
                    valid_p = validator.validate_path(p, scope="optimize_plist", allow_dirs=False)
                except (PolicyDeniedError, ValidationDahriError):
                    continue
                # Skip unreadable files (do not classify unreadable as corrupt)
                if not os.access(str(valid_p), os.R_OK):
                    continue
                candidates.append(valid_p)
    except OSError:
        return "unavailable", [], True, "환경설정 폴더를 읽을 수 없어요."

    if not candidates:
        return "unchanged", [], False, "손상된 사용자 환경설정 파일이 없어요."

    candidates.sort()
    deadline = time.monotonic() + _PLUTIL_BUDGET_SECONDS
    corrupt_all: list[Path] = []
    partial = False
    for i in range(0, len(candidates), _PLUTIL_BATCH_SIZE):
        chunk = candidates[i : i + _PLUTIL_BATCH_SIZE]
        corrupt_chunk, chunk_partial = _binary_split_corrupt_plists(runner, chunk, deadline=deadline)
        corrupt_all.extend(corrupt_chunk)
        if chunk_partial:
            partial = True
            break

    if partial:
        return "failed", corrupt_all, True, "환경설정 파일 검사가 오래 걸려 안전하게 중단했어요."
    if corrupt_all:
        return "attention", corrupt_all, False, f"손상된 환경설정 파일 {len(corrupt_all)}개를 찾았어요."
    return "unchanged", [], False, "모든 사용자 환경설정 파일이 정상이에요."


# --- Task 2: saved_state_cleanup (>30d) ---


def _find_stale_saved_states(home: Path, *, now_utc: datetime) -> list[Path]:
    saved_dir = home / "Library" / "Saved Application State"
    if not saved_dir.is_dir():
        return []
    validator = PathValidator(home_dir=home)
    cutoff_ts = (now_utc - timedelta(days=_SAVED_STATE_AGE_DAYS)).timestamp()
    stale: list[Path] = []
    try:
        with os.scandir(saved_dir) as it:
            for entry in it:
                if not entry.name.lower().endswith(".savedstate"):
                    continue
                p = Path(entry.path)
                try:
                    valid_p = validator.validate_path(p, scope="cache", allow_dirs=True)
                    st = os.lstat(str(valid_p))
                except (PolicyDeniedError, ValidationDahriError, OSError):
                    continue
                if st.st_mtime < cutoff_ts:
                    stale.append(valid_p)
    except OSError:
        return []
    stale.sort()
    return stale


# --- Task 3: cache_refresh ---


def _find_quicklook_icon_caches(home: Path) -> list[Path]:
    caches_dir = home / "Library" / "Caches"
    validator = PathValidator(home_dir=home)
    targets: list[Path] = []
    for name in (
        "com.apple.QuickLook.thumbnailcache",
        "com.apple.iconservices.store",
        "com.apple.iconservices",
    ):
        cand = caches_dir / name
        if not os.path.lexists(str(cand)):
            continue
        try:
            targets.append(validator.validate_path(cand, scope="cache", allow_dirs=True))
        except (PolicyDeniedError, ValidationDahriError):
            continue
    return targets


# --- Task 4: idle_dmg_eject ---

_DMG_EXTENSIONS: tuple[str, ...] = (
    ".dmg",
    ".iso",
    ".img",
    ".cdr",
    ".sparseimage",
    ".sparsebundle",
)


def _is_system_managed_mount(mount_point: str, image_path: str) -> bool:
    lower_mp = mount_point.lower()
    lower_img = image_path.lower()
    return (
        lower_mp.startswith("/system/")
        or lower_mp.startswith("/library/apple/")
        or "cryptexd" in lower_img
        or "coresimulator/volumes" in lower_mp
    )


def _find_idle_dmg_mounts(
    state: DahriAppState,
    runner: CommandRunner,
) -> tuple[OptimizeOutcome, list[str], str]:
    try:
        res = runner.run(
            ["/usr/bin/hdiutil", "info", "-plist"],
            env=build_clean_cli_env(),
            timeout_s=8.0,
            max_output_bytes=2 * 1024 * 1024,
        )
    except Exception:
        return "unavailable", [], "디스크 이미지 마운트 정보를 조회할 수 없어요."
    if res.timed_out or res.returncode != 0 or not res.stdout.strip():
        return "unavailable", [], "디스크 이미지 마운트 정보를 가져오지 못했어요."

    try:
        data = plistlib.loads(res.stdout.encode("utf-8"))
    except Exception:
        return "failed", [], "디스크 이미지 정보를 해석할 수 없어요."

    images = data.get("images", []) if isinstance(data, dict) else []
    if not isinstance(images, list) or not images:
        return "unchanged", [], "마운트된 안 쓰는 디스크 이미지가 없어요."

    probe_ok, open_paths, running_cmds = _probe_open_handles(state, runner)
    idle_mounts: list[str] = []
    saw_busy_candidate = False

    for img in images:
        if not isinstance(img, dict):
            continue
        image_path = str(img.get("image-path", "") or "")
        if not image_path.lower().endswith(_DMG_EXTENSIONS):
            continue
        entities = img.get("system-entities", [])
        if not isinstance(entities, list):
            continue
        for ent in entities:
            if not isinstance(ent, dict):
                continue
            mp = ent.get("mount-point")
            if not isinstance(mp, str) or not mp.startswith("/Volumes/"):
                continue
            if _is_system_managed_mount(mp, image_path):
                continue
            if _is_path_held_open(
                Path(mp),
                state=state,
                probe_ok=probe_ok,
                open_paths=open_paths,
                running_cmds=running_cmds,
                check_state_guard=isinstance(runner, RealCommandRunner),
            ):
                saw_busy_candidate = True
                continue
            idle_mounts.append(mp)

    if idle_mounts:
        return "attention", idle_mounts, f"안 쓰는 디스크 이미지 {len(idle_mounts)}개를 추출할 수 있어요."
    if saw_busy_candidate:
        return "skipped", [], "열린 파일이 있어 디스크 이미지 추출을 건너뛰어요."
    return "unchanged", [], "추출할 안 쓰는 디스크 이미지가 없어요."


# --- Task 5: prevent_network_dsstore ---


def _inspect_dsstore_defaults(runner: CommandRunner) -> tuple[bool, bool]:
    """Return `(network_unset, usb_unset)`."""
    env = build_clean_cli_env()
    unset: list[bool] = []
    for key in ("DSDontWriteNetworkStores", "DSDontWriteUSBStores"):
        try:
            res = runner.run(
                ["/usr/bin/defaults", "read", "com.apple.desktopservices", key],
                env=env,
                timeout_s=3.0,
                max_output_bytes=16_384,
            )
            is_enabled = res.returncode == 0 and res.stdout.strip().lower() in ("1", "true", "yes")
            unset.append(not is_enabled)
        except Exception:
            unset.append(True)
    return unset[0], unset[1]


# --- Task 6: launch_agents_cleanup (read-only audit) ---


def _audit_launch_agents(home: Path) -> tuple[OptimizeOutcome, list[str], str]:
    agents_dir = home / "Library" / "LaunchAgents"
    if not agents_dir.exists():
        return "unchanged", [], "사용자 LaunchAgents 폴더가 없어요."
    try:
        with os.scandir(agents_dir) as it:
            entries = list(it)
    except OSError:
        return "unavailable", [], "사용자 LaunchAgents 폴더를 읽을 수 없어요."

    broken: list[str] = []
    for entry in entries:
        if not entry.name.lower().endswith(".plist"):
            continue
        p = Path(entry.path)
        plist = _read_bounded_plist(p)
        if plist is None:
            continue
        if plist.get("Disabled") is True:
            continue
        prog = plist.get("Program")
        if not isinstance(prog, str):
            prog_args = plist.get("ProgramArguments")
            if isinstance(prog_args, list) and prog_args and isinstance(prog_args[0], str):
                prog = prog_args[0]
        if isinstance(prog, str) and prog.startswith("/"):
            # Do not flag unmounted external `/Volumes/<vol>/...` paths
            if prog.startswith("/Volumes/"):
                parts = Path(prog).parts
                if len(parts) >= 3 and not (Path("/Volumes") / parts[2]).exists():
                    continue
            if not os.path.lexists(prog):
                broken.append(str(p))

    if broken:
        return "attention", broken, f"실행 파일이 없는 LaunchAgent {len(broken)}개를 확인해 보세요."
    return "unchanged", [], "모든 사용자 LaunchAgent가 정상 경로를 가리키고 있어요."


# --- Task 7: login_items_audit (read-only audit) ---


def _audit_login_items(home: Path) -> tuple[OptimizeOutcome, list[str], str]:
    login_plist = home / "Library" / "Preferences" / "com.apple.loginitems.plist"
    if not login_plist.exists():
        return "unchanged", [], "추가로 확인할 로그인 항목 설정이 없어요."
    plist = _read_bounded_plist(login_plist)
    if plist is None:
        return "unavailable", [], "로그인 항목 설정을 읽을 수 없어요."

    broken: list[str] = []
    session_items = plist.get("SessionItems")
    if isinstance(session_items, dict):
        custom = session_items.get("CustomListItems", [])
        if isinstance(custom, list):
            for item in custom:
                if not isinstance(item, dict):
                    continue
                alias_path = item.get("Path") or item.get("URL")
                if isinstance(alias_path, str) and alias_path.startswith("/") and not os.path.lexists(alias_path):
                    broken.append(alias_path)
    if broken:
        return "attention", broken, f"대상 앱을 찾을 수 없는 로그인 항목 {len(broken)}개를 확인해 보세요."
    return "unchanged", [], "로그인 항목이 모두 정상이에요."


# --- Task 8: legacy_overrides_audit (read-only audit) ---


def _audit_legacy_overrides(runner: CommandRunner) -> tuple[OptimizeOutcome, list[str], str]:
    env = build_clean_cli_env()
    found: list[str] = []
    checks = (
        (["/usr/bin/defaults", "read", "-g", "NSAppSleepDisabled"], "NSAppSleepDisabled"),
        (["/usr/bin/defaults", "read", "com.apple.frameworks.diskimages", "skip-verify"], "diskimages.skip-verify"),
        (
            ["/usr/bin/defaults", "read", "com.apple.frameworks.diskimages", "skip-verify-locked"],
            "diskimages.skip-verify-locked",
        ),
        (
            ["/usr/bin/defaults", "read", "com.apple.frameworks.diskimages", "skip-verify-remote"],
            "diskimages.skip-verify-remote",
        ),
    )
    for argv, label in checks:
        try:
            res = runner.run(argv, env=env, timeout_s=3.0, max_output_bytes=16_384)
        except Exception:
            continue
        if res.returncode == 0 and res.stdout.strip().lower() in ("1", "true", "yes"):
            found.append(label)

    if found:
        return "attention", found, f"비권장 시스템 설정 {len(found)}건이 켜져 있어요."
    return "unchanged", [], "비권장 시스템 설정이 없어요."


# --- Task 9: spotlight_orphan_rules_cleanup ---


def _collect_installed_bundle_ids(home: Path) -> set[str]:
    bids: set[str] = set()
    for root in (Path("/Applications"), home / "Applications"):
        if not root.is_dir():
            continue
        try:
            with os.scandir(root) as it:
                for entry in it:
                    if not entry.name.lower().endswith(".app") or entry.is_symlink():
                        continue
                    plist = _read_bounded_plist(Path(entry.path) / "Contents" / "Info.plist")
                    if plist and isinstance(plist.get("CFBundleIdentifier"), str):
                        bids.add(plist["CFBundleIdentifier"].strip().lower())
        except OSError:
            continue
    return bids


def _inspect_spotlight_orphan_rules(home: Path) -> tuple[list[str], list[str], bytes | None]:
    plist_path = home / "Library" / "Preferences" / "com.apple.Spotlight.plist"
    if not plist_path.is_file() or plist_path.is_symlink():
        return [], [], None
    try:
        raw = plist_path.read_bytes()
        if len(raw) > _MAX_PLIST_BYTES:
            return [], [], None
        parsed = plistlib.loads(raw)
    except Exception:
        return [], [], None
    rules = parsed.get("EnabledPreferenceRules") if isinstance(parsed, dict) else None
    if not isinstance(rules, list):
        return [], [], raw

    installed_bids = _collect_installed_bundle_ids(home)
    keep: list[str] = []
    orphans: list[str] = []
    for rule in rules:
        if not isinstance(rule, str):
            continue
        if (
            rule.startswith("System.")
            or rule.lower().startswith("com.apple.")
            or (rule and rule[0].isupper())
            or rule.lower() in installed_bids
        ):
            keep.append(rule)
        else:
            orphans.append(rule)
    return keep, orphans, raw


# --- Task 10: shared_file_list_repair ---


def _inspect_shared_file_lists(
    home: Path,
    runner: CommandRunner,
) -> tuple[OptimizeOutcome, list[Path], str]:
    sfl_dir = home / "Library" / "Application Support" / "com.apple.sharedfilelist"
    if not sfl_dir.exists():
        return "unchanged", [], "최근 항목 설정(.sfl) 폴더가 없어요."
    try:
        with os.scandir(sfl_dir) as it:
            entries = list(it)
    except PermissionError:
        return "unavailable", [], "최근 항목 설정(.sfl) 폴더에 접근할 권한이 없어요."
    except OSError:
        return "unavailable", [], "최근 항목 설정(.sfl) 폴더를 읽을 수 없어요."

    validator = PathValidator(home_dir=home)
    corrupt: list[Path] = []
    for entry in entries:
        if entry.name == "ApplicationRecentDocuments":
            continue
        if not entry.name.lower().endswith((".sfl2", ".sfl3", ".sfl4")):
            continue
        p = Path(entry.path)
        try:
            valid_p = validator.validate_path(p, scope="uninstall", allow_dirs=False)
        except (PolicyDeniedError, ValidationDahriError):
            continue
        valid, timed_out = _plutil_lint_batch(runner, [valid_p])
        if timed_out:
            return "failed", corrupt, "최근 항목 설정(.sfl) 검사가 오래 걸려 멈췄어요."
        if not valid:
            corrupt.append(valid_p)

    if corrupt:
        return "attention", corrupt, f"손상된 최근 항목 설정(.sfl) {len(corrupt)}개를 찾았어요."
    return "unchanged", [], "최근 항목 설정(.sfl)이 모두 정상이에요."


# --- Task 11: quarantine_cleanup ---


def _inspect_quarantine_db(
    home: Path,
    runner: CommandRunner,
) -> tuple[OptimizeOutcome, Path | None, int, str]:
    db_path = home / "Library" / "Preferences" / "com.apple.LaunchServices.QuarantineEventsV2"
    if not db_path.is_file() or db_path.is_symlink():
        return "unchanged", None, 0, "다운로드 확인 이력 데이터베이스가 없어요."
    try:
        res = runner.run(
            ["/usr/bin/sqlite3", str(db_path), "SELECT COUNT(*) FROM LSQuarantineEvent;"],
            env=build_clean_cli_env(),
            timeout_s=5.0,
            max_output_bytes=65_536,
        )
    except Exception:
        return "unavailable", db_path, 0, "sqlite3 도구를 실행할 수 없어요."
    if res.timed_out or res.returncode != 0:
        if "locked" in res.stderr.lower() or "busy" in res.stderr.lower():
            return "skipped", db_path, 0, "다운로드 확인 이력 데이터베이스가 사용 중이라 건너뛰어요."
        return "unavailable", db_path, 0, "다운로드 확인 이력 데이터베이스를 조회할 수 없어요."
    try:
        count = int(res.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return "unchanged", db_path, 0, "정리할 다운로드 확인 이력이 없어요."
    if count > 0:
        return "attention", db_path, count, f"다운로드 확인 이력 {count}건이 남아 있어요."
    return "unchanged", db_path, 0, "정리할 다운로드 확인 이력이 없어요."


# --- Task 12: sqlite_vacuum ---


def _discover_sqlite_targets(home: Path) -> list[Path]:
    targets: list[Path] = []
    for rel in (
        Path("Library/Safari/History.db"),
        Path("Library/Safari/TopSites.db"),
        Path("Library/Messages/chat.db"),
    ):
        cand = home / rel
        if cand.is_file() and not cand.is_symlink():
            targets.append(cand)
    mail_dir = home / "Library" / "Mail"
    if mail_dir.is_dir():
        for env_idx in sorted(mail_dir.glob("V*/MailData/Envelope Index*")):
            if (
                env_idx.is_file()
                and not env_idx.is_symlink()
                and not env_idx.name.endswith(("-wal", "-shm", "-journal"))
            ):
                targets.append(env_idx)
    return targets


def _inspect_sqlite_vacuum(
    state: DahriAppState,
    home: Path,
    runner: CommandRunner,
) -> tuple[OptimizeOutcome, list[Path], str]:
    targets = _discover_sqlite_targets(home)
    if not targets:
        return "unchanged", [], "최적화가 필요한 데이터베이스가 없어요."

    probe_ok, open_paths, running_cmds = _probe_open_handles(state, runner)
    if not probe_ok:
        return "skipped", [], "열린 파일 상태를 확인할 수 없어 데이터베이스 최적화를 건너뛰어요."

    for app_cmd in ("mail", "safari", "messages"):
        if any(app_cmd in cmd for cmd in running_cmds):
            return "skipped", [], "Mail·Safari·메시지 앱이 실행 중이라 데이터베이스 최적화를 건너뛰어요."

    eligible: list[Path] = []
    saw_locked_or_open = False
    for db_path in targets:
        try:
            st = os.lstat(str(db_path))
        except OSError:
            continue
        if st.st_size > _SQLITE_MAX_BYTES or st.st_size <= 0:
            continue
        sidecars = (
            db_path,
            Path(f"{db_path}-wal"),
            Path(f"{db_path}-shm"),
            Path(f"{db_path}-journal"),
        )
        if any(
            _is_path_held_open(
                sc,
                state=state,
                probe_ok=probe_ok,
                open_paths=open_paths,
                running_cmds=running_cmds,
                check_state_guard=isinstance(runner, RealCommandRunner),
            )
            for sc in sidecars
        ):
            saw_locked_or_open = True
            continue

        try:
            res = runner.run(
                [
                    "/usr/bin/sqlite3",
                    str(db_path),
                    "PRAGMA page_count; PRAGMA freelist_count; PRAGMA integrity_check;",
                ],
                env=build_clean_cli_env(),
                timeout_s=5.0,
                max_output_bytes=65_536,
            )
        except Exception:
            continue
        if res.timed_out or res.returncode != 0:
            if "locked" in res.stderr.lower() or "busy" in res.stderr.lower():
                saw_locked_or_open = True
            continue
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        if len(lines) >= 3:
            try:
                page_count = int(lines[0])
                freelist_count = int(lines[1])
            except ValueError:
                continue
            integrity = lines[2].lower()
            if integrity == "ok" and page_count > 0 and (freelist_count / page_count) >= 0.05:
                eligible.append(db_path)

    if eligible:
        return "attention", eligible, f"여유 공간 회수가 가능한 데이터베이스 {len(eligible)}개를 찾았어요."
    if saw_locked_or_open:
        return "skipped", [], "열려 있거나 잠긴 데이터베이스가 있어 안전하게 건너뛰어요."
    return "unchanged", [], "모든 데이터베이스가 이미 최적 상태예요."


# --- Task 13: notification_cleanup ---


def _resolve_notification_db(home: Path) -> Path | None:
    sequoia = home / "Library" / "Group Containers" / "group.com.apple.usernoted" / "db2" / "db"
    if sequoia.is_file() and not sequoia.is_symlink():
        return sequoia
    darwin_user_dir = os.environ.get("DARWIN_USER_DIR", "").strip()
    if darwin_user_dir:
        legacy = Path(darwin_user_dir) / "com.apple.notificationcenter" / "db2" / "db"
        if legacy.is_file() and not legacy.is_symlink():
            return legacy
    return None


# --- Task 14: coreduet_cleanup ---


def _coreduet_total_size(home: Path) -> tuple[Path | None, int]:
    db_path = home / "Library" / "Application Support" / "Knowledge" / "knowledgeC.db"
    if not db_path.is_file() or db_path.is_symlink():
        return None, 0
    total = 0
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db_path}{suffix}")
        try:
            st = os.lstat(str(p))
            if not stat_mod.S_ISLNK(st.st_mode) and stat_mod.S_ISREG(st.st_mode):
                total += int(st.st_size)
        except OSError:
            continue
    return db_path, total


def _make_preview(
    spec: _OptimizeTaskSpec,
    *,
    outcome: OptimizeOutcome,
    finding_count: int = 0,
    finding_summary_ko: str = "",
    target_paths: Sequence[str] = (),
    selected_by_default: bool = True,
) -> OptimizeActionPreview:
    if spec.requires_sudo:
        return OptimizeActionPreview(
            action_id=spec.action_id,
            title_ko=spec.title_ko,
            category_ko=spec.category_ko,
            description_ko=spec.description_ko,
            requires_sudo=True,
            outcome="skipped",
            finding_count=0,
            finding_summary_ko="터미널에서 직접 실행해 주세요.",
            target_paths=[],
            selectable=False,
            selected_by_default=False,
            terminal_handoff=_STATIC_SUDO_HANDOFFS[spec.action_id],
        )
    return OptimizeActionPreview(
        action_id=spec.action_id,
        title_ko=spec.title_ko,
        category_ko=spec.category_ko,
        description_ko=spec.description_ko,
        requires_sudo=False,
        outcome=outcome,
        finding_count=finding_count,
        finding_summary_ko=finding_summary_ko,
        target_paths=list(target_paths),
        selectable=True,
        selected_by_default=selected_by_default,
        terminal_handoff=None,
    )


def _validate_requested_action_ids(action_ids: Sequence[str] | None) -> list[_OptimizeTaskSpec]:
    if action_ids is None:
        return list(OPTIMIZE_CATALOG)
    specs: list[_OptimizeTaskSpec] = []
    seen: set[str] = set()
    for aid in action_ids:
        if aid in RETIRED_OPTIMIZE_ACTIONS:
            raise ValidationDahriError(
                f"안전상 지원 종료된 최적화 항목이에요: {aid}",
                param="action_ids",
            )
        spec = _CATALOG_BY_ID.get(aid)
        if spec is None:
            raise ValidationDahriError(
                f"알 수 없는 최적화 항목이에요: {aid}",
                param="action_ids",
            )
        if aid not in seen:
            seen.add(aid)
            specs.append(spec)
    return specs


def plan_system_optimize(
    state: DahriAppState,
    req: OptimizePlanRequest,
    *,
    home_dir: Path | None = None,
    runner: CommandRunner | None = None,
) -> OptimizePlanResponse:
    """Inspect the 19-task catalog read-only and partition 14 non-sudo vs 5 static sudo handoffs."""
    home = _resolve_home(home_dir)
    cmd_runner = runner or RealCommandRunner()
    now_utc = datetime.now(UTC)
    specs = _validate_requested_action_ids(req.action_ids)

    executable_actions: list[OptimizeActionPreview] = []
    handoff_actions: list[OptimizeActionPreview] = []
    target_paths_all: list[str] = []
    plan_payload: dict[str, Any] = {"actions": {}, "plist_stats": {}, "saved_state_stats": {}, "cache_stats": {}, "sfl_stats": {}}

    for spec in specs:
        aid = spec.action_id
        if spec.requires_sudo:
            handoff_actions.append(_make_preview(spec, outcome="skipped"))
            continue

        if aid == "broken_preferences_repair":
            outcome, paths, _, summary = _inspect_broken_preferences(home, cmd_runner)
            path_strs = [str(p) for p in paths]
            for p in paths:
                with contextlib.suppress(OSError):
                    plan_payload["plist_stats"][str(p)] = capture_stat_identity(p).model_dump()
            target_paths_all.extend(path_strs)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(path_strs),
                    finding_summary_ko=summary,
                    target_paths=path_strs,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "saved_state_cleanup":
            stale = _find_stale_saved_states(home, now_utc=now_utc)
            path_strs = [str(p) for p in stale]
            for p in stale:
                with contextlib.suppress(OSError):
                    plan_payload["saved_state_stats"][str(p)] = capture_stat_identity(p).model_dump()
            target_paths_all.extend(path_strs)
            outcome = "attention" if stale else "unchanged"
            summary = f"30일이 지난 앱 상태 폴더 {len(stale)}개를 정리할 수 있어요." if stale else "30일이 지난 앱 상태 폴더가 없어요."
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(stale),
                    finding_summary_ko=summary,
                    target_paths=path_strs,
                    selected_by_default=bool(stale),
                )
            )
        elif aid == "cache_refresh":
            caches = _find_quicklook_icon_caches(home)
            path_strs = [str(p) for p in caches]
            for p in caches:
                with contextlib.suppress(OSError):
                    plan_payload["cache_stats"][str(p)] = capture_stat_identity(p).model_dump()
            target_paths_all.extend(path_strs)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome="attention" if caches else "unchanged",
                    finding_count=len(caches),
                    finding_summary_ko=(
                        f"미리보기·아이콘 캐시 {len(caches)}개를 새로고침할 수 있어요."
                        if caches
                        else "QuickLook 캐시 새로고침만 실행할 수 있어요."
                    ),
                    target_paths=path_strs,
                    selected_by_default=bool(caches),
                )
            )
        elif aid == "idle_dmg_eject":
            outcome, mounts, summary = _find_idle_dmg_mounts(state, cmd_runner)
            target_paths_all.extend(mounts)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(mounts),
                    finding_summary_ko=summary,
                    target_paths=mounts,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "prevent_network_dsstore":
            net_unset, usb_unset = _inspect_dsstore_defaults(cmd_runner)
            count = int(net_unset) + int(usb_unset)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome="attention" if count > 0 else "unchanged",
                    finding_count=count,
                    finding_summary_ko=(
                        ".DS_Store 생성 억제 설정을 켤 수 있어요."
                        if count > 0
                        else "네트워크·USB .DS_Store 생성 억제가 이미 켜져 있어요."
                    ),
                    selected_by_default=(count > 0),
                )
            )
        elif aid == "launch_agents_cleanup":
            outcome, broken, summary = _audit_launch_agents(home)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(broken),
                    finding_summary_ko=summary,
                    target_paths=broken,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "login_items_audit":
            outcome, broken, summary = _audit_login_items(home)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(broken),
                    finding_summary_ko=summary,
                    target_paths=broken,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "legacy_overrides_audit":
            outcome, found, summary = _audit_legacy_overrides(cmd_runner)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(found),
                    finding_summary_ko=summary,
                    target_paths=found,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "spotlight_orphan_rules_cleanup":
            _, orphans, _ = _inspect_spotlight_orphan_rules(home)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome="attention" if orphans else "unchanged",
                    finding_count=len(orphans),
                    finding_summary_ko=(
                        f"설치되지 않은 앱의 Spotlight 규칙 {len(orphans)}개를 정리할 수 있어요."
                        if orphans
                        else "정리할 지운 앱의 Spotlight 규칙이 없어요."
                    ),
                    target_paths=orphans,
                    selected_by_default=bool(orphans),
                )
            )
        elif aid == "shared_file_list_repair":
            outcome, corrupt, summary = _inspect_shared_file_lists(home, cmd_runner)
            path_strs = [str(p) for p in corrupt]
            for p in corrupt:
                with contextlib.suppress(OSError):
                    plan_payload["sfl_stats"][str(p)] = capture_stat_identity(p).model_dump()
            target_paths_all.extend(path_strs)
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(corrupt),
                    finding_summary_ko=summary,
                    target_paths=path_strs,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "quarantine_cleanup":
            outcome, db_path, count, summary = _inspect_quarantine_db(home, cmd_runner)
            tpaths = [str(db_path)] if db_path and outcome == "attention" else []
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=count,
                    finding_summary_ko=summary,
                    target_paths=tpaths,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "sqlite_vacuum":
            outcome, dbs, summary = _inspect_sqlite_vacuum(state, home, cmd_runner)
            path_strs = [str(p) for p in dbs]
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=len(dbs),
                    finding_summary_ko=summary,
                    target_paths=path_strs,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "notification_cleanup":
            notif_db = _resolve_notification_db(home)
            if notif_db is None:
                outcome, ncount, summary, tpaths = "unavailable", 0, "알림 데이터베이스 경로를 찾을 수 없어요.", []
            else:
                sz = _measure_size(notif_db)
                if sz >= _NOTIFICATION_MIN_BYTES:
                    outcome, ncount, summary, tpaths = (
                        "attention",
                        1,
                        "50MB를 넘긴 오래된 알림 기록을 정리할 수 있어요.",
                        [str(notif_db)],
                    )
                else:
                    outcome, ncount, summary, tpaths = (
                        "unchanged",
                        0,
                        "알림 데이터베이스 크기가 정상 범위예요.",
                        [],
                    )
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=ncount,
                    finding_summary_ko=summary,
                    target_paths=tpaths,
                    selected_by_default=(outcome == "attention"),
                )
            )
        elif aid == "coreduet_cleanup":
            cd_db, total_sz = _coreduet_total_size(home)
            if cd_db is None:
                outcome, ccount, summary, tpaths = "unavailable", 0, "사용 기록 데이터베이스를 찾을 수 없어요.", []
            elif total_sz >= _COREDUET_MIN_BYTES:
                outcome, ccount, summary, tpaths = (
                    "attention",
                    1,
                    "100MB를 넘긴 오래된 사용 기록을 정리할 수 있어요.",
                    [str(cd_db)],
                )
            else:
                outcome, ccount, summary, tpaths = (
                    "unchanged",
                    0,
                    "사용 기록 데이터베이스 크기가 정상 범위예요.",
                    [],
                )
            executable_actions.append(
                _make_preview(
                    spec,
                    outcome=outcome,
                    finding_count=ccount,
                    finding_summary_ko=summary,
                    target_paths=tpaths,
                    selected_by_default=(outcome == "attention"),
                )
            )

        plan_payload["actions"][aid] = {"allowed": True}

    plan_id, grant = state.maintenance_plans.create_plan(
        domain="optimize",
        scan_status="complete",
        target_paths=target_paths_all,
        payload=plan_payload,
        total_bytes=0,
    )

    return OptimizePlanResponse(
        plan_id=plan_id,
        executable_actions=executable_actions,
        handoff_actions=handoff_actions,
        approval_grant=grant,
        generated_at=now_utc,
    )


def _trash_with_stat(
    state: DahriAppState,
    *,
    path: Path,
    validator: PathValidator,
    scope: str,
    allow_directories: bool,
    planned_stats: dict[str, Any],
) -> tuple[Path, int]:
    validated = validator.validate_path(path, scope=scope, allow_dirs=allow_directories)  # type: ignore[arg-type]
    raw_stat = planned_stats.get(str(validated))
    if raw_stat is not None:
        actual = verify_stat_identity(validated, StatIdentity.model_validate(raw_stat))
    else:
        actual = capture_stat_identity(validated)
    size_b = _measure_size(validated)
    trashed = state.platform.trash_path(
        validated,
        expected_dev=actual.dev,
        expected_ino=actual.ino,
        expected_mtime_ns=actual.mtime_ns,
        allow_directories=allow_directories,
        allow_bundles=False,
    )
    return trashed, size_b


def execute_system_optimize(
    state: DahriAppState,
    req: MaintenanceExecuteRequest,
    *,
    home_dir: Path | None = None,
    runner: CommandRunner | None = None,
) -> OptimizeExecuteResponse:
    """Execute selected non-sudo optimization tasks; reject any sudo handoff task."""
    home = _resolve_home(home_dir)
    validator = PathValidator(home_dir=home)
    cmd_runner = runner or RealCommandRunner()

    claimed = state.maintenance_plans.claim_approval_token(
        plan_id=req.plan_id,
        domain="optimize",
        approval_token=req.approval_token,
    )
    payload = claimed["payload"]

    # Validate selected IDs strictly BEFORE running anything
    selected_ids: list[str] = []
    seen_ids: set[str] = set()
    for aid in req.selected_item_ids:
        if aid in RETIRED_OPTIMIZE_ACTIONS:
            raise ValidationDahriError(
                f"지원 종료된 최적화 항목은 실행할 수 없어요: {aid}",
                param="selected_item_ids",
            )
        if aid in SUDO_OPTIMIZE_ACTIONS:
            raise PolicyDeniedError(
                "관리자 권한이 필요한 작업은 앱에서 자동 실행하지 않아요. 터미널에서 직접 실행해 주세요.",
                param="selected_item_ids",
                details={"subcode": SUBCODE_SUDO_HANDOFF_ONLY},
            )
        if aid not in _CATALOG_BY_ID:
            raise ValidationDahriError(
                f"알 수 없는 최적화 항목이에요: {aid}",
                param="selected_item_ids",
            )
        if aid not in seen_ids:
            seen_ids.add(aid)
            selected_ids.append(aid)

    now_utc = datetime.now(UTC)
    results: list[OptimizeActionResult] = []
    audit_ids: list[str] = []

    for aid in selected_ids:
        spec = _CATALOG_BY_ID[aid]
        outcome: OptimizeOutcome = "unchanged"
        bytes_reclaimed = 0
        affected_paths: list[str] = []
        detail_ko = ""
        error_code: str | None = None

        if aid == "broken_preferences_repair":
            inspect_outcome, corrupt_paths, partial, summary = _inspect_broken_preferences(home, cmd_runner)
            if partial or inspect_outcome in ("failed", "unavailable"):
                outcome = inspect_outcome
                detail_ko = summary
            elif not corrupt_paths:
                outcome = "unchanged"
                detail_ko = "손상된 환경설정 파일이 없어 그대로 두었어요."
            else:
                plist_stats = payload.get("plist_stats", {})
                repaired = 0
                for p in corrupt_paths:
                    if _is_preserved_plist(p.name):
                        continue
                    try:
                        _, sz = _trash_with_stat(
                            state,
                            path=p,
                            validator=validator,
                            scope="optimize_plist",
                            allow_directories=False,
                            planned_stats=plist_stats,
                        )
                        bytes_reclaimed += sz
                        affected_paths.append(str(p))
                        repaired += 1
                    except Exception:
                        outcome = "failed"
                        error_code = "E_POLICY_DENIED"
                if outcome != "failed":
                    outcome = "applied" if repaired > 0 else "unchanged"
                    detail_ko = f"손상된 사용자 환경설정 파일 {repaired}개를 Finder 휴지통으로 옮겼어요."
                else:
                    detail_ko = "일부 환경설정 파일을 정리하는 중 문제가 생겼어요."

        elif aid == "saved_state_cleanup":
            stale = _find_stale_saved_states(home, now_utc=now_utc)
            if not stale:
                outcome = "unchanged"
                detail_ko = "30일이 지난 앱 상태 폴더가 없어요."
            else:
                saved_stats = payload.get("saved_state_stats", {})
                probe_ok, open_paths, running_cmds = _probe_open_handles(state, cmd_runner)
                cleaned = 0
                skipped_any = False
                for p in stale:
                    if _is_path_held_open(
                        p,
                        state=state,
                        probe_ok=probe_ok,
                        open_paths=open_paths,
                        running_cmds=running_cmds,
                        check_state_guard=isinstance(cmd_runner, RealCommandRunner),
                    ):
                        skipped_any = True
                        continue
                    try:
                        _, sz = _trash_with_stat(
                            state,
                            path=p,
                            validator=validator,
                            scope="cache",
                            allow_directories=True,
                            planned_stats=saved_stats,
                        )
                        bytes_reclaimed += sz
                        affected_paths.append(str(p))
                        cleaned += 1
                    except Exception:
                        outcome = "failed"
                if outcome != "failed":
                    if cleaned > 0:
                        outcome = "applied"
                        detail_ko = f"30일이 지난 앱 상태 {cleaned}개를 Finder 휴지통으로 옮겼어요."
                    elif skipped_any:
                        outcome = "skipped"
                        detail_ko = "실행 중인 앱의 상태 폴더는 안전하게 건너뛰었어요."
                    else:
                        outcome = "unchanged"
                        detail_ko = "정리할 오래된 앱 상태가 없어요."

        elif aid == "cache_refresh":
            env = build_clean_cli_env()
            ql_ok = False
            try:
                ql_res = cmd_runner.run(
                    ["/usr/bin/qlmanage", "-r", "cache"],
                    env=env,
                    timeout_s=5.0,
                    max_output_bytes=262_144,
                )
                ql_ok = ql_res.returncode == 0 and not ql_res.timed_out
                if ql_ok:
                    cmd_runner.run(
                        ["/usr/bin/qlmanage", "-r"],
                        env=env,
                        timeout_s=5.0,
                        max_output_bytes=262_144,
                    )
            except Exception:
                ql_ok = False

            cache_stats = payload.get("cache_stats", {})
            caches = _find_quicklook_icon_caches(home)
            trashed_count = 0
            for p in caches:
                try:
                    _, sz = _trash_with_stat(
                        state,
                        path=p,
                        validator=validator,
                        scope="cache",
                        allow_directories=True,
                        planned_stats=cache_stats,
                    )
                    bytes_reclaimed += sz
                    affected_paths.append(str(p))
                    trashed_count += 1
                except Exception:
                    continue
            if ql_ok or trashed_count > 0:
                outcome = "applied"
                detail_ko = "미리보기와 아이콘 캐시를 새로고침했어요."
            else:
                outcome = "failed"
                detail_ko = "QuickLook 캐시 새로고침을 완료하지 못했어요."

        elif aid == "idle_dmg_eject":
            inspect_outcome, mounts, summary = _find_idle_dmg_mounts(state, cmd_runner)
            if inspect_outcome != "attention" or not mounts:
                outcome = inspect_outcome
                detail_ko = summary
            else:
                env = build_clean_cli_env()
                detached = 0
                failed_any = False
                for mp in mounts:
                    try:
                        # Strictly NO `-force`
                        dres = cmd_runner.run(
                            ["/usr/bin/hdiutil", "detach", mp],
                            env=env,
                            timeout_s=15.0,
                            max_output_bytes=65_536,
                        )
                        if dres.returncode == 0 and not dres.timed_out:
                            detached += 1
                            affected_paths.append(mp)
                        else:
                            failed_any = True
                    except Exception:
                        failed_any = True
                if detached > 0 and not failed_any:
                    outcome = "applied"
                    detail_ko = f"안 쓰는 디스크 이미지 {detached}개를 안전하게 추출했어요."
                elif detached > 0:
                    outcome = "applied"
                    detail_ko = f"디스크 이미지 {detached}개를 추출했고 사용 중인 항목은 남겼어요."
                else:
                    outcome = "failed"
                    detail_ko = "디스크 이미지를 추출하지 못했어요."

        elif aid == "prevent_network_dsstore":
            net_unset, usb_unset = _inspect_dsstore_defaults(cmd_runner)
            if not net_unset and not usb_unset:
                outcome = "unchanged"
                detail_ko = "네트워크·USB .DS_Store 생성 억제가 이미 설정되어 있어요."
            else:
                env = build_clean_cli_env()
                changed = 0
                failed_any = False
                for key, should_set in (
                    ("DSDontWriteNetworkStores", net_unset),
                    ("DSDontWriteUSBStores", usb_unset),
                ):
                    if not should_set:
                        continue
                    try:
                        wres = cmd_runner.run(
                            [
                                "/usr/bin/defaults",
                                "write",
                                "com.apple.desktopservices",
                                key,
                                "-bool",
                                "true",
                            ],
                            env=env,
                            timeout_s=3.0,
                            max_output_bytes=16_384,
                        )
                        if wres.returncode == 0 and not wres.timed_out:
                            changed += 1
                            affected_paths.append(f"com.apple.desktopservices:{key}")
                        else:
                            failed_any = True
                    except Exception:
                        failed_any = True
                if failed_any and changed == 0:
                    outcome = "failed"
                    detail_ko = ".DS_Store 생성 억제 설정을 저장하지 못했어요."
                elif changed > 0:
                    outcome = "applied"
                    detail_ko = "네트워크·USB 드라이브 .DS_Store 생성 억제를 켰어요."

        elif aid == "launch_agents_cleanup":
            outcome, affected_paths, detail_ko = _audit_launch_agents(home)

        elif aid == "login_items_audit":
            outcome, affected_paths, detail_ko = _audit_login_items(home)

        elif aid == "legacy_overrides_audit":
            outcome, affected_paths, detail_ko = _audit_legacy_overrides(cmd_runner)

        elif aid == "spotlight_orphan_rules_cleanup":
            keep, orphans, snap_before = _inspect_spotlight_orphan_rules(home)
            if not orphans:
                outcome = "unchanged"
                detail_ko = "정리할 지운 앱의 Spotlight 규칙이 없어요."
            else:
                plist_path = home / "Library" / "Preferences" / "com.apple.Spotlight.plist"
                try:
                    snap_now = plist_path.read_bytes()
                except OSError:
                    snap_now = None
                if snap_before is None or snap_now != snap_before:
                    outcome = "failed"
                    detail_ko = "Spotlight 설정 파일이 중간에 바뀌어 안전하게 중단했어요."
                else:
                    env = build_clean_cli_env()
                    argv = (
                        [
                            "/usr/bin/defaults",
                            "write",
                            "com.apple.Spotlight",
                            "EnabledPreferenceRules",
                            "-array",
                            *keep,
                        ]
                        if keep
                        else [
                            "/usr/bin/defaults",
                            "delete",
                            "com.apple.Spotlight",
                            "EnabledPreferenceRules",
                        ]
                    )
                    try:
                        wres = cmd_runner.run(argv, env=env, timeout_s=5.0, max_output_bytes=65_536)
                        if wres.returncode == 0 and not wres.timed_out:
                            outcome = "applied"
                            affected_paths = list(orphans)
                            detail_ko = f"삭제된 앱의 Spotlight 규칙 {len(orphans)}개를 정리했어요."
                        else:
                            outcome = "failed"
                            detail_ko = "Spotlight 규칙을 업데이트하지 못했어요."
                    except Exception:
                        outcome = "failed"
                        detail_ko = "Spotlight 규칙을 업데이트하지 못했어요."

        elif aid == "shared_file_list_repair":
            inspect_outcome, corrupt, summary = _inspect_shared_file_lists(home, cmd_runner)
            if inspect_outcome != "attention" or not corrupt:
                outcome = inspect_outcome
                detail_ko = summary
            else:
                sfl_stats = payload.get("sfl_stats", {})
                repaired = 0
                for p in corrupt:
                    try:
                        _, sz = _trash_with_stat(
                            state,
                            path=p,
                            validator=validator,
                            scope="uninstall",
                            allow_directories=False,
                            planned_stats=sfl_stats,
                        )
                        bytes_reclaimed += sz
                        affected_paths.append(str(p))
                        repaired += 1
                    except Exception:
                        outcome = "failed"
                if outcome != "failed":
                    outcome = "applied" if repaired > 0 else "unchanged"
                    detail_ko = f"손상된 최근 항목 설정(.sfl) {repaired}개를 Finder 휴지통으로 옮겼어요."
                else:
                    detail_ko = "일부 최근 항목 설정(.sfl)을 정리하지 못했어요."

        elif aid == "quarantine_cleanup":
            inspect_outcome, db_path, count, summary = _inspect_quarantine_db(home, cmd_runner)
            if inspect_outcome != "attention" or db_path is None:
                outcome = inspect_outcome
                detail_ko = summary
            else:
                probe_ok, open_paths, running_cmds = _probe_open_handles(state, cmd_runner)
                if _is_path_held_open(
                    db_path,
                    state=state,
                    probe_ok=probe_ok,
                    open_paths=open_paths,
                    running_cmds=running_cmds,
                    check_state_guard=isinstance(cmd_runner, RealCommandRunner),
                ):
                    outcome = "skipped"
                    detail_ko = "다운로드 확인 이력 데이터베이스가 열려 있어 건너뛰어요."
                else:
                    try:
                        qres = cmd_runner.run(
                            ["/usr/bin/sqlite3", str(db_path), "DELETE FROM LSQuarantineEvent; VACUUM;"],
                            env=build_clean_cli_env(),
                            timeout_s=10.0,
                            max_output_bytes=65_536,
                        )
                        if not qres.timed_out and qres.returncode == 0:
                            outcome = "applied"
                            affected_paths = [str(db_path)]
                            detail_ko = f"다운로드 확인 이력 {count}건을 비우고 최적화했어요."
                        elif "locked" in qres.stderr.lower() or "busy" in qres.stderr.lower():
                            outcome = "skipped"
                            detail_ko = "다운로드 확인 이력 데이터베이스가 잠겨 있어 건너뛰어요."
                        else:
                            outcome = "failed"
                            detail_ko = "다운로드 확인 이력 데이터베이스를 정리하지 못했어요."
                    except Exception:
                        outcome = "failed"
                        detail_ko = "다운로드 확인 이력 데이터베이스를 정리하지 못했어요."

        elif aid == "sqlite_vacuum":
            inspect_outcome, dbs, summary = _inspect_sqlite_vacuum(state, home, cmd_runner)
            if inspect_outcome != "attention" or not dbs:
                outcome = inspect_outcome
                detail_ko = summary
            else:
                env = build_clean_cli_env()
                vacuumed = 0
                skipped_locked = False
                for db_path in dbs:
                    before_sz = _measure_size(db_path)
                    try:
                        vres = cmd_runner.run(
                            ["/usr/bin/sqlite3", str(db_path), "VACUUM;"],
                            env=env,
                            timeout_s=20.0,
                            max_output_bytes=65_536,
                        )
                    except Exception:
                        outcome = "failed"
                        continue
                    if not vres.timed_out and vres.returncode == 0:
                        after_sz = _measure_size(db_path)
                        bytes_reclaimed += max(0, before_sz - after_sz)
                        affected_paths.append(str(db_path))
                        vacuumed += 1
                    elif "locked" in vres.stderr.lower() or "busy" in vres.stderr.lower():
                        skipped_locked = True
                    else:
                        outcome = "failed"
                if outcome != "failed":
                    if vacuumed > 0:
                        outcome = "applied"
                        detail_ko = f"데이터베이스 {vacuumed}개를 안전하게 압축했어요."
                    elif skipped_locked:
                        outcome = "skipped"
                        detail_ko = "잠긴 데이터베이스가 있어 안전하게 건너뛰어요."
                    else:
                        outcome = "unchanged"
                        detail_ko = "압축할 데이터베이스가 없어요."
                else:
                    detail_ko = "일부 데이터베이스 최적화 중 문제가 생겼어요."

        elif aid == "notification_cleanup":
            notif_db = _resolve_notification_db(home)
            if notif_db is None:
                outcome = "unavailable"
                detail_ko = "알림 데이터베이스를 찾을 수 없어요."
            else:
                before_sz = _measure_size(notif_db)
                if before_sz < _NOTIFICATION_MIN_BYTES:
                    outcome = "unchanged"
                    detail_ko = "알림 데이터베이스가 50MB 미만이라 정리하지 않았어요."
                else:
                    cutoff_cocoa = int(now_utc.timestamp()) - _COCOA_EPOCH_OFFSET - (30 * 86_400)
                    sql = f"DELETE FROM record WHERE delivered_date < {cutoff_cocoa}; VACUUM;"
                    env = build_clean_cli_env()
                    try:
                        nres = cmd_runner.run(
                            ["/usr/bin/sqlite3", str(notif_db), sql],
                            env=env,
                            timeout_s=10.0,
                            max_output_bytes=65_536,
                        )
                        if not nres.timed_out and nres.returncode == 0:
                            cmd_runner.run(
                                [
                                    "/bin/launchctl",
                                    "kill",
                                    "SIGTERM",
                                    f"gui/{os.getuid()}/com.apple.notificationcenterui.agent",
                                ],
                                env=env,
                                timeout_s=3.0,
                                max_output_bytes=16_384,
                            )
                            after_sz = _measure_size(notif_db)
                            bytes_reclaimed += max(0, before_sz - after_sz)
                            affected_paths = [str(notif_db)]
                            outcome = "applied"
                            detail_ko = "30일이 지난 알림 기록을 정리했어요."
                        elif "locked" in nres.stderr.lower() or "busy" in nres.stderr.lower():
                            outcome = "skipped"
                            detail_ko = "알림 데이터베이스가 사용 중이라 건너뛰어요."
                        else:
                            outcome = "failed"
                            detail_ko = "알림 데이터베이스를 정리하지 못했어요."
                    except Exception:
                        outcome = "failed"
                        detail_ko = "알림 데이터베이스를 정리하지 못했어요."

        elif aid == "coreduet_cleanup":
            cd_db, total_sz = _coreduet_total_size(home)
            if cd_db is None:
                outcome = "unavailable"
                detail_ko = "사용 기록 데이터베이스를 찾을 수 없어요."
            elif total_sz < _COREDUET_MIN_BYTES:
                outcome = "unchanged"
                detail_ko = "사용 기록 데이터베이스가 100MB 미만이라 정리하지 않았어요."
            else:
                probe_ok, open_paths, running_cmds = _probe_open_handles(state, cmd_runner)
                if _is_path_held_open(
                    cd_db,
                    state=state,
                    probe_ok=probe_ok,
                    open_paths=open_paths,
                    running_cmds=running_cmds,
                    check_state_guard=isinstance(cmd_runner, RealCommandRunner),
                ):
                    outcome = "skipped"
                    detail_ko = "사용 기록 데이터베이스가 열려 있어 안전하게 건너뛰어요."
                else:
                    cutoff_cocoa = int(now_utc.timestamp()) - _COCOA_EPOCH_OFFSET - (90 * 86_400)
                    sql = f"DELETE FROM ZOBJECT WHERE ZCREATIONDATE < {cutoff_cocoa}; VACUUM;"
                    try:
                        # Never delete `-wal` / `-shm` sidecars directly; sqlite3 checkpoints cleanly
                        cres = cmd_runner.run(
                            ["/usr/bin/sqlite3", str(cd_db), sql],
                            env=build_clean_cli_env(),
                            timeout_s=20.0,
                            max_output_bytes=65_536,
                        )
                        if not cres.timed_out and cres.returncode == 0:
                            _, after_total = _coreduet_total_size(home)
                            bytes_reclaimed += max(0, total_sz - after_total)
                            affected_paths = [str(cd_db)]
                            outcome = "applied"
                            detail_ko = "90일이 지난 사용 기록을 정리했어요."
                        elif "locked" in cres.stderr.lower() or "busy" in cres.stderr.lower():
                            outcome = "skipped"
                            detail_ko = "사용 기록 데이터베이스가 잠겨 있어 건너뛰어요."
                        else:
                            outcome = "failed"
                            detail_ko = "사용 기록 데이터베이스를 정리하지 못했어요."
                    except Exception:
                        outcome = "failed"
                        detail_ko = "사용 기록 데이터베이스를 정리하지 못했어요."

        audit_id = state.maintenance_plans.record_audit_entry(
            plan_id=req.plan_id,
            domain="optimize",
            action_id=aid,
            target_path=affected_paths[0] if affected_paths else aid,
            outcome=outcome,
            bytes_reclaimed=bytes_reclaimed,
            error_code=error_code,
            detail={"affected_paths": affected_paths, "detail_ko": detail_ko},
            executed_at=now_utc,
        )
        audit_ids.append(audit_id)
        results.append(
            OptimizeActionResult(
                action_id=aid,
                title_ko=spec.title_ko,
                outcome=outcome,
                bytes_reclaimed=bytes_reclaimed,
                affected_paths=affected_paths,
                detail_ko=detail_ko,
                error_code=error_code,
            )
        )

    publish_maintenance_ledger_committed(
        state,
        domain="optimize",
        plan_id=req.plan_id,
        total_bytes_reclaimed=sum(r.bytes_reclaimed for r in results),
    )
    return OptimizeExecuteResponse(
        plan_id=req.plan_id,
        domain="optimize",
        results=results,
        audit_ids=audit_ids,
        executed_at=datetime.now(UTC),
    )


__all__ = [
    "NON_SUDO_OPTIMIZE_ACTIONS",
    "OPTIMIZE_CATALOG",
    "RETIRED_OPTIMIZE_ACTIONS",
    "SUDO_OPTIMIZE_ACTIONS",
    "execute_system_optimize",
    "plan_system_optimize",
]
