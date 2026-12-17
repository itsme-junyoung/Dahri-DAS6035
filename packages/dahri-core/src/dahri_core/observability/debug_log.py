"""Thread-safe structured debug activity ring, 0600 rotating JSONL sink & ephemeral SSE bridge."""

from __future__ import annotations

import contextlib
import os
import re
import threading
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from dahri_core.errors import ValidationDahriError
from dahri_core.perception.pii_ttl import (
    API_TOKEN_PATTERNS,
    KOREAN_RRN_RE,
    KV_SECRET_RE,
    PEM_PRIVATE_KEY_RE,
)

if TYPE_CHECKING:
    from dahri_core.api.sse import SseBroadcaster

DebugLogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]

_LEVEL_RANK: dict[DebugLogLevel, int] = {
    "DEBUG": 10,
    "INFO": 20,
    "WARNING": 30,
    "ERROR": 40,
}

_SENSITIVE_KEY_TOKENS: tuple[str, ...] = (
    "authorization",
    "cookie",
    "set-cookie",
    "nonce",
    "token",
    "session_token",
    "secret",
    "password",
    "api_key",
    "x-dahri-csrf",
    "raw_text",
    "ocr_text",
    "content",
    "prompt",
    "wrapped_xml",
    "static_prefix",
    "dynamic_suffix",
    "vlm_summary",
    "texts",
    "messages",
    "images",
)

_URL_CREDS_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)

_SCRUB_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"(?i)dahri_session=[^;\s]+"), "dahri_session=[REDACTED]"),
    (re.compile(r"(?i)([?&]nonce=)[^&\s]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\bnonce=[A-Za-z0-9._~+/=-]+"), "nonce=[REDACTED]"),
    (re.compile(r"data:image/[^;\s]+;base64,[A-Za-z0-9+/=]+"), "[REDACTED_IMAGE]"),
    (_URL_CREDS_RE, "://[REDACTED]@"),
    (_PEM_BLOCK_RE, "[REDACTED_PRIVATE_KEY]"),
    (PEM_PRIVATE_KEY_RE, "[REDACTED_PRIVATE_KEY]"),
    (KOREAN_RRN_RE, "[REDACTED_RRN]"),
    (KV_SECRET_RE, "[REDACTED_SECRET]"),
    *((pat, "[REDACTED_TOKEN]") for pat in API_TOKEN_PATTERNS),
)

_MAX_MESSAGE_LEN = 512
_MAX_FIELD_STR_LEN = 256
_MAX_REDACT_DEPTH = 6


def normalize_log_level(raw: str | None, *, default: DebugLogLevel = "INFO") -> DebugLogLevel:
    if raw is None or not raw.strip():
        return default
    upper = raw.strip().upper()
    if upper == "DEBUG":
        return "DEBUG"
    if upper == "INFO":
        return "INFO"
    if upper == "WARNING":
        return "WARNING"
    if upper == "ERROR":
        return "ERROR"
    raise ValidationDahriError(
        f"지원하지 않는 로그 수준이에요: {raw!r} (DEBUG, INFO, WARNING, ERROR 중 선택)",
        param="level",
    )


def _scrub_host_home(text: str) -> str:
    """Replace host Path.home() occurrences with `~` while leaving /private/var/folders intact."""
    try:
        home_str = str(Path.home())
    except RuntimeError:
        return text
    candidates: list[str] = []
    for raw in (home_str, os.path.realpath(home_str)):
        norm = raw.rstrip("/")
        if norm and norm != "/" and norm not in candidates:
            candidates.append(norm)
    candidates.sort(key=len, reverse=True)
    scrubbed = text
    for prefix in candidates:
        scrubbed = re.sub(
            re.escape(prefix) + r"(?=/|$|[\s\"'`,;:\)\]}])",
            "~",
            scrubbed,
        )
    return scrubbed


def scrub_sensitive_text(text: str) -> str:
    """Scrub tokens, URL credentials, PEM keys, RRNs, KV secrets, and host Path.home() -> ~."""
    scrubbed = text
    for pattern, repl in _SCRUB_PATTERNS:
        scrubbed = pattern.sub(repl, scrubbed)
    return _scrub_host_home(scrubbed)


def _scrub_string(value: str, *, max_len: int) -> str:
    scrubbed = scrub_sensitive_text(value)
    if len(scrubbed) > max_len:
        return f"{scrubbed[: max_len - 1]}…"
    return scrubbed


def _is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    return any(tok in lowered for tok in _SENSITIVE_KEY_TOKENS)


def _sanitize_value(value: Any, *, depth: int = 0) -> Any:
    if depth >= _MAX_REDACT_DEPTH:
        return "[TRUNCATED]"
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return _scrub_string(value, max_len=_MAX_FIELD_STR_LEN)
    if isinstance(value, Path):
        return _scrub_string(str(value), max_len=_MAX_FIELD_STR_LEN)
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = _sanitize_value(v, depth=depth + 1)
        return sanitized
    if isinstance(value, list | tuple | set):
        items = list(value)[:32]
        return [_sanitize_value(v, depth=depth + 1) for v in items]
    return _scrub_string(str(value), max_len=_MAX_FIELD_STR_LEN)


