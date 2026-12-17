"""A proposal names one exact action. Only its scope may recur."""

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["screenshots", "downloads", "files", "installer", "project"]
Mode = Literal["ask", "auto"]
Days = Literal[1, 7, 30]
NamingOrder = Literal["keep", "first", "last"]


def digest(*values: object) -> str:
    return hashlib.sha256(
        json.dumps(values, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def strip_build_cache_suffix(label: str) -> str:
    """Strip redundant ' 빌드 캐시' suffix from legacy or display project labels."""
    return label.removesuffix(" 빌드 캐시") if label.endswith(" 빌드 캐시") else label


class CareTarget(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    source_path: str
    size_bytes: int
    selection_key: str
    recommended: bool
    last_effect: str | None = None
    kind: str = "build_cache"


class Presentation(BaseModel):
    model_config = ConfigDict(frozen=True)
    kind: Kind
    label: str
    title: str
    reason: str
    details: list[str]
    action: str
    scope_label: str
    can_auto: bool
    insight_id: str | None
    count: int
    project_name: str | None = None
    total_bytes: int | None = None
    explanation: str | None = None
    destination: str | None = None
    naming_order: NamingOrder | None = None
    can_rename: bool = False
    name_example: str | None = None
    tag_note: str | None = None
    recurring_cache_indices: list[int] = Field(default_factory=list)
    selected_keys: list[str] = Field(default_factory=list)

    @property
    def display_project_name(self) -> str:
        """Project name without a redundant trailing ' 빌드 캐시' suffix."""
        return self.project_name or strip_build_cache_suffix(self.label)


class Proposal(Presentation):
    can_auto: bool = False
    insight_id: str | None = None
    count: int = 1
    scope: str
    proof: str
    growth_measured_at: str | None = None
    revision: str | None = None
    members: list[str] = Field(default_factory=list)

    @property
    def id(self) -> str:
        if self.revision:
            return digest(self.kind, self.scope, self.proof, self.revision)
        return digest(self.kind, self.scope, self.proof)


class Result(BaseModel):
    message: str
    batch_id: str | None = None
    next_scope: str | None = None
    receipt: Proposal | None = None


class CareItem(Presentation):
    id: str
    rule_id: str | None = None
    status: Literal["pending", "running", "done", "skipped", "review", "restored"]
    message: str
    batch_id: str | None
    automatic: bool
    proposed_at: str | None = None
    decided_at: str | None = None
    completed_at: str | None = None
    completed_message: str | None = None
    updated_at: str
    source_location: str | None = None
    quarantine_location: str | None = None
    same_volume: bool | None = None
    purged_at: str | None = None
    can_undo: bool | None = None
    undo_block_reason: str | None = None
    targets: list[CareTarget] = Field(default_factory=list)


class CareHistory(BaseModel):
    items: list[CareItem]
    next_before: str | None


class CareRule(BaseModel):
    id: str
    source_id: str
    label: str
    scope_label: str
    mode: Mode
    days: Days
    next_due: str


class ProjectStatus(BaseModel):
    project: str
    folder: str
    status: str


class CareBoard(BaseModel):
    check_notice: str = ""
    suppressed_insight_ids: list[str] = Field(default_factory=list)
    items: list[CareItem]
    recent: list[CareItem]
    rules: list[CareRule]
    projects: list[ProjectStatus]
    project_notice: str
