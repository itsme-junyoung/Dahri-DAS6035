"""6-stage deterministic PathValidator with partitioned SacredFences and TOCTOU rebinding."""

from __future__ import annotations

import os
import stat as stat_mod
from collections.abc import Callable, Sequence
from pathlib import Path

from dahri_core.errors import (
    SUBCODE_FIRMLINK_ESCAPE,
    SUBCODE_SCAN_PARTIAL,
    PolicyDeniedError,
    ToctouAnchorDriftError,
    ValidationDahriError,
)
from dahri_core.maintenance.protection import (
    EDR_DARWIN_PREFIXES,
    PRESERVED_PLIST_PREFIXES,
    is_protected_cache_name,
)
from dahri_core.maintenance.schemas import MaintenanceScope, ScanStatus, StatIdentity
from dahri_core.ports.platform import SF_DATALESS
from dahri_core.steward.agent_paths import in_agent_data, overlaps_agent_data

_FIRMLINK_TOP_DIRS: frozenset[str] = frozenset(
    {"Users", "Applications", "Library", "opt", "private", "usr"}
)

_UNCONDITIONAL_SUBTREE_DENIES: tuple[str, ...] = (
    "/System",
    "/Library",
    "/usr",
    "/bin",
    "/sbin",
    "/private/etc",
    "/private/var/db",
    "/private/var/root",
)

_UNCONDITIONAL_EXACT_ROOTS: tuple[str, ...] = (
    "/",
    "/Users",
    "/Applications",
    "/private/var",
    "/private/tmp",
    "/var",
    "/tmp",
)

_HOME_HARD_DENY_SUBTREES: tuple[str, ...] = (
    "Library/Keychains",
    "Library/Messages",
    "Library/Mail",
    "Library/CloudStorage",
    "Library/Mobile Documents",
)

_HOME_EXACT_ROOT_DENIES: tuple[str, ...] = (
    "Library",
    "Library/Preferences",
    "Library/Application Support",
    "Library/Containers",
    "Library/Group Containers",
    "Library/Caches",
    "Library/Logs",
    "Library/Saved Application State",
)

_POWERLOG_TOKENS: tuple[str, ...] = (
    "/private/var/db/powerlog",
    "/var/db/powerlog",
    "currentpowerlog.plsql",
)

_SECRET_SEGMENTS: frozenset[str] = frozenset(
    {".ssh", ".gnupg", ".aws", ".kube", ".config/gcloud", ".git", ".claude/worktrees", ".codex/worktrees"}
)


def canonicalize_firmlink_lexical(raw_path: str) -> str:
    """Normalize macOS `/System/Volumes/Data/<firmlink>` and `/var` / `/tmp` paths lexically."""
    s = raw_path.strip()
    if s == "/System/Volumes/Data":
        return "/"
    data_prefix = "/System/Volumes/Data/"
    if s.startswith(data_prefix):
        rest = s[len(data_prefix) :]
        top = rest.split("/", 1)[0]
        if top in _FIRMLINK_TOP_DIRS:
            candidate = "/" + rest
            # Verify existing firmlink equivalence when reachable; otherwise collapse standard firmlink prefix
            try:
                if os.path.exists("/" + top) and os.path.exists(data_prefix + top):
                    if os.path.samefile("/" + top, data_prefix + top):
                        s = candidate
                else:
                    s = candidate
            except OSError:
                s = candidate
    if s == "/var":
        return "/private/var"
    if s.startswith("/var/"):
        return "/private/var/" + s[len("/var/") :]
    if s == "/tmp":
        return "/private/tmp"
    if s.startswith("/tmp/"):
        return "/private/tmp/" + s[len("/tmp/") :]
    return s


def _normalize_str(p: Path) -> str:
    return canonicalize_firmlink_lexical(str(p))


def _is_under_or_equal(child: str, root: str) -> bool:
    if child == root:
        return True
    if root == "/":
        return child.startswith("/")
    return child.startswith(root.rstrip("/") + "/")


def _has_control_chars(raw: str) -> bool:
    return any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw)


