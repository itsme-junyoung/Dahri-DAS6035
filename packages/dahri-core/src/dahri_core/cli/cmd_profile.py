"""Report the private Qwen installation without starting a model."""

from __future__ import annotations

import json
from typing import Annotated

import typer

from dahri_core.config import load_config
from dahri_core.models.manager import LocalModelManager


def register(app: typer.Typer) -> None:
    profile_app = typer.Typer(name="profile", help="Check Qwen3.5 4B.", no_args_is_help=True)

    @profile_app.command("list")
    def cmd_profile_list(
        json_output: Annotated[bool, typer.Option("--json")] = False,
    ) -> None:
        status = LocalModelManager().pack_status(load_config())
        if json_output:
            typer.echo(json.dumps(status.model_dump(mode="json"), ensure_ascii=False, indent=2))
            return
        state = "사용 중" if status.active_chat_model_ready else (
            "다운로드 필요" if status.active_missing_models else "사용 안 함"
        )
        typer.echo(f"Qwen3.5 4B · {state} · 설정 → AI 모델")

    app.add_typer(profile_app, name="profile")
