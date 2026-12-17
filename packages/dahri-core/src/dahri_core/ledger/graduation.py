"""AI-to-Rule graduation synthesizer, safety validator, FP regression checker, and YAML renderer (T05)."""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import ValidationError

from dahri_core.errors import ValidationDahriError
from dahri_core.schemas import (
    ArtifactObservation,
    CanonicalDestId,
    GraduatedRuleCandidate,
    RuleSpec,
    ScopedCorrectionInput,
)

CANONICAL_DEST_IDS: frozenset[str] = frozenset(
    {
        "courses",
        "dev_errors",
        "receipts_admin",
        "papers_ref",
        "design_ui",
        "projects",
        "archive",
    }
)

_FORBIDDEN_RAW_PATH_KEYS: frozenset[str] = frozenset(
    {
        "destination_path",
        "target_path",
        "dest_path",
        "raw_path",
        "absolute_path",
    }
)


def normalize_nfc(text: str) -> str:
    """Normalize text to Unicode NFC."""
    return unicodedata.normalize("NFC", text)


def normalize_ext(ext: str) -> str:
    """Normalize file extension (lowercase, stripped, no leading dot)."""
    return normalize_nfc(ext).strip().lstrip(".").lower()


def normalize_keyword(keyword: str) -> str:
    """Normalize OCR/tag keyword to stripped NFC casefolded form."""
    return normalize_nfc(keyword).strip().casefold()


def normalize_posix_path(raw: str) -> str:
    """Normalize a path string to NFC POSIX form without trailing slash (except root)."""
    expanded = str(Path(raw).expanduser())
    norm = normalize_nfc(expanded).rstrip("/")
    return norm or "/"


def path_is_within_root(candidate_path: str, root_path: str) -> bool:
    """Return True iff candidate_path is equal to or strictly inside root_path."""
    cand = normalize_posix_path(candidate_path)
    root = normalize_posix_path(root_path)
    if root == "/":
        return cand.startswith("/")
    return cand == root or cand.startswith(f"{root}/")


def validate_safe_rename_template(template: str | None) -> str | None:
    """Reject path separators, traversal segments, null bytes, or hidden names in rename_template."""
    if template is None:
        return None
    cleaned = normalize_nfc(template).strip()
    if (
        not cleaned
        or cleaned in (".", "..")
        or cleaned.startswith(".")
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or "~" in cleaned
    ):
        raise ValidationDahriError(
            f"Unsafe rename_template rejected: {template!r}",
            param="rename_template",
        )
    return cleaned


def validate_rule_spec_safe(spec: RuleSpec) -> RuleSpec:
    """Enforce strict Tier 0 rule safety invariants (canonical destination_root_id only, non-wildcard)."""
    if spec.action_op == "tag_and_move_rename":
        if spec.destination_root_id is None or spec.destination_root_id not in CANONICAL_DEST_IDS:
            raise ValidationDahriError(
                f"tag_and_move_rename rule requires a canonical destination_root_id, got {spec.destination_root_id!r}",
                param="destination_root_id",
            )
    elif spec.action_op == "rename":
        if spec.destination_root_id is not None:
            raise ValidationDahriError(
                f"rename rule requires destination_root_id=None, got {spec.destination_root_id!r}",
                param="destination_root_id",
            )
        if spec.relative_subpath is not None:
            raise ValidationDahriError(
                f"rename rule requires relative_subpath=None, got {spec.relative_subpath!r}",
                param="relative_subpath",
            )
        cleaned_tpl = validate_safe_rename_template(spec.rename_template)
        if not cleaned_tpl:
            raise ValidationDahriError(
                "rename rule requires a non-empty symbolic rename_template",
                param="rename_template",
            )
    elif spec.destination_root_id is not None and spec.destination_root_id not in CANONICAL_DEST_IDS:
        raise ValidationDahriError(
            f"Invalid destination_root_id: {spec.destination_root_id!r}",
            param="destination_root_id",
        )

    validate_safe_rename_template(spec.rename_template)

    if not spec.match_ext and not spec.match_ocr_any:
        raise ValidationDahriError(
            "Graduated RuleSpec must specify at least one match_ext or match_ocr_any predicate.",
            param="match_ocr_any",
        )
    return spec


