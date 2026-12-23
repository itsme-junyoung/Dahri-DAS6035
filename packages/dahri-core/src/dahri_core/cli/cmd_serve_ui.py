"""Auto-discovered CLI commands: `dahri serve` and `dahri ui` (loopback nonce -> HttpOnly cookie)."""

from __future__ import annotations

import contextlib
import json
import os
import socket
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import httpx
import typer
import uvicorn

from dahri_core.api.app import create_app
from dahri_core.api.sse import SseBroadcaster
from dahri_core.config import load_config
from dahri_core.observability.debug_log import DebugLogLevel


class _ControlCenterServer(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, events: SseBroadcaster) -> None:
        super().__init__(config)
        self.events = events

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        # The launcher waits for us before WebKit disconnects. FastAPI's
        # lifespan shutdown only runs *after* Uvicorn drains HTTP streams.
        self.events.close()
        await super().shutdown(sockets)


def _open_ui_with_nonce(
    *,
    host: str,
    port: int,
    open_browser: bool = True,
) -> str:
    cfg = load_config()
    if not cfg.session_path.is_file():
        typer.echo(
            f"Session file not found at {cfg.session_path}. Start daemon with `dahri serve` first.",
            err=True,
        )
        raise typer.Exit(code=1)

    session = json.loads(cfg.session_path.read_text(encoding="utf-8"))
    token = str(session["token"])
    base_url = f"http://{host}:{port}"

    with httpx.Client(timeout=5.0, trust_env=False) as client:
        resp = client.post(
            f"{base_url}/api/v1/auth/nonce",
            headers={"Authorization": f"Bearer {token}"},
        )
        resp.raise_for_status()
        nonce = str(resp.json()["nonce"])

    bootstrap_url = f"{base_url}/api/v1/auth/bootstrap?nonce={nonce}"
    if open_browser:
        webbrowser.open(bootstrap_url)
    return bootstrap_url


def register(app: typer.Typer) -> None:
    """Register `dahri serve` and `dahri ui` on the root Typer app."""

    @app.command("serve")
    def cmd_serve(
        host: Annotated[
            str,
            typer.Option("--host", help="Loopback bind host (must remain local)."),
        ] = "127.0.0.1",
        port: Annotated[
            int,
            typer.Option("--port", help="Loopback TCP port."),
        ] = 47821,
        open_browser: Annotated[
            bool,
            typer.Option("--open", help="Open Dahri Control Center in default browser after boot."),
        ] = False,
        watch: Annotated[
            bool,
            typer.Option(
                "--watch/--no-watch",
                help="Enable live macOS FSEvents auto-watching on w1_managed_roots.",
            ),
        ] = True,
        steward: Annotated[
            bool,
            typer.Option(
                "--steward/--no-steward",
                help="Enable the Proactive Storage Steward background scheduler (저장 공간 알림).",
            ),
        ] = True,
        debug: Annotated[
            bool,
            typer.Option(
                "--debug",
                help="Enable verbose developer debug logging (DAHRI_LOG_LEVEL=DEBUG).",
            ),
        ] = False,
    ) -> None:
        """Start the Dahri loopback FastAPI server and Control Center static UI."""
        if host not in ("127.0.0.1", "localhost", "::1"):
            typer.echo("Refusing non-loopback bind host for zero-egress security.", err=True)
            raise typer.Exit(code=1)

        cfg = load_config()
        resolved_level: DebugLogLevel | None = None
        if debug:
            os.environ["DAHRI_LOG_LEVEL"] = "DEBUG"
            resolved_level = "DEBUG"
        fastapi_app = create_app(
            config=cfg,
            host=host,
            port=port,
            enable_watcher=watch,
            enable_steward=steward,
            log_level=resolved_level,
        )
        effective_level = fastapi_app.state.dahri.debug_logger.level
        typer.echo(
            f"Dahri Control Center listening on http://{host}:{port} "
            f"(log_level={effective_level}, steward={'on' if steward else 'off'}, "
            f"log_file={cfg.debug_log_path})"
        )

        if open_browser:
            def _delayed_open() -> None:
                time.sleep(0.8)
                with contextlib.suppress(Exception):
                    _open_ui_with_nonce(host=host, port=port, open_browser=True)

            threading.Thread(target=_delayed_open, daemon=True).start()

        server_config = uvicorn.Config(
            fastapi_app,
            host=host,
            port=port,
            log_level="debug" if effective_level == "DEBUG" else "info",
        )
        server = _ControlCenterServer(server_config, fastapi_app.state.dahri.broadcaster)
        with contextlib.suppress(KeyboardInterrupt):
            server.run()
        if not server.started:
            raise typer.Exit(code=3)

    @app.command("ui")
    def cmd_ui(
        host: Annotated[str, typer.Option("--host")] = "127.0.0.1",
        port: Annotated[int, typer.Option("--port")] = 47821,
        no_browser: Annotated[
            bool,
            typer.Option("--no-browser", help="Print bootstrap URL without launching browser."),
        ] = False,
    ) -> None:
        """Mint a 30s single-use nonce from session.json and open Dahri Control Center."""
        url = _open_ui_with_nonce(host=host, port=port, open_browser=not no_browser)
        typer.echo(url)

    @app.command("app")
    def cmd_app() -> None:
        """Launch the packaged native macOS Dahri.app Menu Bar + Control Center bundle."""
        repo_root = Path(__file__).resolve().parents[5]
        candidates = [
            repo_root / "dist" / "Dahri.app",
            Path.home() / "Applications" / "Dahri.app",
            Path("/Applications/Dahri.app"),
        ]
        bundle = next((c for c in candidates if c.is_dir()), None)
        if bundle is None:
            typer.echo(
                "Dahri.app bundle not found. Build it first via `make app` "
                "(or `./packages/dahri-mac-helper/scripts/build-app.sh`).",
                err=True,
            )
            raise typer.Exit(code=1)
        subprocess.run(["/usr/bin/open", str(bundle)], check=True)
        typer.echo(f"Launched {bundle}")


__all__ = ["register"]
