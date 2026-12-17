"""Module M5: W3 Storage X-Ray diagnostics, exclusions, and Mole adapter package."""

from dahri_core.storage.exclusions import (
    GitGuardCache,
    classify_and_guard_candidate,
    detect_restore_recipe,
    git_protects_artifacts_batch,
    is_active_git_repo,
    matches_upcoming_deadline,
)
from dahri_core.storage.mole_adapter import MoleDiagnosticAdapter

__all__ = [
    "GitGuardCache",
    "MoleDiagnosticAdapter",
    "classify_and_guard_candidate",
    "detect_restore_recipe",
    "git_protects_artifacts_batch",
    "is_active_git_repo",
    "matches_upcoming_deadline",
]
