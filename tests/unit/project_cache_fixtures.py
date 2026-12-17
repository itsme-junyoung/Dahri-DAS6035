"""Old, reproducible artifacts for tests that need an eligible cache."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path


def age_cache(path: Path, now: datetime | None = None) -> None:
    if path.name == "node_modules":
        for marker in (path.parent / "package.json", path.parent / "package-lock.json", path / ".package-lock.json"):
            if not marker.exists():
                marker.touch()
    stamp = ((now or datetime.now(UTC)) - timedelta(days=10)).timestamp()
    for entry in [*path.rglob("*"), path]:
        os.utime(entry, (stamp, stamp), follow_symlinks=False)
