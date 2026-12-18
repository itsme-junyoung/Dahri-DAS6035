"""Exercise the worker's NDJSON contract against synthetic local engine replies."""

import io
import json
import sys

import httpx
import pytest

from dahri_core.config import ModelProfileRegistry
from dahri_core.workers import inference_worker

SYNTHETIC_OPENAI_PROFILE = {
    "backend": "openai_compat_local",
    "base_url": "http://127.0.0.1:8000/v1",
    "chat_model": "Qwen3.5-test",
}
MODEL = "FROM /private/blobs/sha256-" + "b" * 64
PROJECTOR = "FROM /private/blobs/sha256-" + "c" * 64
LOCAL_INFO = {"details": {"format": "gguf"}, "modelfile": MODEL}
VISION_INFO = {
    "details": {"format": "gguf", "runner": "llamacpp"},
    "capabilities": ["completion", "vision"],
    "modelfile": f"{MODEL}\n{PROJECTOR}",
    "projector_info": {"general.type": "mmproj", "general.architecture": "clip", "clip.has_vision_encoder": True},
}


@pytest.fixture
def worker(monkeypatch, capsys, tmp_path):
    jpeg = tmp_path / "synthetic.jpg"
    jpeg.write_bytes(b"synthetic")

    def invoke(
        op, reply, *, profile_id="compact-qwen-4b-q4", overrides=None, info=LOCAL_INFO, **params
    ):
        requests = []
        shows = []

        def send(client, request, **kwargs):
            requests.append(json.loads(request.content))
            if request.url.path == "/api/show":
                shows.append(str(request.url))
                return httpx.Response(200, request=request, json=info)
            return httpx.Response(200, request=request, json=reply)

        monkeypatch.setattr(httpx.Client, "send", send)
        profile = ModelProfileRegistry().get(profile_id).model_dump()
        profile.update(overrides or {})
        request = {"req_id": "1", "op": op, "profile": profile, "jpeg_path": str(jpeg), **params}
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(request) + "\n"))
        assert inference_worker.main() == 0
        if shows:
            base = profile["embed_base_url" if op == "embed" else "base_url"]
            assert shows == [f"{base}/api/show"]
        return json.loads(capsys.readouterr().out), requests

    return invoke


@pytest.mark.parametrize(
    ("op", "params", "reply"),
    [
        (
            "plan_batch",
            {"static_prefix": "분류", "dynamic_suffix": "1. 강의.pdf"},
            {
                "message": {"content": '{"destinations":{"1":"courses"}}'},
                "done": True,
                "done_reason": "length",
            },
        ),
        (
            "plan_batch",
            {"static_prefix": "분류", "dynamic_suffix": "1. 강의.pdf"},
            {
                "choices": [
                    {
                        "message": {"content": '{"destinations":{"1":null}}'},
                        "finish_reason": "length",
                    }
                ]
            },
        ),
        (
            "extract_untrusted",
            {"wrapped_xml": "<untrusted_file_data>수업</untrusted_file_data>"},
            {"message": {"content": '{"summary_ko":"초안"}'}, "done": False},
        ),
        (
            "conversation",
            {"message": "안녕"},
            {"message": {"content": "잘린 답변"}, "done": True, "done_reason": "length"},
        ),
        ("describe_image_1280px", {}, {"message": {"content": "<think>미완성"}, "done": True}),
    ],
)
def test_worker_rejects_unfinished_generations(worker, op, params, reply):
    overrides = SYNTHETIC_OPENAI_PROFILE if "choices" in reply else None
    result, _ = worker(op, reply, overrides=overrides, **params)
    assert not result["ok"] and result["error_code"] == "E_VALIDATION_ERROR"
    assert "result" not in result


VALID_REPLIES = [
    (
        "plan_batch",
        {"static_prefix": "분류", "dynamic_suffix": "1. 강의.pdf"},
        '{"destinations":{"1":"courses"}}',
    ),
    (
        "extract_untrusted",
        {"wrapped_xml": "<untrusted_file_data>수업</untrusted_file_data>"},
        '{"title_hint":"수업","summary_ko":"수업 자료"}',
    ),
    ("conversation", {"message": "안녕"}, "안녕하세요."),
    ("describe_image_1280px", {}, "강의 화면입니다."),
]