def validate_raw_rule_payload(payload: Mapping[str, Any]) -> RuleSpec:
    """Validate untrusted/stored rule JSON rejecting raw filesystem destination paths."""
    forbidden_present = sorted(set(payload.keys()) & _FORBIDDEN_RAW_PATH_KEYS)
    if forbidden_present:
        raise ValidationDahriError(
            f"Raw destination path fields are forbidden in graduated rules: {forbidden_present}",
            param=forbidden_present[0],
        )

    raw_dest = payload.get("destination_root_id")
    if raw_dest is not None and (
        not isinstance(raw_dest, str) or raw_dest not in CANONICAL_DEST_IDS
    ):
        raise ValidationDahriError(
            f"destination_root_id must be one of the 7 canonical IDs (never a raw path), got {raw_dest!r}",
            param="destination_root_id",
        )

    try:
        spec = RuleSpec.model_validate(payload)
    except ValidationError as exc:
        raise ValidationDahriError(
            f"Invalid RuleSpec payload: {exc}",
            param="rule_json",
        ) from exc

    return validate_rule_spec_safe(spec)


def render_rule_yaml_preview(
    spec: RuleSpec,
    *,
    status: str | None = None,
) -> str:
    """Render deterministic, human-readable read-only YAML preview (rule_json remains SSOT)."""
    doc: dict[str, Any] = {
        "rule_id": spec.rule_id,
    }
    if status is not None:
        doc["status"] = status
    doc["match"] = {
        "ext": list(spec.match_ext),
        "ocr_any": list(spec.match_ocr_any),
        "source_root": spec.match_source_root,
    }
    doc["action"] = {
        "op": spec.action_op,
        "destination_root_id": spec.destination_root_id,
        "relative_subpath": spec.relative_subpath,
        "rename_template": spec.rename_template,
        "tags": list(spec.action_tags),
    }
    rendered: str = yaml.safe_dump(doc, allow_unicode=True, sort_keys=False)
    return rendered


def rule_matches_observation(spec: RuleSpec, obs: ArtifactObservation) -> bool:
    """Deterministically evaluate whether a validated ACTIVE RuleSpec matches `obs`."""
    if spec.match_ext:
        allowed_exts = {normalize_ext(e) for e in spec.match_ext}
        if normalize_ext(obs.ext) not in allowed_exts:
            return False

    if spec.match_source_root is not None and not path_is_within_root(
        obs.anchor.path, spec.match_source_root
    ):
        return False

    if spec.match_ocr_any:
        haystack = normalize_keyword(
            f"{obs.anchor.basename_nfc}\n{obs.ocr_text}\n{obs.vlm_summary}"
        )
        if not any(normalize_keyword(kw) in haystack for kw in spec.match_ocr_any if kw.strip()):
            return False

    return True


def rule_matches_correction_sample(spec: RuleSpec, sample: ScopedCorrectionInput) -> bool:
    """Evaluate whether a candidate RuleSpec would match a historical rejected sample (FP check)."""
    if spec.match_ext:
        allowed_exts = {normalize_ext(e) for e in spec.match_ext}
        if normalize_ext(sample.ext) not in allowed_exts:
            return False

    if spec.match_source_root is not None and not path_is_within_root(
        sample.source_root, spec.match_source_root
    ):
        return False

    if spec.match_ocr_any:
        sample_haystack = normalize_keyword(
            " ".join(sample.ocr_keywords) + " " + sample.evidence_note
        )
        if not any(
            normalize_keyword(kw) in sample_haystack for kw in spec.match_ocr_any if kw.strip()
        ):
            return False

    return True


def _deterministic_rule_id(signature: dict[str, Any]) -> str:
    canonical = json.dumps(signature, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]
    return f"rule-{digest}"


