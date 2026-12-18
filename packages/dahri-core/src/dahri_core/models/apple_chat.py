"""One short-lived, text-only session for macOS SystemLanguageModel."""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path

from dahri_core.errors import LocalInferenceUnavailableError


class AppleChat:
    def __init__(self, helper: Path | None) -> None:
        self.helper = helper
        self._lock = asyncio.Lock()
        self._prepared: asyncio.subprocess.Process | None = None
        self._expiry: asyncio.TimerHandle | None = None
        self._reap_tasks: set[asyncio.Task[None]] = set()

    async def _start(self, mode: str) -> asyncio.subprocess.Process:
        if self.helper is None:
            raise LocalInferenceUnavailableError(
                "이 Mac에서 기기 내 모델을 사용할 수 없어요.",
                details={"apple_state": "unsupported"},
            )
        return await asyncio.create_subprocess_exec(
            "/usr/bin/sandbox-exec",
            "-p",
            "(version 1)(allow default)(deny network*)(deny file-write*)",
            str(self.helper),
            "--mode",
            mode,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )

    async def _run(
        self, proc: asyncio.subprocess.Process, data: bytes, timeout: int
    ) -> dict[str, str]:
        try:
            output, _ = await asyncio.wait_for(proc.communicate(data), timeout)
            result = json.loads(output)
            if isinstance(result, dict) and proc.returncode == 0:
                return {k: v for k, v in result.items() if isinstance(v, str)}
            return {}
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    async def status(self) -> str:
        if self.helper is None:
            return "unsupported"
        try:
            result = await self._run(await self._start("apple-status"), b"", 4)
            return result.get("state", "error")
        except (TimeoutError, OSError, ValueError):
            return "error"

    def discard(self) -> None:
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None
        proc = self._prepared
        self._prepared = None
        if proc is None:
            return
        if proc.stdin is not None and not proc.stdin.is_closing():
            with contextlib.suppress(OSError):
                proc.stdin.close()  # EOF ends the helper without sending any text.
        if proc.returncode is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            task = loop.create_task(self._reap(proc))
            self._reap_tasks.add(task)
            task.add_done_callback(self._reap_tasks.discard)

    @staticmethod
    async def _reap(proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is not None:
            return
        try:
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        except TimeoutError:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    return
                await proc.wait()
        except ProcessLookupError:
            pass

    async def wait_reaped(self) -> None:
        if self._reap_tasks:
            await asyncio.gather(*list(self._reap_tasks), return_exceptions=True)

    async def prepare(self) -> None:
        if self._lock.locked() or self.helper is None:
            return
        async with self._lock:
            if self._prepared and self._prepared.returncode is None:
                return
            self.discard()
            proc = await self._start("apple-chat")
            assert proc.stdin is not None
            proc.stdin.write(b"prepare\n")
            self._prepared = proc
            self._expiry = asyncio.get_running_loop().call_later(15, self.discard)

    async def converse(
        self,
        message: str,
        *,
        history: list[dict[str, str]],
        proposal_context: str | None = None,
    ) -> str:
        # Only pass short, complete turns. Keep the user's current request intact.
        past: list[str] = []
        for end in range(len(history), max(1, len(history) - 4), -2):
            question, answer = history[end - 2 : end]
            if question["role"] != "user" or answer["role"] != "assistant":
                break
            pair = ["사용자 " + question["text"], "따리 " + answer["text"]]
            if sum(map(len, pair + past)) > 1200:
                break
            past[:0] = pair
        body: dict[str, object] = {"message": message, "history": past}
        if proposal_context:
            body["proposal_context"] = proposal_context[:600]
        payload = json.dumps(body, ensure_ascii=False).encode()
        async with self._lock:
            proc, self._prepared = self._prepared, None
            self.discard()
            if proc is None or proc.returncode is not None:
                proc = await self._start("apple-chat")
            result = await self._run(proc, payload + b"\n", 35)
        if result.get("state") == "too_long":
            raise LocalInferenceUnavailableError(
                "질문이 너무 길어요.", details={"subcode": "E_CHAT_LENGTH"}
            )
        if result.get("state") != "available" or not result.get("text", "").strip():
            apple_state = result.get("state") or "error"
            raise LocalInferenceUnavailableError(
                "Apple 모델의 응답을 확인하지 못했어요.",
                details={"apple_state": apple_state},
            )
        return result["text"].replace("**", "").strip()