@pytest.mark.parametrize(("op", "params", "answer"), VALID_REPLIES)
def test_worker_limits_each_task_and_keeps_file_content_out_of_instructions(
    worker, op, params, answer
):
    reply = {"message": {"content": "<think>초안</think>" + answer}, "done": True}
    result, [_, body] = worker(op, reply, **params)
    assert result["ok"]
    system, user = body["messages"]
    assert system["role"] == "system" and user["role"] == "user"
    assert "승인할 권한이 없습니다" in system["content"] and "근거" in system["content"]
    assert (
        "강의.pdf" not in system["content"] and "<untrusted_file_data>수업" not in system["content"]
    )
    assert body["think"] is False
    assert 0 < body["options"]["num_predict"] <= 1024
    if op in {"plan_batch", "extract_untrusted"}:
        assert result["result"] == json.loads(answer) and body["format"] == "json"
    else:
        assert result["result"] == answer and "format" not in body


def test_worker_uses_engine_specific_generation_controls(worker):
    reply = {"choices": [{"message": {"content": "안녕하세요."}, "finish_reason": "stop"}]}
    result, [omlx] = worker(
        "conversation", reply, overrides=SYNTHETIC_OPENAI_PROFILE, message="안녕"
    )
    assert result["ok"] and omlx["chat_template_kwargs"] == {"enable_thinking": False}
    assert 0 < omlx["max_tokens"] < 1024
    result, [_, ollama] = worker(
        "conversation",
        {"done": True, "message": {"content": "네."}},
        profile_id="edge-qwen-2b-q4",
        message="안녕",
    )
    assert result["ok"] and ollama["think"] is False


@pytest.mark.parametrize(("op", "params", "answer"), VALID_REPLIES)
def test_worker_rejects_generation_at_output_cap_even_without_stop_reason(
    worker, op, params, answer
):
    reply = {"done": True, "message": {"content": answer}}
    result, [_, body] = worker(
        op, reply, overrides={"context_budget": {"output_reserve": 64}}, **params
    )
    assert result["ok"] and body["options"]["num_predict"] == 64
    result, _ = worker(
        op,
        {**reply, "eval_count": 64},
        overrides={"context_budget": {"output_reserve": 64}},
        **params,
    )
    assert not result["ok"] and "result" not in result


def test_worker_keeps_current_korean_request_and_only_complete_recent_exchanges(worker):
    reply = {"done": True, "message": {"content": "네."}}
    recent = [
        {"role": "user", "text": "무엇을 할 수 있나요?"},
        {"role": "assistant", "text": "검색합니다."},
    ]
    history = [
        {"role": "user", "text": "가" * 900},
        {"role": "assistant", "text": "과거 답"},
    ] + recent
    current = "다" * 650 + "두 번째만, 이름은 그대로"
    result, [_, body] = worker("conversation", reply, message=current, history=history)
    assert result["ok"]
    assert "한글" in body["messages"][0]["content"]
    assert [m["content"] for m in body["messages"][1:]] == [
        "무엇을 할 수 있나요?",
        "검색합니다.",
        current,
    ]


@pytest.mark.parametrize(
    ("op", "params"),
    [
        ("conversation", {"message": "가" * 1900 + "이름 유지"}),
        (
            "plan_batch",
            {"static_prefix": "분류", "dynamic_suffix": "강의\n" * 700 + "마지막은 제외"},
        ),
        ("extract_untrusted", {"wrapped_xml": "수업 화면" * 600}),
    ],
)
def test_worker_defers_oversize_required_input_before_engine_call(worker, op, params):
    result, requests = worker(op, {}, **params)
    assert requests == [] and not result["ok"] and result["error_code"] == "E_VALIDATION_ERROR"


@pytest.mark.parametrize(
    ("op", "params", "model_field", "reply"),
    [
        ("embed", {"texts": ["시험"]}, "embed_model", {"embeddings": [[0.25]]}),
        (
            "conversation",
            {"message": "안녕"},
            "chat_model",
            {"done": True, "message": {"content": "네."}},
        ),
    ],
)
def test_worker_only_accepts_the_requested_local_model(worker, op, params, model_field, reply):
    for remote in ("example:cloud", "example:4b-cloud"):
        result, requests = worker(op, reply, overrides={model_field: remote}, **params)
        assert not requests and not result["ok"]
    for reported, ok in (("example:latest", True), ("example:other", False)):
        result, _ = worker(
            op, {**reply, "model": reported}, overrides={model_field: "example"}, **params
        )
        assert result["ok"] is ok


def test_worker_accepts_a_local_gguf_with_a_separate_vision_projector(worker):
    reply = {"done": True, "message": {"content": "네."}}
    result, _ = worker("conversation", reply, info=VISION_INFO, message="안녕")
    assert result["ok"] and result["result"] == "네."


