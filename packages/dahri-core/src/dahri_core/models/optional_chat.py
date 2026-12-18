"""The opt-in conversation pack is private to Dahri, including Ollama's home and model store."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import socket
import tarfile
import tempfile
from pathlib import Path

import httpx

from dahri_core.config import DahriConfig, ModelProfileRegistry
from dahri_core.errors import LocalInferenceUnavailableError
from dahri_core.schemas import ModelProfileSpec

CHAT_MODEL = "qwen3.5:4b"
_VERSION = "0.40.22"
_ARCHIVE = f"https://github.com/ollama/ollama/releases/download/v{_VERSION}/ollama-darwin.tgz"
_SHA256 = "52d17a0e4611b998c30aab437361a93503e0a9d0c9dc89e8f7eec21794aaa042"


def _extract(archive: Path, directory: Path) -> None:
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != _SHA256:
            raise ValueError("실행 파일의 무결성을 확인하지 못했어요.")
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(directory, filter="data")
    if not os.access(directory / "ollama", os.X_OK):
        raise ValueError("실행 파일을 찾을 수 없어요.")


class OptionalChat:
    def __init__(self, config: DahriConfig) -> None:
        self.root = config.data_dir / "local-chat"
        self.engine = self.root / ("ollama-" + _VERSION)
        self.models = self.root / "models"
        self._proc: asyncio.subprocess.Process | None = None
        self._url = ""
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    @property
    def installed(self) -> bool:
        manifest = self.models / "manifests/registry.ollama.ai/library/qwen3.5/4b"
        if not os.access(self.engine / "ollama", os.X_OK):
            return False
        # A partial download or a different distribution must still offer retry.
        try:
            meta = json.loads(manifest.read_bytes())
            return (
                isinstance(meta, dict)
                and meta.get("runner") == "llamacpp"
                and meta.get("format") == "gguf"
                and bool(meta.get("layers"))
                and all(
                    (self.models / "blobs" / layer["digest"].replace(":", "-")).stat().st_size
                    == layer["size"]
                    for layer in [meta["config"], *meta["layers"]]
                )
            )
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False

    async def install_engine(self) -> None:
        # Only called from an explicit, authenticated download request.
        if platform.system() != "Darwin" or platform.machine() != "arm64":
            raise ValueError("Qwen3.5 4B는 Apple Silicon Mac에서만 사용할 수 있어요.")
        self.root.mkdir(mode=0o700, exist_ok=True)
        if shutil.disk_usage(self.root).free < 4_500_000_000:
            raise ValueError("여유 공간이 4.5GB 이상 필요해요.")
        if (self.engine / "ollama").is_file():
            return
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            archive = Path(tmp, "runtime.tgz")
            unpacked = Path(tmp, "engine")
            async with (
                httpx.AsyncClient(trust_env=False, follow_redirects=True, timeout=45) as client,
                client.stream("GET", _ARCHIVE) as response,
            ):
                response.raise_for_status()
                with archive.open("wb") as target:
                    async for chunk in response.aiter_bytes(256 * 1024):
                        target.write(chunk)
                        if target.tell() > 193_525_367:
                            raise ValueError("예상한 실행 파일 크기를 초과했어요.")
            await asyncio.to_thread(_extract, archive, unpacked)
            unpacked.rename(self.engine)

    async def endpoint(self) -> str:
        async with self._lock:
            if self._proc and self._proc.returncode is None:
                return self._url
            binary = self.engine / "ollama"
            if not binary.is_file():
                raise LocalInferenceUnavailableError("먼저 Qwen3.5 4B를 다운로드해 주세요.")
            with socket.socket() as reservation:
                reservation.bind(("127.0.0.1", 0))
                host = f"127.0.0.1:{reservation.getsockname()[1]}"
            self._url = "http://" + host
            self._proc = await asyncio.create_subprocess_exec(
                str(binary),
                "serve",
                cwd=self.root,
                env={
                    "PATH": "/usr/bin:/bin",
                    "HOME": str(self.root),
                    "OLLAMA_HOST": host,
                    "OLLAMA_MODELS": str(self.models),
                    "OLLAMA_NO_CLOUD": "1",
                    "OLLAMA_NUM_PARALLEL": "1",
                    "OLLAMA_MAX_LOADED_MODELS": "1",
                    "OLLAMA_KEEP_ALIVE": "60s",
                },
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=1) as client:
                    for _ in range(50):
                        if self._proc.returncode is not None:
                            break
                        try:
                            response = await client.get(self._url + "/api/version")
                            if response.is_success and response.json().get("version") == _VERSION:
                                return self._url
                        except httpx.HTTPError:
                            pass
                        await asyncio.sleep(0.12)
                raise LocalInferenceUnavailableError("따리의 대화 엔진을 시작하지 못했어요.")
            except BaseException:
                await self.close()
                raise

    def profile(self) -> ModelProfileSpec:
        """Describe the pack without probing other servers or starting the runner."""
        preset = ModelProfileRegistry().get("compact-qwen-4b-q4")
        return preset.model_copy(
            update={
                "base_url": self._url if self.running else "",
                "chat_model": CHAT_MODEL,
                "vlm_model": CHAT_MODEL,
                "embed_model": None,
                "embed_backend": None,
                "embed_base_url": None,
                "keep_alive": "60s",
            }
        )

    async def spec(self) -> ModelProfileSpec:
        if not self.installed:
            raise LocalInferenceUnavailableError("먼저 Qwen3.5 4B를 다운로드해 주세요.")
        return self.profile().model_copy(update={"base_url": await self.endpoint()})

    async def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except TimeoutError:
                proc.kill()
                await proc.wait()
