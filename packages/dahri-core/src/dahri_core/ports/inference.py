"""Port P2: InferenceAdapter Protocol and deterministic FakeInferenceAdapter."""

from __future__ import annotations

import hashlib
from typing import Protocol, runtime_checkable

from dahri_core.config import DahriConfig, ModelProfileRegistry
from dahri_core.schemas import (
    ActionBatchPlan,
    AssembledContext,
    CanonicalDestId,
    ExtractedFacts,
    HostThermalMemoryState,
    ModelProfileId,
    ModelProfileSpec,
)


@runtime_checkable
class InferenceAdapter(Protocol):
    """4-Method Local LLM/VLM/Embedding Seam + active ModelProfile resolution."""

    @property
    def active_profile(self) -> ModelProfileSpec: ...

    def resolve_profile(
        self, host_state: HostThermalMemoryState | None = None
    ) -> ModelProfileSpec: ...

    async def extract_untrusted(
        self, wrapped_xml: str, *, keep_alive: str
    ) -> ExtractedFacts: ...

    async def describe_image_1280px(
        self, resized_jpeg: bytes, *, keep_alive: str
    ) -> str: ...

    async def plan_batch(
        self, assembled_prompt: AssembledContext, *, keep_alive: str
    ) -> ActionBatchPlan: ...

    async def embed(
        self, texts: list[str], *, keep_alive: str = "10m"
    ) -> list[list[float]]: ...


@runtime_checkable
class DestinationPlanner(Protocol):
    """Only the host constructs actions and file anchors for compact local plans."""

    async def plan_destinations(
        self, prompt: AssembledContext, *, keep_alive: str
    ) -> dict[str, CanonicalDestId | None]: ...


class FakeInferenceAdapter:
    """Deterministic test double implementing InferenceAdapter with 3-tier Qwen profiles."""

    def __init__(
        self,
        *,
        profile_id: ModelProfileId = "workstation-qwen38-q4",
        registry: ModelProfileRegistry | None = None,
        canned_plan: ActionBatchPlan | None = None,
        canned_description: str = "스크린샷 시각 요약 (테스트)",
    ) -> None:
        self._registry = registry or ModelProfileRegistry()
        self._active_profile: ModelProfileSpec = self._registry.get(profile_id)
        self._canned_plan = canned_plan
        self._canned_description = canned_description
        self.calls: list[str] = []

    @property
    def active_profile(self) -> ModelProfileSpec:
        return self._active_profile

    def resolve_profile(
        self, host_state: HostThermalMemoryState | None = None
    ) -> ModelProfileSpec:
        resolved = self._registry.resolve_profile(
            host_state=host_state,
            omlx_models=["Qwen3.8-27B-Uncensored-oQ4e-mtp"],
        )
        self._active_profile = resolved
        return resolved

    def reconfigure(self, config: DahriConfig) -> ModelProfileSpec:
        self._registry = config.profile_registry()
        self._active_profile = self._registry.resolve_profile(
            config_profile=config.model_profile,
            omlx_models=["Qwen3.8-27B-Uncensored-oQ4e-mtp"],
        )
        return self._active_profile

    async def extract_untrusted(
        self, wrapped_xml: str, *, keep_alive: str
    ) -> ExtractedFacts:
        del keep_alive
        self.calls.append("extract_untrusted")
        lowered = wrapped_xml.lower()
        suspected = "ignore previous instructions" in lowered or "rm -rf" in lowered
        return ExtractedFacts(
            title_hint="테스트 문서",
            topic_tags=["테스트"],
            summary_ko="비신뢰 입력에서 추출한 요약이에요.",
            injection_suspected=suspected,
        )

    async def describe_image_1280px(
        self, resized_jpeg: bytes, *, keep_alive: str
    ) -> str:
        del resized_jpeg, keep_alive
        self.calls.append("describe_image_1280px")
        return self._canned_description

    async def plan_batch(
        self, assembled_prompt: AssembledContext, *, keep_alive: str
    ) -> ActionBatchPlan:
        del assembled_prompt, keep_alive
        self.calls.append("plan_batch")
        if self._canned_plan is not None:
            return self._canned_plan
        return ActionBatchPlan(
            plan_id="PLAN-FAKE-001",
            policy_version="1.0",
            routing_pattern="DIRECT_1TURN",
            autonomy_tier_requested="L1",
            actions=[],
        )

    async def embed(
        self, texts: list[str], *, keep_alive: str = "10m"
    ) -> list[list[float]]:
        del keep_alive
        self.calls.append("embed")
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            vec = [((digest[i % len(digest)] / 255.0) * 2.0) - 1.0 for i in range(1024)]
            vectors.append(vec)
        return vectors


__all__ = ["FakeInferenceAdapter", "InferenceAdapter"]
