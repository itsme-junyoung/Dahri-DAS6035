"""Only verified local weights can enter the synthetic candidate comparison."""

import json
from pathlib import Path

import httpx


def test_comparison_skips_similar_tags_and_remote_aliases(monkeypatch, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from evals import local_candidates

    def send(client, request, **kwargs):
        assert str(request.url).startswith("http://127.0.0.1:11434/api/")
        payload = {
            "/api/version": {"version": "1.2.3"},
            "/api/tags": {
                "models": [
                    {"name": "qwen3-vl:4b-other"},
                    {
                        "name": "qwen3.5:4b",
                        "model": "qwen3.5:4b",
                        "size": 3_000_000_000,
                        "digest": "a" * 64,
                        "details": {"format": "gguf", "quantization_level": "Q4_K_M"},
                    },
                ]
            },
            "/api/show": {
                "remote_host": "https://example.invalid",
                "details": {"format": "gguf"},
                "template": "private",
                "modelfile": "FROM /private/blobs/sha256-" + "b" * 64,
            },
        }[request.url.path]
        return httpx.Response(200, request=request, json=payload)

    monkeypatch.setattr(httpx.Client, "send", send)
    assert local_candidates.main() == 2
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output)["results"] == [
        {"model": "qwen3-vl:4b", "status": "NOT_RUN", "reason": "not_installed"},
        {"model": "qwen3.5:4b", "status": "NOT_RUN", "reason": "unverified_model"},
    ]
