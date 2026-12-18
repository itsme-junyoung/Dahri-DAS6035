"""Unit tests for AppleChat wrapper against a fake helper executable."""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

from dahri_core.errors import LocalInferenceUnavailableError
from dahri_core.models.apple_chat import AppleChat

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="sandbox-exec is macOS-specific")


def _write_fake_helper(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake_helper"
    # A shebang cannot quote a virtualenv path containing spaces.
    script.with_suffix(".py").write_text(body, encoding="utf-8")
    script.write_text(f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$0.py" "$@"\n', encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.mark.asyncio
async def test_apple_chat_status_variants(tmp_path: Path) -> None:
    assert await AppleChat(None).status() == "unsupported"

    helper_ok = _write_fake_helper(
        tmp_path,
        """
import json, sys
print(json.dumps({"state": "available"}))
""",
    )
    assert await AppleChat(helper_ok).status() == "available"

    helper_bad = _write_fake_helper(tmp_path, "import sys\nsys.stdout.write('not-json')")
    assert await AppleChat(helper_bad).status() == "error"


@pytest.mark.asyncio
async def test_apple_chat_prepare_and_discard_reaps_child(tmp_path: Path) -> None:
    helper = _write_fake_helper(
        tmp_path,
        """
import json, sys
first = sys.stdin.readline().strip()
if first == "prepare":
    second = sys.stdin.readline()
    if not second:
        sys.exit(0)
    req = json.loads(second)
else:
    req = json.loads(first)
print(json.dumps({"state": "available", "text": "prepared:" + req["message"]}))
""",
    )
    chat = AppleChat(helper)
    await chat.prepare()
    proc = chat._prepared
    assert proc is not None
    assert proc.returncode is None
    pid = proc.pid

    chat.discard()
    assert chat._prepared is None
    await chat.wait_reaped()
    assert proc.returncode == 0
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


@pytest.mark.asyncio
async def test_apple_chat_discard_kill_fallback_reaps_stubborn_child(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    helper = _write_fake_helper(
        tmp_path,
        """
import sys, time
_ = sys.stdin.readline()
time.sleep(30)
""",
    )
    chat = AppleChat(helper)

    orig_reap = AppleChat._reap

    async def fast_reap(proc: asyncio.subprocess.Process) -> None:
        try:
            await asyncio.wait_for(proc.wait(), timeout=0.05)
        except TimeoutError:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()

    monkeypatch.setattr(AppleChat, "_reap", staticmethod(fast_reap))
    await chat.prepare()
    proc = chat._prepared
    assert proc is not None
    pid = proc.pid

    chat.discard()
    await chat.wait_reaped()
    assert proc.returncode is not None
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)
    assert orig_reap is not None


@pytest.mark.asyncio
async def test_apple_chat_history_pair_packing_context_truncation_and_too_long(tmp_path: Path) -> None:
    helper = _write_fake_helper(
        tmp_path,
        """
import json, sys
line = sys.stdin.readline()
if line.strip() == "prepare":
    line = sys.stdin.readline()
req = json.loads(line)
if req["message"] == "TOO_LONG":
    print(json.dumps({"state": "too_long"}))
else:
    print(json.dumps({"state": "available", "text": "**답변** " + json.dumps(req, ensure_ascii=False)}))
""",
    )
    chat = AppleChat(helper)

    # 3 pairs in history: only the last 2 pairs (4 messages) fit, and long older pair is dropped if >1200 chars.
    history = [
        {"role": "user", "text": "첫 질문"},
        {"role": "assistant", "text": "첫 답변"},
        {"role": "user", "text": "둘째 질문"},
        {"role": "assistant", "text": "둘째 답변"},
        {"role": "user", "text": "셋째 질문"},
        {"role": "assistant", "text": "셋째 답변"},
    ]
    long_proposal = "A" * 750
    reply = await chat.converse("지금 질문", history=history, proposal_context=long_proposal)
    assert "**" not in reply
    assert reply.startswith("답변 ")
    echoed = json.loads(reply.removeprefix("답변 "))
    assert echoed["message"] == "지금 질문"
    assert echoed["history"] == [
        "사용자 둘째 질문",
        "따리 둘째 답변",
        "사용자 셋째 질문",
        "따리 셋째 답변",
    ]
    assert len(echoed["proposal_context"]) == 600
    assert echoed["proposal_context"] == "A" * 600

    # Char budget (>1200) drops older pair while keeping newest pair
    oversized_history = [
        {"role": "user", "text": "X" * 700},
        {"role": "assistant", "text": "Y" * 700},
        {"role": "user", "text": "최근 질문"},
        {"role": "assistant", "text": "최근 답변"},
    ]
    reply2 = await chat.converse("질문", history=oversized_history)
    echoed2 = json.loads(reply2.removeprefix("답변 "))
    assert echoed2["history"] == ["사용자 최근 질문", "따리 최근 답변"]

    # too_long -> E_CHAT_LENGTH
    with pytest.raises(LocalInferenceUnavailableError) as exc_info:
        await chat.converse("TOO_LONG", history=[])
    assert exc_info.value.details.get("subcode") == "E_CHAT_LENGTH"
