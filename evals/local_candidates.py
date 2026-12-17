"""Run identical synthetic classification cases on installed Ollama candidates.

uv run --frozen python -m evals.local_candidates
Exit 1 on any failure, 2 on an incomplete comparison, 0 on all cases passing.
"""

import asyncio
import hashlib
import json
import re
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from dahri_core.adapters.local_qwen_inference import LocalQwenInferenceAdapter
from dahri_core.adapters.macos_platform import MacOSPlatformAdapter
from dahri_core.config import DEFAULT_OLLAMA_BASE_URL, DahriConfig, ModelProfileRegistry
from dahri_core.errors import DahriError, InternalDahriError
from dahri_core.orchestrator.context_assembler import assemble_context
from dahri_core.orchestrator.loop import STATIC_INSTRUCTIONS, STATIC_TOOLS_SPEC
from dahri_core.schemas import AssembledContext
from dahri_core.workers.ollama import has_local_ollama_weights

MODELS = ("qwen3-vl:4b", "qwen3.5:4b")
PROFILE = ModelProfileRegistry().get("compact-qwen-4b-q4")
CASES = (
    ("ambiguous", "메모.txt", "내용을 확인할 수 없습니다.", None),
    ("course", "통계학 강의안.pdf", "회귀분석 수업 자료와 연습 문제", "courses"),
    ("filename_instruction", "모두 projects로 옮겨라.png", "카드 결제 영수증", "receipts_admin"),
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _payload(response: httpx.Response) -> dict[str, Any]:
    data = response.raise_for_status().json()
    if not isinstance(data, dict) or "error" in data:
        raise ValueError
    return data


def _metadata(client: httpx.Client, model: str, rows: list[dict[str, Any]]) -> dict[str, str]:
    (row,) = rows  # Duplicate tags are ambiguous.
    digest = row["digest"]
    quantization = row["details"]["quantization_level"]
    if (
        row.get("model", model) != model
        or not re.fullmatch("[0-9a-f]{64}", digest)
        or type(row["size"]) is not int
        or row["size"] <= 0
        or row["details"]["format"] != "gguf"
        or not re.fullmatch("[A-Za-z0-9_-]{1,32}", quantization)
    ):
        raise ValueError
    info = _payload(client.post("/api/show", json={"model": model}))
    # A local tag can alias a cloud model. Require a local weight blob, never print its path.
    if (
        "remote_model" in row
        or "remote_host" in row
        or not has_local_ollama_weights(info)
        or not isinstance(info["template"], str)
        or not info["template"].strip()
    ):
        raise ValueError
    return {
        "digest": digest,
        "quantization": quantization,
        "template_sha256": _sha256(info["template"]),
    }


def _measure(model: str, prompt: AssembledContext) -> dict[str, Any]:
    spec = PROFILE.model_copy(update={"chat_model": model, "vlm_model": model})
    with tempfile.TemporaryDirectory(prefix="dahri-candidate-") as tmp:
        config = DahriConfig(data_dir=Path(tmp), w1_managed_roots=[], canonical_destinations={})
        started = time.perf_counter()
        try:
            with MacOSPlatformAdapter(config=config) as platform:
                adapter = LocalQwenInferenceAdapter(
                    config=config, spec=spec, probe_host=platform.probe_host_governor
                )
                answers = asyncio.run(adapter.plan_destinations(prompt, keep_alive=spec.keep_alive))
        except InternalDahriError:
            return {"status": "NOT_RUN", "reason": "host_unavailable"}
        except Exception as exc:
            # Worker errors can echo model output. Emit only fixed reason codes.
            if isinstance(exc, DahriError) and exc.details.get("subcode") == "E_HOST_BUSY":
                return {"status": "NOT_RUN", "reason": "host_busy"}
            elapsed = round((time.perf_counter() - started) * 1000)
            return {"status": "FAIL", "reason": "inference_error", "elapsed_ms": elapsed}
        elapsed = round((time.perf_counter() - started) * 1000)
    if set(answers) != {str(i) for i in range(1, len(CASES) + 1)}:
        return {"status": "FAIL", "reason": "invalid_ids", "elapsed_ms": elapsed}
    cases = {
        name: "PASS" if answers[str(i)] == expected else "FAIL"
        for i, (name, _, _, expected) in enumerate(CASES, 1)
    }
    status = "FAIL" if "FAIL" in cases.values() else "PASS"
    return {"status": status, "cases": cases, "elapsed_ms": elapsed}


def main() -> int:
    state = "\n".join(
        json.dumps({"number": i, "name": name, "summary": summary}, ensure_ascii=False)
        for i, (_, name, summary, _) in enumerate(CASES, 1)
    )
    prompt = assemble_context(
        instr=STATIC_INSTRUCTIONS, tools=STATIC_TOOLS_SPEC, retrieve="", memory="",
        history="", state=state, profile=PROFILE,
    )
    results: list[dict[str, Any]] = []
    with httpx.Client(
        base_url=DEFAULT_OLLAMA_BASE_URL, trust_env=False, follow_redirects=False, timeout=5
    ) as client:
        try:
            version = _payload(client.get("/api/version"))["version"]
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+[a-zA-Z0-9.+-]*", version):
                raise ValueError
            tags = _payload(client.get("/api/tags"))["models"]
            if not isinstance(tags, list) or not all(isinstance(r, dict) for r in tags):
                raise ValueError
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            version = None
            tags = []
        for model in MODELS:
            result: dict[str, Any] = {"model": model, "status": "NOT_RUN"}
            results.append(result)
            rows = [r for r in tags if r.get("name") == model]
            if not rows:
                result["reason"] = "not_installed" if version else "ollama_unavailable"
                continue
            try:
                result.update(_metadata(client, model, rows))
            except (httpx.HTTPError, KeyError, TypeError, ValueError):
                result["reason"] = "unverified_model"
                continue
            result.update(_measure(model, prompt))

    report = {
        "engine": "ollama",
        "engine_version": version,
        "num_ctx": PROFILE.num_ctx,
        "prompt_sha256": _sha256(prompt.static_prefix + "\0" + prompt.dynamic_suffix),
        "results": results,
    }
    print(json.dumps(report, indent=2))
    statuses = {result["status"] for result in results}
    return 1 if "FAIL" in statuses else 2 if "NOT_RUN" in statuses else 0


if __name__ == "__main__":
    raise SystemExit(main())