class DebugLogEntry(BaseModel):
    """Structured single-line debug log record stored in ring buffer and dahri-debug.jsonl."""

    model_config = ConfigDict(frozen=True)

    seq: int
    ts: str
    level: DebugLogLevel
    subsystem: str
    event: str
    message: str
    duration_ms: float | None = None
    fields: dict[str, Any] = Field(default_factory=dict)


class DebugActivityLogger:
    """Thread-safe ring buffer + 0600 rotating JSONL logger + ephemeral SSE emitter."""

    def __init__(
        self,
        *,
        log_path: Path,
        broadcaster: SseBroadcaster | None = None,
        level: DebugLogLevel | None = None,
        maxlen: int = 500,
        max_bytes: int = 5 * 1024 * 1024,
        backup_count: int = 2,
    ) -> None:
        self._lock = threading.RLock()
        self._log_path = Path(log_path)
        self._broadcaster = broadcaster
        env_level = os.environ.get("DAHRI_LOG_LEVEL")
        if level is not None:
            self._level: DebugLogLevel = level
        else:
            try:
                self._level = normalize_log_level(env_level, default="INFO")
            except ValidationDahriError:
                self._level = "INFO"
        self._ring: deque[DebugLogEntry] = deque(maxlen=maxlen)
        self._seq = 0
        self._max_bytes = max(4096, max_bytes)
        self._backup_count = max(1, backup_count)
        self._ensure_log_dir()

    @property
    def log_path(self) -> Path:
        return self._log_path

    @property
    def level(self) -> DebugLogLevel:
        with self._lock:
            return self._level

    def set_level(self, level: str) -> DebugLogLevel:
        normalized = normalize_log_level(level)
        with self._lock:
            self._level = normalized
        self.emit(
            level="INFO",
            subsystem="daemon",
            event="debug_level_changed",
            message=f"디버그 수집 수준을 {normalized}로 변경했어요.",
            fields={"level": normalized},
            emit_sse=True,
        )
        return normalized

    def _ensure_log_dir(self) -> None:
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        with contextlib.suppress(OSError):
            os.chmod(self._log_path.parent, 0o700)

    def _rotate_if_needed(self) -> None:
        try:
            st = os.lstat(self._log_path)
        except FileNotFoundError:
            return
        except OSError:
            return
        if st.st_size < self._max_bytes:
            return
        for idx in range(self._backup_count, 0, -1):
            src = (
                self._log_path
                if idx == 1
                else Path(f"{self._log_path}.{idx - 1}")
            )
            dst = Path(f"{self._log_path}.{idx}")
            if src.exists():
                with contextlib.suppress(OSError):
                    os.replace(src, dst)
                    os.chmod(dst, 0o600)

    def _append_jsonl_0600(self, line: str) -> None:
        self._ensure_log_dir()
        self._rotate_if_needed()
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd: int | None = None
        try:
            fd = os.open(str(self._log_path), flags, 0o600)
            os.fchmod(fd, 0o600)
            os.write(fd, (line + "\n").encode("utf-8"))
        except OSError:
            return
        finally:
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)

    def emit(
        self,
        *,
        level: DebugLogLevel,
        subsystem: str,
        event: str,
        message: str,
        duration_ms: float | None = None,
        fields: dict[str, Any] | None = None,
        emit_sse: bool = True,
    ) -> DebugLogEntry | None:
        with self._lock:
            if _LEVEL_RANK[level] < _LEVEL_RANK[self._level]:
                return None
            self._seq += 1
            sanitized_fields = (
                cast(dict[str, Any], _sanitize_value(fields, depth=0))
                if fields
                else {}
            )
            entry = DebugLogEntry(
                seq=self._seq,
                ts=datetime.now(UTC).isoformat(),
                level=level,
                subsystem=subsystem.strip().lower()[:32] or "daemon",
                event=event.strip()[:64] or "activity",
                message=_scrub_string(message, max_len=_MAX_MESSAGE_LEN),
                duration_ms=round(duration_ms, 2) if duration_ms is not None else None,
                fields=sanitized_fields,
            )
            self._ring.append(entry)
            payload_json = entry.model_dump_json()
            self._append_jsonl_0600(payload_json)
            broadcaster = self._broadcaster

        if emit_sse and broadcaster is not None:
            broadcaster.publish(
                "debug_log",
                run_id=entry.subsystem,
                data=entry.model_dump(mode="json"),
                ephemeral=True,
            )
        return entry

    def tail(
        self,
        *,
        limit: int = 100,
        level: str | None = None,
        subsystem: str | None = None,
        since_seq: int | None = None,
    ) -> tuple[list[DebugLogEntry], int]:
        min_rank = _LEVEL_RANK[normalize_log_level(level)] if level else 0
        sub_filter = subsystem.strip().lower() if subsystem and subsystem.strip() else None
        capped_limit = max(1, min(limit, 500))
        with self._lock:
            total = len(self._ring)
            items = list(self._ring)
        filtered = [
            entry
            for entry in items
            if _LEVEL_RANK[entry.level] >= min_rank
            and (sub_filter is None or entry.subsystem == sub_filter)
            and (since_seq is None or entry.seq > since_seq)
        ]
        return filtered[-capped_limit:], total

    def clear(self) -> int:
        with self._lock:
            count = len(self._ring)
            self._ring.clear()
            return count


__all__ = [
    "DebugActivityLogger",
    "DebugLogEntry",
    "DebugLogLevel",
    "normalize_log_level",
    "scrub_sensitive_text",
]
