"""Auto-discovered CLI command: `dahri logs` reading rotating dahri-debug.jsonl."""

from __future__ import annotations

import json
import os
import time
from collections import deque
from pathlib import Path
from typing import Annotated, Any

import typer

from dahri_core.config import load_config
from dahri_core.errors import ValidationDahriError
from dahri_core.observability.debug_log import _LEVEL_RANK, normalize_log_level


def _parse_entry(line: str) -> dict[str, Any] | None:
    text = line.strip()
    if not text:
        return None
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


_RANK_BY_STR: dict[str, int] = {str(k): v for k, v in _LEVEL_RANK.items()}

KNOWN_SUBSYSTEMS: tuple[str, ...] = (
    "http",
    "inference",
    "w1",
    "models",
    "ledger",
    "daemon",
    "governance",
    "steward",
)


def _matches_filters(
    entry: dict[str, Any],
    *,
    min_rank: int,
    subsystem: str | None,
) -> bool:
    level_raw = str(entry.get("level") or "INFO").upper()
    rank = _RANK_BY_STR.get(level_raw, 20)
    if rank < min_rank:
        return False
    return subsystem is None or str(entry.get("subsystem") or "").lower() == subsystem


def _format_human(entry: dict[str, Any]) -> str:
    ts_raw = str(entry.get("ts") or "")
    ts_short = ts_raw[11:23] if len(ts_raw) >= 23 else ts_raw
    lvl = str(entry.get("level") or "INFO").ljust(7)
    sub = str(entry.get("subsystem") or "daemon").ljust(10)
    ev = str(entry.get("event") or "")
    msg = str(entry.get("message") or "")
    dur = entry.get("duration_ms")
    dur_str = f" ({dur}ms)" if dur is not None else ""
    return f"{ts_short} {lvl} [{sub}] {ev}: {msg}{dur_str}"


def _emit_entry(entry: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        typer.echo(json.dumps(entry, ensure_ascii=False))
    else:
        typer.echo(_format_human(entry))


def register(app: typer.Typer) -> None:
    """Register `dahri logs` on the root Typer app."""

    @app.command("logs")
    def cmd_logs(
        tail: Annotated[
            int,
            typer.Option("--tail", "-n", min=1, max=2000, help="Show last N matching log entries."),
        ] = 50,
        follow: Annotated[
            bool,
            typer.Option("--follow", "-f", help="Follow new log lines as they are written."),
        ] = False,
        level: Annotated[
            str | None,
            typer.Option("--level", help="Minimum level (DEBUG, INFO, WARNING, ERROR)."),
        ] = None,
        subsystem: Annotated[
            str | None,
            typer.Option(
                "--subsystem",
                help=f"Filter by subsystem ({', '.join(KNOWN_SUBSYSTEMS)}).",
            ),
        ] = None,
        as_json: Annotated[
            bool,
            typer.Option("--json", help="Output raw NDJSON lines."),
        ] = False,
    ) -> None:
        """Read or follow structured activity logs from $DAHRI_DATA_DIR/logs/dahri-debug.jsonl."""
        try:
            min_rank = _LEVEL_RANK[normalize_log_level(level)] if level else 0
        except ValidationDahriError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=2) from exc
        sub_filter = subsystem.strip().lower() if subsystem and subsystem.strip() else None

        cfg = load_config()
        log_path: Path = cfg.debug_log_path

        if not log_path.is_file():
            if not follow:
                typer.echo(
                    f"아직 디버그 로그 파일이 없어요: {log_path} (`dahri serve --debug`로 시작해 보세요)"
                )
                return
            typer.echo(f"로그 파일 생성 대기 중: {log_path} ...", err=True)

        buf: deque[dict[str, Any]] = deque(maxlen=tail)
        offset = 0
        inode_key: tuple[int, int] | None = None

        if log_path.is_file():
            st = os.stat(log_path)
            inode_key = (st.st_dev, st.st_ino)
            with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    entry = _parse_entry(raw)
                    if entry is not None and _matches_filters(
                        entry, min_rank=min_rank, subsystem=sub_filter
                    ):
                        buf.append(entry)
                offset = fh.tell()

        for entry in buf:
            _emit_entry(entry, as_json=as_json)

        if not follow:
            return

        pending = ""
        try:
            while True:
                if log_path.is_file():
                    st = os.stat(log_path)
                    cur_key = (st.st_dev, st.st_ino)
                    if cur_key != inode_key or st.st_size < offset:
                        inode_key = cur_key
                        offset = 0
                        pending = ""
                    if st.st_size > offset:
                        with log_path.open("r", encoding="utf-8", errors="replace") as fh:
                            fh.seek(offset)
                            chunk = fh.read()
                            offset = fh.tell()
                        combined = pending + chunk
                        lines = combined.splitlines(keepends=True)
                        pending = ""
                        for ln in lines:
                            if not ln.endswith("\n"):
                                pending = ln
                                break
                            entry = _parse_entry(ln)
                            if entry is not None and _matches_filters(
                                entry, min_rank=min_rank, subsystem=sub_filter
                            ):
                                _emit_entry(entry, as_json=as_json)
                time.sleep(0.25)
        except KeyboardInterrupt:
            return


__all__ = ["register"]
