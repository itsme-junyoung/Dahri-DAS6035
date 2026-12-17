"""Auto-discovered CLI commands: `dahri profile list` and `dahri profile use`."""

from __future__ import annotations

import asyncio
import json
from typing import Annotated, Literal, cast

import typer

from dahri_core.config import InferenceOverrides, load_config, update_profile_config
from dahri_core.errors import ValidationDahriError
from dahri_core.models.manager import PROFILE_DESCRIPTIONS_KO, LocalModelManager
from dahri_core.schemas import InferenceBackendKind, ModelProfileId

VALID_TARGETS: frozenset[str] = frozenset(
    {
        "auto",
        "workstation-qwen38-q4",
        "balanced-qwen-8b-q4",
        "compact-qwen-4b-q4",
        "edge-qwen-2b-q4",
    }
)


def register(app: typer.Typer) -> None:
    """Register `dahri profile list|use` on the root Typer app."""
    profile_app = typer.Typer(
        name="profile",
        help="Inspect and switch local Qwen model profiles or per-profile models.",
        no_args_is_help=True,
    )

    @profile_app.command("list")
    def cmd_profile_list(
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output profile catalog as JSON."),
        ] = False,
    ) -> None:
        """List all 4 local Qwen profiles, resolved models, and selection on the next launch."""
        cfg = load_config()
        status = asyncio.run(LocalModelManager().inspect_status(cfg, quick=True))
        specs = [item.spec for item in status.profiles]
        active = status.active_spec

        payload = {
            "configured_profile": cfg.model_profile or "auto",
            **status.selection(),
            "selection_scope": "next_start",
            "profiles": [
                {
                    **spec.model_dump(mode="json"),
                    "is_active": spec.profile_id == active.profile_id,
                    "description_ko": PROFILE_DESCRIPTIONS_KO[spec.profile_id],
                }
                for spec in specs
            ],
        }
        if json_output:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return

        typer.echo(f"Recommended: {status.recommended_model} · {status.recommendation_reason}")
        typer.echo(
            f"Selection: {status.selection_source} | Configured: {payload['configured_profile']} | Next start: {active.profile_id} "
            f"({active.backend} / {active.chat_model} / num_ctx={active.num_ctx})"
        )
        for spec in specs:
            marker = "*" if spec.profile_id == active.profile_id else " "
            typer.echo(
                f" {marker} {spec.profile_id:22s} | {spec.backend:19s} | "
                f"{spec.chat_model:38s} | ctx={spec.num_ctx} | keep_alive={spec.keep_alive:3s} | "
                f"{PROFILE_DESCRIPTIONS_KO[spec.profile_id]}"
            )

    @profile_app.command("use")
    def cmd_profile_use(
        target: Annotated[
            str,
            typer.Argument(
                help="Profile ID (`balanced-qwen-8b-q4`, `compact-qwen-4b-q4`, `workstation-qwen38-q4`, `edge-qwen-2b-q4`) or `auto`.",
            ),
        ],
        backend: Annotated[
            InferenceBackendKind | None,
            typer.Option("--backend", help="Override backend (`ollama_local` or `openai_compat_local`)."),
        ] = None,
        base_url: Annotated[
            str | None,
            typer.Option("--base-url", help="Override loopback base URL."),
        ] = None,
        chat_model: Annotated[
            str | None,
            typer.Option("--chat-model", "--model", help="Override chat model for this profile."),
        ] = None,
        vlm_model: Annotated[
            str | None,
            typer.Option("--vlm-model", help="Override VLM model for this profile (defaults to --chat-model if set)."),
        ] = None,
        embed_model: Annotated[
            str | None,
            typer.Option("--embed-model", help="Override embedding model for this profile."),
        ] = None,
        num_ctx: Annotated[
            int | None,
            typer.Option("--num-ctx", help="Override context window (4096 or 8192)."),
        ] = None,
        keep_alive: Annotated[
            str | None,
            typer.Option("--keep-alive", help="Override Ollama keep_alive (e.g. 60s, 5m, 10m)."),
        ] = None,
        reset_overrides: Annotated[
            bool,
            typer.Option("--reset-overrides", help="Clear saved per-profile model overrides for this profile."),
        ] = False,
        json_output: Annotated[
            bool,
            typer.Option("--json", help="Output updated profile state as JSON."),
        ] = False,
    ) -> None:
        """Select active profile (or `auto`) and optionally customize its model in config.toml."""
        if target not in VALID_TARGETS:
            typer.echo(
                f"Invalid profile {target!r}. Expected one of: {', '.join(sorted(VALID_TARGETS))}",
                err=True,
            )
            raise typer.Exit(code=2)
        if num_ctx is not None and num_ctx not in (4096, 8192):
            typer.echo("Invalid --num-ctx: expected 4096 or 8192.", err=True)
            raise typer.Exit(code=2)

        effective_vlm = vlm_model if vlm_model is not None else chat_model
        override: InferenceOverrides | None = None
        if any(
            val is not None
            for val in (backend, base_url, chat_model, effective_vlm, embed_model, num_ctx, keep_alive)
        ):
            override = InferenceOverrides(
                backend=backend,
                base_url=base_url,
                chat_model=chat_model,
                vlm_model=effective_vlm,
                embed_model=embed_model,
                num_ctx=cast(Literal[4096, 8192] | None, num_ctx),
                keep_alive=keep_alive,
            )

        try:
            updated = update_profile_config(
                profile_id=cast(ModelProfileId | Literal["auto"], target),
                override=override,
                reset_overrides=reset_overrides,
            )
        except ValidationDahriError as exc:
            raise typer.BadParameter(exc.message, param_hint=exc.param) from exc
        status = asyncio.run(LocalModelManager().inspect_status(updated, quick=True))
        active = status.active_spec
        payload = {
            "config_path": str(updated.config_path),
            "configured_profile": updated.model_profile or "auto",
            **status.selection(),
            "selection_scope": "next_start",
            "active_spec": active.model_dump(mode="json"),
        }
        if json_output:
            typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))
            return
        typer.echo(
            f"Saved profile={payload['configured_profile']} -> next start={active.profile_id} ({status.selection_source}) "
            f"({active.backend} / {active.chat_model} / num_ctx={active.num_ctx} / keep_alive={active.keep_alive})"
        )

    app.add_typer(profile_app, name="profile")


__all__ = ["PROFILE_DESCRIPTIONS_KO", "register"]