def synthesize_rule_candidates(
    positive_corrections: Sequence[ScopedCorrectionInput],
    rejected_samples: Sequence[ScopedCorrectionInput],
    *,
    min_support: int = 3,
) -> list[GraduatedRuleCandidate]:
    """Cluster consistent non-rejection corrections (N>=min_support) into validated RuleSpec candidates."""
    if min_support < 3:
        raise ValidationDahriError(
            f"Rule graduation requires min_support >= 3, got {min_support}",
            param="min_support",
        )

    GroupKey = tuple[
        str,
        Literal["write_tags", "rename", "tag_and_move_rename"],
        CanonicalDestId | None,
        str | None,
        tuple[str, ...],
        str | None,
    ]
    groups: dict[GroupKey, list[ScopedCorrectionInput]] = defaultdict(list)

    for corr in positive_corrections:
        ext_norm = normalize_ext(corr.ext)
        if not ext_norm:
            continue
        if corr.target_dest_id is not None and corr.target_dest_id not in CANONICAL_DEST_IDS:
            continue
        rename_tpl = validate_safe_rename_template(corr.rename_template)
        action_op: Literal["write_tags", "rename", "tag_and_move_rename"]
        if corr.target_dest_id is not None:
            action_op = "tag_and_move_rename"
        elif rename_tpl is not None:
            action_op = "rename"
        else:
            action_op = "write_tags"
        subpath = (
            None
            if action_op == "rename"
            else (normalize_nfc(corr.relative_subpath) if corr.relative_subpath else None)
        )
        tags = tuple(sorted({normalize_nfc(t).strip() for t in corr.tags if t.strip()}))
        key: GroupKey = (ext_norm, action_op, corr.target_dest_id, subpath, tags, rename_tpl)
        groups[key].append(corr)

    candidates: list[GraduatedRuleCandidate] = []
    for key, items in sorted(groups.items(), key=lambda kv: str(kv[0])):
        distinct_files = {c.file_id for c in items}
        support_count = len(distinct_files)
        if support_count < min_support:
            continue

        ext_norm, action_op, dest_id, subpath, tags, rename_tpl = key

        # Preserve common source_root if every supporting correction originated from the same root
        roots = {normalize_posix_path(c.source_root) for c in items if c.source_root.strip()}
        match_source_root = next(iter(roots)) if len(roots) == 1 else None

        # Extract recurring OCR keywords present in >= min_support distinct files
        kw_file_counts: Counter[str] = Counter()
        kw_display: dict[str, str] = {}
        seen_per_file: dict[str, set[str]] = defaultdict(set)
        for corr in items:
            for raw_kw in corr.ocr_keywords:
                cleaned = normalize_nfc(raw_kw).strip()
                if not cleaned:
                    continue
                norm_kw = cleaned.casefold()
                kw_display.setdefault(norm_kw, cleaned)
                if norm_kw not in seen_per_file[corr.file_id]:
                    seen_per_file[corr.file_id].add(norm_kw)
                    kw_file_counts[norm_kw] += 1

        recurring_kws = sorted(
            kw_display[k] for k, cnt in kw_file_counts.items() if cnt >= min_support
        )
        if not recurring_kws and kw_file_counts:
            # Fall back to top shared keywords if present in at least 2 files
            recurring_kws = sorted(
                kw_display[k] for k, cnt in kw_file_counts.items() if cnt >= 2
            )

        signature = {
            "ext": [ext_norm],
            "ocr_any": recurring_kws,
            "source_root": match_source_root,
            "action_op": action_op,
            "destination_root_id": dest_id,
            "relative_subpath": subpath,
            "action_tags": list(tags),
            "rename_template": rename_tpl,
        }
        rule_id = _deterministic_rule_id(signature)

        spec = validate_rule_spec_safe(
            RuleSpec(
                rule_id=rule_id,
                match_ext=[ext_norm],
                match_ocr_any=recurring_kws,
                match_source_root=match_source_root,
                action_op=action_op,
                action_tags=list(tags),
                destination_root_id=dest_id,
                relative_subpath=subpath,
                rename_template=rename_tpl,
            )
        )

        # Historical rejection false-positive regression check (T05)
        fp_count = sum(
            1 for rej in rejected_samples if rule_matches_correction_sample(spec, rej)
        )

        candidates.append(
            GraduatedRuleCandidate(
                rule_id=rule_id,
                support_count=support_count,
                spec=spec,
                yaml_preview=render_rule_yaml_preview(spec, status="CANDIDATE"),
                regression_checked=True,
                regression_fp_count=fp_count,
            )
        )

    return candidates


__all__ = [
    "CANONICAL_DEST_IDS",
    "normalize_ext",
    "normalize_keyword",
    "normalize_nfc",
    "normalize_posix_path",
    "path_is_within_root",
    "render_rule_yaml_preview",
    "rule_matches_correction_sample",
    "rule_matches_observation",
    "synthesize_rule_candidates",
    "validate_raw_rule_payload",
    "validate_rule_spec_safe",
    "validate_safe_rename_template",
]
