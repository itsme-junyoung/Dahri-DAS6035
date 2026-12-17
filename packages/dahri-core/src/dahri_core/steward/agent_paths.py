"""Dedicated AI application state directories. Only aggregate sizes may leave a scan."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Sequence
from functools import lru_cache
from pathlib import Path

# The Gemini override is a parent. OpenCode stores runtime data separately from its installer.
_AGENT_DIRECTORIES = (
    ("claude", "Claude Code", ".claude", "CLAUDE_CONFIG_DIR", ""),
    ("codex", "Codex", ".codex", "CODEX_HOME", ""),
    ("gemini", "Gemini CLI", ".gemini", "GEMINI_CLI_HOME", ".gemini"),
    ("t3", "T3 Code", ".t3", "T3CODE_HOME", ""),
    ("opencode", "OpenCode 설치 폴더", ".opencode", "", ""),
    ("opencode_data", "OpenCode", ".local/share/opencode", "XDG_DATA_HOME", "opencode"),
    ("paperclip", "Paperclip", ".paperclip", "PAPERCLIP_HOME", ""),
    ("hermes", "Hermes", ".hermes", "HERMES_HOME", ""),
)


def _broad_roots(home: Path) -> set[Path]:
    return {
        home,
        Path("/"),
        Path("/private/var"),
        Path("/private/tmp"),
        *(
            home / relative
            for relative in (
                "Library",
                "Library/Caches",
                "Library/Application Support",
                ".local",
                ".local/share",
                ".config",
                "Desktop",
                "Documents",
                "Downloads",
                ".cache",
            )
        ),
    }


@lru_cache(maxsize=8)
def _paths(home: Path, values: tuple[str, ...]) -> tuple[tuple[str, str, Path], ...]:
    defaults = {home / entry[2] for entry in _AGENT_DIRECTORIES}
    broad = _broad_roots(home)
    result: list[tuple[str, str, Path]] = []
    seen: set[Path] = set()
    for (slug, label, relative, _, suffix), override in zip(
        _AGENT_DIRECTORIES, values, strict=True
    ):
        default = home / relative
        result.append((slug, label, default))
        seen.add(default)
        if not override or not os.path.isabs(override):
            continue
        custom = Path(os.path.normpath(override)) / suffix
        # A process environment alone cannot enroll a volume, home, system or another broad root.
        if (
            len(custom.parts) < 3
            or (custom.parts[1] in ("Users", "Volumes") and len(custom.parts) < 4)
            or home.is_relative_to(custom)
            or custom in broad
            or custom in defaults
            or custom in seen
            or any(root.is_relative_to(custom) for root in defaults)
        ):
            continue
        identity = hashlib.sha256(os.fsencode(custom)).hexdigest()[:12]
        result.append((f"{slug}_custom_{identity}", label + " 지정 폴더", custom))
        seen.add(custom)
    return tuple(result)


def agent_directories(home: Path | None = None) -> tuple[tuple[str, str, Path], ...]:
    base = (home if home is not None else Path.home()).expanduser()
    values = tuple(os.environ.get(key, "") for _, _, _, key, _ in _AGENT_DIRECTORIES)
    return _paths(base, values)


def agent_data_roots(home: Path | None = None) -> tuple[Path, ...]:
    """Include aliases for protection, even if their target is ineligible for automatic sampling."""
    base = (home if home is not None else Path.home()).expanduser()
    roots = {path for _, _, path in agent_directories(base)}
    broad = _broad_roots(base)
    for lexical in tuple(roots):
        real = Path(os.path.realpath(lexical))
        # A redirected dedicated folder is never enrolled. Still protect its real children
        # from ordinary scans unless the link was pointed at an entire home/volume.
        if (
            len(real.parts) >= 3
            and not (real.parts[1] in ("Users", "Volumes") and len(real.parts) < 4)
            and not base.is_relative_to(real)
            and real not in broad
            and not any(known != real and known.is_relative_to(real) for known in roots)
        ):
            roots.add(real)
    return tuple(sorted(roots))


def agent_subject_label(subject_id: str) -> str | None:
    for slug, label, *_ in _AGENT_DIRECTORIES:
        if subject_id == f"path:agent_{slug}":
            return label
        if subject_id.startswith(f"path:agent_{slug}_custom_"):
            return label + " 지정 폴더"
    return None


def legacy_agent_subject(subject_id: str, roots: Sequence[Path]) -> bool:
    return subject_id.startswith("path:user_") and any(
        subject_id == "path:user_" + hashlib.sha256(os.fsencode(root)).hexdigest()[:8]
        for root in roots
    )


def in_agent_data(path: Path | str, roots: Sequence[Path] | None = None) -> bool:
    candidate = Path(path).expanduser()
    boundaries = agent_data_roots() if roots is None else roots
    real = Path(os.path.realpath(candidate))
    return any(candidate.is_relative_to(root) or real.is_relative_to(root) for root in boundaries)


def overlaps_agent_data(path: Path | str, roots: Sequence[Path] | None = None) -> bool:
    """A destructive operation on a directory would also affect protected descendants."""
    candidate = Path(path).expanduser()
    boundaries = agent_data_roots() if roots is None else roots
    real = Path(os.path.realpath(candidate))
    return any(
        path.is_relative_to(root) or root.is_relative_to(path)
        for path in {candidate, real}
        for root in boundaries
    )
