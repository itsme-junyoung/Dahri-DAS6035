"""Dahri clean-room maintenance engine package (ADR-0015)."""

from __future__ import annotations

from dahri_core.maintenance.handle_guard import ActiveHandleGuard, HandleProbeResult
from dahri_core.maintenance.path_validator import (
    PathValidator,
    canonicalize_firmlink_lexical,
    capture_stat_identity,
    require_complete_scan,
    verify_stat_identity,
)
from dahri_core.maintenance.plans import MaintenancePlanStore, compute_targets_digest
from dahri_core.maintenance.protection import (
    APPLE_UNINSTALLABLE_APPS,
    DATA_PROTECTED_BUNDLES,
    EDR_DARWIN_PREFIXES,
    OFFICIAL_UNINSTALLER_RULES,
    PRESERVED_PLIST_PREFIXES,
    PROTECTED_CACHE_SEGMENTS,
    PROTECTED_SW_DOMAINS,
    SYSTEM_CRITICAL_BUNDLES,
    is_maintenance_reproducible_candidate,
    is_protected_cache_name,
    match_official_uninstaller_rule,
)

__all__ = [
    "APPLE_UNINSTALLABLE_APPS",
    "ActiveHandleGuard",
    "DATA_PROTECTED_BUNDLES",
    "EDR_DARWIN_PREFIXES",
    "HandleProbeResult",
    "MaintenancePlanStore",
    "OFFICIAL_UNINSTALLER_RULES",
    "PRESERVED_PLIST_PREFIXES",
    "PROTECTED_CACHE_SEGMENTS",
    "PROTECTED_SW_DOMAINS",
    "PathValidator",
    "SYSTEM_CRITICAL_BUNDLES",
    "canonicalize_firmlink_lexical",
    "capture_stat_identity",
    "compute_targets_digest",
    "is_maintenance_reproducible_candidate",
    "is_protected_cache_name",
    "match_official_uninstaller_rule",
    "require_complete_scan",
    "verify_stat_identity",
]