@pytest.mark.parametrize(
    "override",
    [
        {"modelfile": f"{MODEL}\n{MODEL}"},
        {"modelfile": f"{MODEL}\n{PROJECTOR.replace('/private/', '/other/')}"},
        {"modelfile": VISION_INFO["modelfile"].replace("/private/", "//server/")},
        {"modelfile": VISION_INFO["modelfile"].replace("/private/", "/private/../")},
        {"modelfile": f"{MODEL}\n{PROJECTOR[:-1]}"},
        {"modelfile": f"{MODEL}\nFROM alias"},
        {"modelfile": f"{MODEL}\n{PROJECTOR}\n from\talias"},
        {"modelfile": f"{MODEL}\n{PROJECTOR}\nFROM"},
        {"modelfile": f"{MODEL}\n{PROJECTOR}\n{MODEL}"},
        {"projector_info": None},
        {"projector_info": {"general.architecture": "clip", "clip.has_vision_encoder": 1}},
        {"projector_info": {"clip.has_vision_encoder": True}},
        {"remote_model": "alias"},
        {"remote_host": "example.invalid"},
        {"error": "unknown"},
    ],
)
def test_worker_withholds_content_for_unverified_gguf_pairs(worker, override):
    result, requests = worker(
        "conversation",
        {},
        overrides={"chat_model": "example"},
        message="private",
        info={**VISION_INFO, **override},
    )
    assert requests == [{"model": "example"}]
    assert not result["ok"] and "private" not in str(result)


@pytest.mark.parametrize(
    ("op", "params", "field", "info"),
    [
        ("embed", {"texts": ["private"]}, "embed_model", {**LOCAL_INFO, "remote_model": "alias"}),
        (
            "describe_image_1280px",
            {},
            "vlm_model",
            {**LOCAL_INFO, "remote_host": "example.invalid"},
        ),
        ("conversation", {"message": "private"}, "chat_model", {"error": "unknown"}),
        (
            "conversation",
            {"message": "private"},
            "chat_model",
            {**LOCAL_INFO, "modelfile": "FROM alias"},
        ),
        ("conversation", {"message": "private"}, "chat_model", {**LOCAL_INFO, "details": None}),
        ("conversation", {"message": "private"}, "chat_model", []),
    ],
)
def test_worker_only_sends_model_name_until_local_weights_are_confirmed(
    worker, op, params, field, info
):
    overrides = {
        field: "example",
        "base_url": "http://127.0.0.1:11439",
        "embed_base_url": "http://localhost:11437",
    }
    result, requests = worker(op, {}, overrides=overrides, info=info, **params)
    assert requests == [{"model": "example"}]
    assert not result["ok"] and "private" not in str(result)


def test_worker_accepts_only_a_verified_local_vision_pair(worker):
    model = LOCAL_INFO["modelfile"]
    projector = "FROM /private/blobs/sha256-" + "c" * 64
    pair = {
        "details": {"format": "gguf", "runner": "llamacpp"},
        "modelfile": f"{model}\n{projector}",
        "projector_info": {"general.type": "mmproj", "general.architecture": "clip", "clip.has_vision_encoder": True},
        "capabilities": ["completion", "vision"],
    }
    reply = {"done": True, "message": {"content": "확인"}}
    result, requests = worker("conversation", reply, message="확인", info=pair)
    assert result["ok"] and len(requests) == 2

    for change in (
        {"remote_host": "example.invalid"},
        {"remote_model": "alias"},
        {"details": {"format": "safetensors", "runner": "mlx"}},
        {"projector_info": {}},
        {"projector_info": {"general.type": "model", "clip.has_vision_encoder": True}},
        {"capabilities": ["completion"]},
        {"details": {"format": "gguf", "runner": "mlx"}},
        {"projector_info": {**pair["projector_info"], "general.architecture": "other"}},
        {"projector_info": {**pair["projector_info"], "general.type": "model"}},
        {"modelfile": f"{model}\nFROM alias"},
        {"modelfile": f"{model}\n  from alias"},
        {"modelfile": f"{model}\n{model}"},
        {"modelfile": f"{model}\n{projector.replace('/private/', '/other/')}"},
        {"modelfile": f"{model}\n{projector}\n{model}"},
    ):
        result, requests = worker("conversation", reply, message="private", info={**pair, **change})
        assert not result["ok"] and len(requests) == 1
        assert set(requests[0]) == {"model"}


def test_worker_rejects_different_omlx_conversion(worker):
    reply = {
        "model": "Qwen3.5-other",
        "choices": [{"message": {"content": "네."}, "finish_reason": "stop"}],
    }
    result, _ = worker("conversation", reply, overrides=SYNTHETIC_OPENAI_PROFILE, message="안녕")
    assert not result["ok"]


@pytest.mark.parametrize("model", [None, "", "qwen3.5:27b", "other-27B-Q4"])
def test_worker_rejects_missing_or_retired_models_before_http(worker, model):
    result, requests = worker("conversation", {}, overrides={"chat_model": model}, message="안녕")
    assert not result["ok"] and not requests