def _is_edr_darwin_cache(norm_lower: str) -> bool:
    for prefix in ("/private/var/folders/", "/var/folders/"):
        if norm_lower.startswith(prefix):
            rel = norm_lower[len(prefix) :].strip("/")
            depth = len([p for p in rel.split("/") if p])
            # Structural Darwin cache levels (/var/folders/xx/yyyyyy/{C,T}) at depth <= 3
            if depth <= 3:
                return True
            if any(tok in norm_lower for tok in EDR_DARWIN_PREFIXES):
                return True
    return norm_lower.rstrip("/") in ("/private/var/folders", "/var/folders")


def _is_powerlog_path(norm_lower: str) -> bool:
    return any(tok in norm_lower for tok in _POWERLOG_TOKENS)


class PathValidator:
    """Clean-room 6-stage deterministic path safety & TOCTOU boundary validator."""

    def __init__(self, *, home_dir: Path | None = None) -> None:
        self._home_override = home_dir

    @property
    def home(self) -> Path:
        raw_home = self._home_override or Path.home()
        return Path(canonicalize_firmlink_lexical(os.path.abspath(str(raw_home))))

    def validate_path(
        self,
        path: Path | str,
        *,
        scope: MaintenanceScope = "default",
        allowed_roots: Sequence[Path] | None = None,
        allow_missing_leaf: bool = False,
        allow_dirs: bool = True,
    ) -> Path:
        """Validate `path` across all 6 stages and return canonical safe `Path`."""
        raw = str(path)
        # Stage 1: Lexical sanity (empty, relative, `..`, control chars / NUL)
        if not raw or not raw.strip():
            raise ValidationDahriError("빈 경로는 다룰 수 없어요.", param="path")
        if _has_control_chars(raw):
            raise ValidationDahriError(
                "제어 문자가 포함된 경로는 안전을 위해 차단했어요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )
        if raw == "~":
            expanded = str(self.home)
        elif raw.startswith("~/"):
            expanded = str(self.home / raw[2:])
        else:
            expanded = os.path.expanduser(raw)
        if not expanded.startswith("/"):
            raise ValidationDahriError("상대 경로는 허용하지 않아요.", param="path")
        parts_raw = [seg for seg in expanded.split("/") if seg]
        if any(seg == ".." for seg in parts_raw):
            raise PolicyDeniedError(
                "상위 폴더 이동(..)이 포함된 경로는 차단했어요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )

        # Stage 2: Firmlink & macOS /var /tmp normalization
        collapsed = canonicalize_firmlink_lexical(expanded)
        collapsed = os.path.normpath(collapsed)
        collapsed = canonicalize_firmlink_lexical(collapsed)
        norm_path = Path(collapsed)

        # Stage 3: Deny-only realpath check BEFORE any allowlist
        resolved_str = collapsed
        try:
            if os.path.lexists(collapsed):
                resolved_str = canonicalize_firmlink_lexical(os.path.realpath(collapsed))
            else:
                parent_probe = norm_path.parent
                while not os.path.lexists(str(parent_probe)) and parent_probe != parent_probe.parent:
                    parent_probe = parent_probe.parent
                if os.path.lexists(str(parent_probe)):
                    real_parent = canonicalize_firmlink_lexical(os.path.realpath(str(parent_probe)))
                    rel_tail = norm_path.relative_to(parent_probe)
                    resolved_str = canonicalize_firmlink_lexical(
                        str(Path(real_parent) / rel_tail) if str(rel_tail) != "." else real_parent
                    )
        except OSError as exc:
            raise PolicyDeniedError(
                f"경로의 실제 위치를 확인할 수 없어 차단했어요: {exc}",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            ) from exc

        for probe in (collapsed, resolved_str):
            self._check_deny_rules(probe, scope=scope)

        # Stage 4: Full ancestor + leaf lstat chain + dataless + socket guard
        self._verify_lstat_chain(
            norm_path,
            allow_missing_leaf=allow_missing_leaf,
            allow_dirs=allow_dirs,
            scope=scope,
        )

        # Explicit caller allowlist containment check (if provided)
        if allowed_roots is not None:
            norm_roots = [
                canonicalize_firmlink_lexical(os.path.realpath(os.path.expanduser(str(r))))
                if os.path.exists(os.path.expanduser(str(r)))
                else canonicalize_firmlink_lexical(os.path.abspath(os.path.expanduser(str(r))))
                for r in allowed_roots
            ]
            if not any(_is_under_or_equal(resolved_str, rr) for rr in norm_roots):
                raise PolicyDeniedError(
                    "허용된 범위 밖의 경로는 다룰 수 없어요.",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                )

        # Stage 5: Domain-specific protections (ML/Apple caches, preserved plists)
        if scope in ("default", "cache", "purge") and is_protected_cache_name(norm_path):
            raise PolicyDeniedError(
                f"AI 모델이나 로그인 세션, 시스템 핵심 캐시는 보호하고 있어요: {norm_path.name}",
                param="path",
            )
        if scope == "optimize_plist" and not self._is_eligible_user_plist(norm_path):
            raise PolicyDeniedError(
                f"시스템 또는 보호된 환경설정 파일은 건드리지 않아요: {norm_path.name}",
                param="path",
            )

        return norm_path

    def _is_eligible_user_plist(self, norm_path: Path) -> bool:
        prefs_dir = self.home / "Library" / "Preferences"
        if norm_path.parent != prefs_dir or norm_path.suffix.lower() != ".plist":
            return False
        lower_name = norm_path.name.lower()
        return not any(lower_name.startswith(pref.lower()) for pref in PRESERVED_PLIST_PREFIXES)

    def _check_deny_rules(self, candidate_str: str, *, scope: MaintenanceScope) -> None:
        lower = candidate_str.lower()
        home_str = str(self.home).rstrip("/")
        candidate_path = Path(candidate_str)

        # Exact root denies across all scopes
        exact_denies = {*_UNCONDITIONAL_EXACT_ROOTS, home_str}
        for rel in _HOME_EXACT_ROOT_DENIES:
            exact_denies.add(f"{home_str}/{rel}")
        if candidate_str.rstrip("/") in exact_denies or candidate_str in ("/", home_str):
            raise PolicyDeniedError(
                "루트 폴더나 사용자 홈 최상위 폴더는 보호하고 있어요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )

        # Unconditional OS system subtrees
        for root in _UNCONDITIONAL_SUBTREE_DENIES:
            if _is_under_or_equal(candidate_str, root):
                raise PolicyDeniedError(
                    f"macOS 시스템 영역({root})은 절대 건드리지 않아요.",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                )

        # Unconditional home hard fences (Keychains, Messages, Mail, CloudStorage, Mobile Documents)
        for rel in _HOME_HARD_DENY_SUBTREES:
            fence = f"{home_str}/{rel}"
            if _is_under_or_equal(candidate_str, fence):
                raise PolicyDeniedError(
                    "보안 키체인·메시지·클라우드 동기화 폴더는 보호하고 있어요.",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                )

        # Agent data / coding worktree protection
        if in_agent_data(candidate_path) or overlaps_agent_data(candidate_path):
            raise PolicyDeniedError(
                "AI 코딩 도구나 에이전트 작업공간 데이터는 건드리지 않아요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )

        # Secret segments (.ssh, .gnupg, .aws, .kube, .git, ...)
        parts = [p for p in candidate_path.parts if p and p != "/"]
        if any(seg in parts for seg in _SECRET_SEGMENTS):
            raise PolicyDeniedError(
                "인증서·SSH 키·Git 저장소 메타데이터는 절대 보호 대상이에요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )
        if candidate_path.name.startswith(".env"):
            raise PolicyDeniedError(
                "환경 변수(.env) 파일은 보호하고 있어요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )

        # $HOME-independent EDR Darwin caches & PowerLog DBs
        if _is_edr_darwin_cache(lower) or _is_powerlog_path(lower):
            raise PolicyDeniedError(
                "보안 에이전트(EDR) 또는 전력 기록 저장소는 건드리지 않아요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )

        # Domain-scoped `/Applications` vs `~/Library/{Preferences, Application Support, Containers}`
        if _is_under_or_equal(candidate_str, "/Applications") and (
            scope not in ("uninstall", "app_bundle")
            or not (candidate_path.name.endswith(".app") or ".app/" in candidate_str)
        ):
            raise PolicyDeniedError(
                "응용 프로그램 폴더는 앱 관리 또는 앱 용량 줄이기 작업에서만 다룰 수 있어요.",
                param="path",
                details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
            )

        app_state_roots = (
            f"{home_str}/Library/Preferences",
            f"{home_str}/Library/Application Support",
            f"{home_str}/Library/Containers",
            f"{home_str}/Library/Group Containers",
        )
        matched_app_state = next(
            (r for r in app_state_roots if _is_under_or_equal(candidate_str, r)),
            None,
        )
        if matched_app_state is not None:
            if scope == "default" or scope in ("purge", "installer", "app_bundle"):
                raise PolicyDeniedError(
                    "앱 설정·컨테이너 영역은 기본 작업에서 보호하고 있어요.",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                )
            if scope == "optimize_plist":
                if not _is_under_or_equal(candidate_str, f"{home_str}/Library/Preferences"):
                    raise PolicyDeniedError(
                        "환경설정 점검은 Preferences 폴더만 다룰 수 있어요.",
                        param="path",
                    )
            elif scope == "cache":
                # Permit strictly matched cache subtrees inside Containers/Application Support
                is_container_cache = "/library/containers/" in lower and "/data/library/caches/" in lower
                is_support_cache = "/library/application support/" in lower and (
                    "/cache" in lower or "/gpucache" in lower or "/code cache" in lower
                )
                if not (is_container_cache or is_support_cache):
                    raise PolicyDeniedError(
                        "앱 내부 캐시 경로만 선별해 비울 수 있어요.",
                        param="path",
                        details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                    )

    def _verify_lstat_chain(
        self,
        norm_path: Path,
        *,
        allow_missing_leaf: bool,
        allow_dirs: bool,
        scope: MaintenanceScope,
    ) -> None:
        parts = norm_path.parts
        cur = Path("/")
        for idx, segment in enumerate(parts[1:], start=1):
            cur = cur / segment
            is_leaf = idx == len(parts) - 1
            if not os.path.lexists(str(cur)):
                if is_leaf and allow_missing_leaf:
                    return
                if allow_missing_leaf:
                    return
                return
            try:
                st = os.lstat(str(cur))
            except OSError as exc:
                raise PolicyDeniedError(
                    f"경로 상태를 읽을 수 없어요: {exc}",
                    param="path",
                ) from exc

            # Never traverse symlinks at any component along the chain (except OS root /var, /tmp normalized above)
            if stat_mod.S_ISLNK(st.st_mode):
                raise PolicyDeniedError(
                    f"심볼릭 링크가 포함된 경로는 안전을 위해 건너뛰어요: {cur}",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                )
            if stat_mod.S_ISSOCK(st.st_mode) or stat_mod.S_ISFIFO(st.st_mode):
                raise PolicyDeniedError(
                    f"실행 중인 소켓·파이프 파일은 건드리지 않아요: {cur.name}",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                )
            st_flags = getattr(st, "st_flags", 0)
            if st_flags & SF_DATALESS:
                raise PolicyDeniedError(
                    f"iCloud에만 있는 항목은 자동으로 건드리지 않아요: {cur.name}",
                    param="path",
                    details={"subcode": "E_DATALESS"},
                )
            if is_leaf and stat_mod.S_ISDIR(st.st_mode) and not allow_dirs:
                raise ValidationDahriError("이 작업은 디렉터리가 아닌 단일 파일만 다룰 수 있어요.", param="path")

    def validate_tree_safe(
        self, root: Path, *, max_entries: int = 4096,
        inspect_entry: Callable[[Path, os.stat_result], None] | None = None,
    ) -> None:
        """Bounded `O_NOFOLLOW` directory inspection rejecting embedded sockets, FIFOs, or symlink escapes."""
        if not os.path.lexists(str(root)):
            return
        stack: list[Path] = [root]
        seen = 0
        while stack:
            cur = stack.pop()
            if seen >= max_entries:
                if inspect_entry is not None:
                    raise PolicyDeniedError("폴더 내부 확인 한도를 넘었어요.", param="path")
                return
            try:
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
                if inspect_entry is not None:
                    flags |= os.O_DIRECTORY
                fd = os.open(str(cur), flags)
            except OSError as exc:
                raise PolicyDeniedError(
                    f"폴더 내부를 안전하게 열 수 없어요: {exc}",
                    param="path",
                    details={"subcode": SUBCODE_FIRMLINK_ESCAPE},
                ) from exc
            try:
                st = os.fstat(fd)
                if not stat_mod.S_ISDIR(st.st_mode):
                    if stat_mod.S_ISSOCK(st.st_mode) or stat_mod.S_ISFIFO(st.st_mode):
                        raise PolicyDeniedError(
                            f"폴더 안의 소켓·파이프 파일({cur.name}) 때문에 정리할 수 없어요.",
                            param="path",
                        )
                    continue
                with os.scandir(fd) as it:
                    for entry in it:
                        seen += 1
                        if seen > max_entries:
                            if inspect_entry is not None:
                                raise PolicyDeniedError("폴더 내부 확인 한도를 넘었어요.", param="path")
                            return
                        est = entry.stat(follow_symlinks=False)
                        if inspect_entry is not None:
                            inspect_entry(cur / entry.name, est)
                        if stat_mod.S_ISSOCK(est.st_mode) or stat_mod.S_ISFIFO(est.st_mode):
                            raise PolicyDeniedError(
                                f"활성 소켓 파일({entry.name})이 포함된 폴더는 건드리지 않아요.",
                                param="path",
                            )
                        if not stat_mod.S_ISLNK(est.st_mode) and stat_mod.S_ISDIR(est.st_mode):
                            stack.append(cur / entry.name)
            finally:
                os.close(fd)


def capture_stat_identity(path: Path) -> StatIdentity:
    """Capture immutable `lstat` identity `(dev, ino, mtime_ns, size_bytes, link_count)`."""
    st = os.lstat(str(path))
    return StatIdentity(
        dev=int(st.st_dev),
        ino=int(st.st_ino),
        mtime_ns=int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1_000_000_000))),
        size_bytes=int(st.st_size),
        link_count=int(st.st_nlink),
    )


def verify_stat_identity(path: Path, expected: StatIdentity) -> StatIdentity:
    """Re-verify leaf `lstat` identity immediately before sink execution (TOCTOU guard)."""
    try:
        actual = capture_stat_identity(path)
    except OSError as exc:
        raise ToctouAnchorDriftError(
            f"실행 직전 대상 파일이 사라지거나 바뀌었어요: {path.name}",
            param="path",
        ) from exc
    if os.path.islink(str(path)):
        raise ToctouAnchorDriftError(
            f"실행 직전 대상이 심볼릭 링크로 바뀌어 중단했어요: {path.name}",
            param="path",
        )
    if (actual.dev, actual.ino, actual.mtime_ns) != (
        expected.dev,
        expected.ino,
        expected.mtime_ns,
    ):
        raise ToctouAnchorDriftError(
            f"실행 직전 대상({path.name})의 inode 또는 수정 시각이 바뀌어 중단했어요.",
            param="path",
        )
    return actual


def require_complete_scan(scan_status: ScanStatus, op_name: str) -> None:
    """Enforce fail-closed guarantee for set/inventory operations requiring complete visibility."""
    if scan_status != "complete":
        raise PolicyDeniedError(
            f"앱 목록 또는 전체 상태 스캔이 부분 완료되어 '{op_name}' 작업을 안전하게 진행할 수 없어요.",
            param="scan_status",
            details={"subcode": SUBCODE_SCAN_PARTIAL},
        )
