"""Port P3: 5-Method MemoryRulePort Protocol and NoOpMemoryRuleAdapter."""

from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from dahri_core.errors import SUBCODE_NOT_FOUND, ValidationDahriError
from dahri_core.schemas import (
    ActiveYamlRule,
    ArtifactObservation,
    GraduatedRuleCandidate,
    GraduatedRuleMatch,
    ScopedCorrectionInput,
    ScopedMemory,
)


@runtime_checkable
class MemoryRulePort(Protocol):
    """5-Method 2-Adapter Seam: NoOpMemoryRuleAdapter (Agent C) vs SqliteMemoryRuleEngine (Agent D)."""

    def match_tier0_rule(
        self, obs: ArtifactObservation
    ) -> GraduatedRuleMatch | None: ...

    def retrieve_scoped_memories(
        self, obs: ArtifactObservation, *, limit: int = 8
    ) -> list[ScopedMemory]: ...

    def record_user_correction(self, correction: ScopedCorrectionInput) -> str: ...

    def evaluate_graduation_candidates(self) -> list[GraduatedRuleCandidate]: ...

    def transition_rule_status(
        self,
        rule_id: str,
        action: Literal["approve", "reject", "disable", "enable"],
    ) -> ActiveYamlRule: ...

    def list_active_memories(self) -> list[ScopedMemory]: ...

    def revoke_memory(self, memory_id: str) -> bool: ...


class NoOpMemoryRuleAdapter:
    """Memoryless baseline adapter (Agent C) implementing MemoryRulePort."""

    def __init__(self) -> None:
        self._counter = 0

    def match_tier0_rule(self, obs: ArtifactObservation) -> GraduatedRuleMatch | None:
        del obs
        return None

    def retrieve_scoped_memories(
        self, obs: ArtifactObservation, *, limit: int = 8
    ) -> list[ScopedMemory]:
        del obs, limit
        return []

    def record_user_correction(self, correction: ScopedCorrectionInput) -> str:
        del correction
        self._counter += 1
        return f"noop-{self._counter:04d}"

    def evaluate_graduation_candidates(self) -> list[GraduatedRuleCandidate]:
        return []

    def transition_rule_status(
        self,
        rule_id: str,
        action: Literal["approve", "reject", "disable", "enable"],
    ) -> ActiveYamlRule:
        raise ValidationDahriError(
            f"NoOpMemoryRuleAdapter cannot transition rule {rule_id!r} ({action})",
            param="rule_id",
            details={"subcode": SUBCODE_NOT_FOUND},
        )

    def list_active_memories(self) -> list[ScopedMemory]:
        return []

    def revoke_memory(self, memory_id: str) -> bool:
        del memory_id
        return False


__all__ = ["MemoryRulePort", "NoOpMemoryRuleAdapter"]
