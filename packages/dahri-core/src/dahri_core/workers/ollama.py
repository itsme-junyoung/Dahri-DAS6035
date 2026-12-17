"""Ollama model checks shared by provisioning, inference and synthetic evaluations."""

import re


def is_ollama_cloud_model(name: str) -> bool:
    """Reject explicit cloud tags even though the Ollama server itself is on loopback."""
    return name.strip().lower().removesuffix(":latest").endswith((":cloud", "-cloud"))


def has_local_ollama_weights(info: object) -> bool:
    """A tag can alias a remote model. Require a local GGUF and optional vision projector."""
    if not isinstance(info, dict) or {"error", "remote_model", "remote_host"}.intersection(info):
        return False
    details, modelfile = info.get("details"), info.get("modelfile")
    if (
        not isinstance(details, dict)
        or details.get("format") != "gguf"
        or not isinstance(modelfile, str)
    ):
        return False
    # Count even malformed FROM directives so they cannot hide alongside a valid source.
    sources = [line for line in modelfile.splitlines() if re.match(r"\s*FROM\b", line, re.I)]
    if len(sources) not in (1, 2):
        return False
    for source in sources:
        if not re.fullmatch(r"FROM /[^:\\\x00-\x1f]+/blobs/sha256-[0-9a-f]{64}", source):
            return False
        if any(part in {"", ".", ".."} for part in source.split("/")):
            return False
    if len(sources) == 1:
        return True

    projector = info.get("projector_info")
    return (
        sources[0] != sources[1]
        and sources[0].rsplit("/", 1)[0] == sources[1].rsplit("/", 1)[0]
        and details.get("runner") == "llamacpp"
        and isinstance(info.get("capabilities"), list)
        and "vision" in info["capabilities"]
        and isinstance(projector, dict)
        and projector.get("general.type") == "mmproj"
        and projector.get("general.architecture") == "clip"
        and projector.get("clip.has_vision_encoder") is True
    )
