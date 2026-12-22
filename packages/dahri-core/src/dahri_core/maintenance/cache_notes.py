"""Bounded, aggregate-only explanations. Never a source of execution authority."""

from __future__ import annotations

import os
import stat
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from dahri_core.ports.platform import SF_DATALESS

CacheApp = Literal[
    "Chrome", "Arc", "Dia", "Brave", "Vivaldi", "Claude", "Cursor", "VS Code", "Codex"
]


Reason = Literal[
    "busy",
    "locked",
    "protected",
    "format",
    "incomplete",
    "unsupported",
    "unverified",
    "recent",
    "update",
    "settings",
]
Action = Literal["recheck", "wait", "keep", "retry"]


class Exclusion(BaseModel):
    label: str
    reason: Reason
    occupied_bytes: int | None = Field(default=None, ge=0)
    measured_at: datetime | None = None
    action: Action


class Notes:
    def __init__(self) -> None:
        self._rows: dict[tuple[str, Reason], Exclusion] = {}
        self.partial = False

    @property
    def rows(self) -> list[Exclusion]:
        return list(self._rows.values())

    def add(self, label: str, reason: Reason, occupied_bytes: int | None = None) -> None:
        if reason == "incomplete":
            self.partial = True
        action: Action = "keep"
        if reason in ("busy", "locked"):
            action = "recheck"
        elif reason == "recent":
            action = "wait"
        elif reason == "incomplete":
            action = "retry"
        previous = self._rows.get((label, reason))
        if previous:
            if previous.occupied_bytes is None or occupied_bytes is None:
                occupied_bytes = None
            else:
                occupied_bytes += previous.occupied_bytes
        self._rows[label, reason] = Exclusion(
            label=label,
            reason=reason,
            action=action,
            occupied_bytes=occupied_bytes,
            measured_at=datetime.now(UTC) if occupied_bytes is not None else None,
        )


def occupied(paths: Iterable[Path], deadline: float, limit: int = 100000) -> int | None:
    """Allocated bytes under known, separate cache roots. Never follow symlinks."""
    from dahri_core.maintenance.clean_now import _folder

    seen: set[tuple[int, int]] = set()
    uid = os.getuid()

    def visit(fd: int, depth: int = 0) -> int:
        if depth > 48 or time.monotonic() >= deadline:
            raise TimeoutError
        parent = os.fstat(fd)
        key = (parent.st_dev, parent.st_ino)
        if key in seen:
            return 0
        seen.add(key)
        total = 0
        with os.scandir(fd) as children:
            for child in children:
                if len(seen) > limit or time.monotonic() >= deadline:
                    raise TimeoutError
                info = child.stat(follow_symlinks=False)
                if (
                    info.st_uid != uid
                    or info.st_dev != parent.st_dev
                    or getattr(info, "st_flags", 0) & SF_DATALESS
                ):
                    raise ValueError
                key = (info.st_dev, info.st_ino)
                if stat.S_ISDIR(info.st_mode):
                    sub = os.open(
                        child.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY, dir_fd=fd
                    )
                    try:
                        opened = os.fstat(sub)
                        if (opened.st_dev, opened.st_ino) != key:
                            raise ValueError
                        total += visit(sub, depth + 1)
                    finally:
                        os.close(sub)
                elif key not in seen:
                    seen.add(key)
                    if stat.S_ISREG(info.st_mode):
                        total += info.st_blocks * 512
        return total

    result = 0
    try:
        for path in paths:
            try:
                with _folder(path, ()) as fd:
                    result += visit(fd)
            except FileNotFoundError:
                if os.path.lexists(path):
                    return None
    except (OSError, ValueError):
        return None
    return result
