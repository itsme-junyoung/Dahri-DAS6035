"""Dahri configuration, disjoint $DAHRI_DATA_DIR layout, and 3-tier Qwen ModelProfileRegistry."""

from __future__ import annotations

import os
import subprocess
import tempfile
import threading
import tomllib
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal, cast, get_args
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from dahri_core.errors import ValidationDahriError
from dahri_core.schemas import (
    CanonicalDestId,
    ContextBudgetLimits,
    HostThermalMemoryState,
    InferenceBackendKind,
    ModelProfileId,
    ModelProfileSpec,
    OrganizationMode,
    SacredFences,
    StewardConfig,
)

_CONFIG_LOCK = threading.RLock()
ChatProvider = Literal["local", "off"]
# Read old config files without enabling retired providers or rewriting them on startup.
StoredChatProvider = Literal["apple", "profile", "local", "ollama", "off"]

GIB = 1024**3

DEFAULT_CANONICAL_DESTINATION_SUBDIRS: dict[CanonicalDestId, str] = {
    "courses": "~/Documents/Dahri/Courses",
    "dev_errors": "~/Documents/Dahri/Dev-Errors",
    "receipts_admin": "~/Documents/Dahri/Receipts-Admin",
    "papers_ref": "~/Documents/Dahri/Papers-Ref",
    "design_ui": "~/Documents/Dahri/Design-UI",
    "projects": "~/Documents/Dahri/Projects",
    "archive": "~/Documents/Dahri/Archive",
}

DEFAULT_OMLX_BASE_URL = "http://127.0.0.1:8000/v1"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"

BUDGET_8192 = ContextBudgetLimits(
    tokens_instr=900,
    tokens_tools=800,
    tokens_retrieve=1200,
    tokens_memory=600,
    tokens_history=1500,
    tokens_state=800,
    output_reserve=2392,
)

BUDGET_4096 = ContextBudgetLimits(
    tokens_instr=450,
    tokens_tools=400,
    tokens_retrieve=600,
    tokens_memory=300,
    tokens_history=750,
    tokens_state=400,
    output_reserve=1196,
)


def _expand(raw: str | Path) -> Path:
    return Path(raw).expanduser()


class DeadlineSpec(BaseModel):
    """Course or project deadline metadata configured via [[deadlines]]."""

    model_config = ConfigDict(frozen=True)

    course: str
    title: str
    due_date: str


class InferenceOverrides(BaseModel):
    """Optional `[inference]` overrides in config.toml (e.g. M3 Pro 18 GiB 8B Q4 tuning)."""

    model_config = ConfigDict(frozen=True)

    backend: InferenceBackendKind | None = None
    base_url: str | None = None
    chat_model: str | None = None
    vlm_model: str | None = None
    embed_model: str | None = None
    num_ctx: Literal[4096, 8192] | None = None
    concurrency: int | None = Field(default=None, ge=1, le=4)
    keep_alive: str | None = None


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})


def validate_loopback_url(
    url: str,
    *,
    require_v1_path: bool = False,
    exclude_port: int = 47821,
    param: str = "base_url",
) -> str:
    """Validate and normalize a strict loopback HTTP inference URL (Zero-Egress SSRF guard)."""
    raw = url.strip()
    if not raw:
        raise ValidationDahriError("로컬 주소가 비어 있어요.", param=param)
    try:
        parsed = urlsplit(raw)
    except ValueError as exc:
        raise ValidationDahriError("로컬 주소 형식을 확인해 주세요.", param=param) from exc
    if parsed.scheme != "http":
        raise ValidationDahriError(
            "보안을 위해 http:// 로컬 주소만 허용해요.",
            param=param,
        )
    if parsed.username is not None or parsed.password is not None:
        raise ValidationDahriError(
            "로컬 주소에 인증 정보(user:pass@)를 포함할 수 없어요.",
            param=param,
        )
    if parsed.query or parsed.fragment:
        raise ValidationDahriError(
            "로컬 주소에 쿼리나 프래그먼트를 포함할 수 없어요.",
            param=param,
        )
    host = (parsed.hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        raise ValidationDahriError(
            "보안을 위해 이 Mac 내부 주소(127.0.0.1 또는 localhost)만 허용해요.",
            param=param,
        )
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValidationDahriError("유효한 포트 번호가 필요해요.", param=param) from exc
    if port is None or not (1024 <= port <= 65535):
        raise ValidationDahriError(
            "포트는 1024~65535 범위여야 해요.",
            param=param,
        )
    if port == exclude_port:
        raise ValidationDahriError(
            f"Dahri 제어 평면 포트({exclude_port})는 모델 엔진 주소로 사용할 수 없어요.",
            param=param,
        )
    clean_path = parsed.path.rstrip("/")
    if require_v1_path:
        if clean_path not in ("", "/v1"):
            raise ValidationDahriError(
                "oMLX 주소 경로는 비어 있거나 /v1 이어야 해요.",
                param=param,
            )
        norm_path = "/v1"
    else:
        if clean_path != "":
            raise ValidationDahriError(
                "Ollama 주소에는 추가 경로를 지정할 수 없어요.",
                param=param,
            )
        norm_path = ""
    return f"http://{host}:{port}{norm_path}"


def _normalize_model_ref(name: str) -> str:
    cleaned = name.strip()
    if cleaned.startswith("library/"):
        cleaned = cleaned[len("library/") :]
    return cleaned


def model_matches_installed(
    required: str,
    installed: Sequence[str],
) -> bool:
    """Return True iff `required` model (with exact tag or :latest default) is installed."""
    req = _normalize_model_ref(required)
    if not req:
        return False
    req_has_tag = ":" in req
    for candidate_raw in installed:
        cand = _normalize_model_ref(candidate_raw)
        if not cand:
            continue
        if cand == req:
            return True
        if not req_has_tag and cand == f"{req}:latest":
            return True
    return False


def chat_model_installed(spec: ModelProfileSpec, models: list[str]) -> bool:
    """oMLX IDs are opaque. Only Ollama supports tag and library aliases."""
    if spec.backend == "openai_compat_local":
        return bool(spec.chat_model) and spec.chat_model in models
    return model_matches_installed(spec.chat_model, models)


def probe_omlx_models(
    base_url: str = DEFAULT_OMLX_BASE_URL,
    *,
    timeout_sec: float = 0.5,
) -> list[str]:
    """Probe loopback oMLX /v1/models and return served model IDs without external egress."""
    try:
        url = f"{validate_loopback_url(base_url, require_v1_path=True)}/models"
        with httpx.Client(timeout=timeout_sec, trust_env=False, follow_redirects=False) as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()
    except Exception:
        return []
    data = payload.get("data", []) if isinstance(payload, dict) else []
    models: list[str] = []
    for item in data:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            models.append(item["id"])
    return models


def probe_ollama_models(
    base_url: str = DEFAULT_OLLAMA_BASE_URL,
    *,
    timeout_sec: float = 0.5,
) -> list[str]:
    """Probe loopback Ollama /api/tags and return installed model names."""
    try:
        url = f"{validate_loopback_url(base_url)}/api/tags"
        with httpx.Client(timeout=timeout_sec, trust_env=False, follow_redirects=False) as client:
            resp = client.get(url)
            resp.raise_for_status()
            payload = resp.json()
    except Exception:
        return []
    items = payload.get("models", []) if isinstance(payload, dict) else []
    models: list[str] = []
    for item in items:
        if isinstance(item, dict):
            name = item.get("name") or item.get("model")
            if isinstance(name, str):
                models.append(name)
    return models


def detect_host_ram_bytes() -> int:
    """Read host physical memory on macOS via sysctl (fallback to POSIX sysconf)."""
    try:
        out = subprocess.check_output(
            ["/usr/sbin/sysctl", "-n", "hw.memsize"],
            text=True,
            timeout=1.0,
        ).strip()
        return int(out)
    except Exception:
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            return int(pages * page_size)
        except Exception:
            return 16 * GIB


class ModelProfileRegistry:
    """Live-probed 4-tier quantized Qwen profile registry and hardware auto-resolver."""

    def __init__(
        self,
        *,
        omlx_base_url: str = DEFAULT_OMLX_BASE_URL,
        ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL,
        overrides: InferenceOverrides | None = None,
        profile_overrides: Mapping[ModelProfileId, InferenceOverrides] | None = None,
    ) -> None:
        self._omlx_base_url = omlx_base_url
        self._ollama_base_url = ollama_base_url
        self._overrides = overrides
        self._profile_overrides: dict[ModelProfileId, InferenceOverrides] = (
            dict(profile_overrides) if profile_overrides else {}
        )
        self._profiles: dict[ModelProfileId, ModelProfileSpec] = {
            "workstation-qwen38-q4": ModelProfileSpec(
                profile_id="workstation-qwen38-q4",
                backend="openai_compat_local",
                base_url=omlx_base_url,
                chat_model="Qwen3.8-27B-Uncensored-oQ4e-mtp",
                vlm_model="Qwen3.8-27B-Uncensored-oQ4e-mtp",
                embed_backend="ollama_local",
                embed_base_url=ollama_base_url,
                embed_model="bge-m3",
                num_ctx=8192,
                concurrency=2,
                keep_alive="10m",
                disable_thinking=True,
                context_budget=BUDGET_8192,
            ),
            "balanced-qwen-8b-q4": ModelProfileSpec(
                profile_id="balanced-qwen-8b-q4",
                backend="ollama_local",
                base_url=ollama_base_url,
                chat_model="qwen3-vl:8b",
                vlm_model="qwen3-vl:8b",
                embed_backend="ollama_local",
                embed_base_url=ollama_base_url,
                embed_model="bge-m3",
                num_ctx=8192,
                concurrency=1,
                keep_alive="5m",
                disable_thinking=True,
                context_budget=BUDGET_8192,
            ),
            "compact-qwen-4b-q4": ModelProfileSpec(
                profile_id="compact-qwen-4b-q4",
                backend="ollama_local",
                base_url=ollama_base_url,
                chat_model="qwen3-vl:4b",
                vlm_model="qwen3-vl:4b",
                embed_backend="ollama_local",
                embed_base_url=ollama_base_url,
                embed_model="bge-m3",
                num_ctx=4096,
                concurrency=1,
                keep_alive="60s",
                disable_thinking=True,
                context_budget=BUDGET_4096,
            ),
            "edge-qwen-2b-q4": ModelProfileSpec(
                profile_id="edge-qwen-2b-q4",
                backend="ollama_local",
                base_url=ollama_base_url,
                chat_model="qwen3:1.7b-q4_K_M",
                vlm_model=None,
                embed_backend=None,
                embed_base_url=None,
                embed_model=None,
                num_ctx=4096,
                concurrency=1,
                keep_alive="0s",
                disable_thinking=True,
                context_budget=BUDGET_4096,
            ),
        }
        # A user-supplied server is never a hardware recommendation or a pull target.
        saved = self._profile_overrides.get("ollama-custom")
        if saved and saved.base_url and saved.chat_model:
            self._profiles["ollama-custom"] = ModelProfileSpec(
                profile_id="ollama-custom",
                backend="ollama_local",
                base_url=saved.base_url,
                chat_model=saved.chat_model,
                embed_backend=None,
                embed_base_url=None,
                embed_model=None,
                num_ctx=4096,
                context_budget=BUDGET_4096,
            )

    def all_profiles(self) -> dict[ModelProfileId, ModelProfileSpec]:
        return dict(self._profiles)

    def get(self, profile_id: ModelProfileId) -> ModelProfileSpec:
        if profile_id not in self._profiles:
            raise ValidationDahriError(
                f"Unknown model profile: {profile_id}",
                param="profile_id",
            )
        return self._profiles[profile_id]

    def _apply_single_override(
        self, spec: ModelProfileSpec, ov: InferenceOverrides | None
    ) -> ModelProfileSpec:
        if ov is None:
            return spec
        updates: dict[str, Any] = {}
        if ov.backend is not None:
            updates["backend"] = ov.backend
            if ov.base_url is None:
                updates["base_url"] = (
                    self._omlx_base_url
                    if ov.backend == "openai_compat_local"
                    else self._ollama_base_url
                )
        if ov.base_url is not None:
            updates["base_url"] = ov.base_url
        if ov.chat_model is not None:
            updates["chat_model"] = ov.chat_model
        if ov.vlm_model is not None:
            # An omitted key inherits the preset. Explicitly empty disables image inference.
            updates["vlm_model"] = ov.vlm_model or None
        if ov.embed_model is not None:
            updates["embed_model"] = ov.embed_model
        if ov.num_ctx is not None:
            updates["num_ctx"] = ov.num_ctx
            updates["context_budget"] = BUDGET_8192 if ov.num_ctx == 8192 else BUDGET_4096
        if ov.concurrency is not None:
            updates["concurrency"] = ov.concurrency
        if ov.keep_alive is not None:
            updates["keep_alive"] = ov.keep_alive
        return spec.model_copy(update=updates) if updates else spec

    def _apply_overrides(self, spec: ModelProfileSpec) -> ModelProfileSpec:
        if spec.profile_id == "ollama-custom":
            return spec  # Use exactly the endpoint and text model that passed verification.
        per_profile = self._profile_overrides.get(spec.profile_id)
        spec = self._apply_single_override(spec, per_profile)
        spec = self._apply_single_override(spec, self._overrides)
        if spec.profile_id in {"edge-qwen-2b-q4", "compact-qwen-4b-q4"} and spec.concurrency != 1:
            spec = spec.model_copy(update={"concurrency": 1})
        return spec

    def _resolve_balanced_8b(
        self,
        *,
        omlx_models: list[str] | None = None,
        omlx_probe: Callable[[str], list[str]] | None = None,
    ) -> ModelProfileSpec:
        """Use the known oMLX 8B variant only for an unpinned manual 8B choice."""
        base_8b = self._profiles["balanced-qwen-8b-q4"]
        explicit_pin = any(
            ov is not None and (ov.backend or ov.chat_model or ov.base_url)
            for ov in (self._profile_overrides.get(base_8b.profile_id), self._overrides)
        )
        if not explicit_pin:
            served = (
                omlx_models
                if omlx_models is not None
                else (
                    omlx_probe(self._omlx_base_url)
                    if omlx_probe
                    else probe_omlx_models(self._omlx_base_url)
                )
            )
            matched_8b = next(
                (m for m in served if m == "mlx-community/Qwen3-VL-8B-Instruct-4bit"),
                None,
            )
            if matched_8b is not None:
                return base_8b.model_copy(
                    update={
                        "backend": "openai_compat_local",
                        "base_url": self._omlx_base_url,
                        "chat_model": matched_8b,
                        "vlm_model": matched_8b,
                    }
                )
        return base_8b

    def effective_profiles(
        self,
        *,
        omlx_models: list[str] | None = None,
        omlx_probe: Callable[[str], list[str]] | None = None,
    ) -> list[ModelProfileSpec]:
        """Return the presets and any saved connection with their effective settings."""
        return [
            self._apply_overrides(
                self._resolve_balanced_8b(omlx_models=omlx_models, omlx_probe=omlx_probe)
                if pid == "balanced-qwen-8b-q4"
                else spec
            )
            for pid, spec in self._profiles.items()
        ]

    def recommend_profile(
        self,
        ram_bytes: int,
        *,
        omlx_models: list[str] | None = None,
        omlx_probe: Callable[[str], list[str]] | None = None,
    ) -> ModelProfileSpec:
        """Recommend from physical memory and the exact configured oMLX model only."""
        if ram_bytes < 12 * GIB:
            return self._apply_overrides(self.get("edge-qwen-2b-q4"))
        if ram_bytes >= 32 * GIB:
            workstation = self._apply_overrides(self.get("workstation-qwen38-q4"))
            if workstation.backend == "openai_compat_local":
                served = omlx_models
                if served is None:
                    served = (omlx_probe or probe_omlx_models)(workstation.base_url)
                if chat_model_installed(workstation, served):
                    return workstation
        return self._apply_overrides(self.get("compact-qwen-4b-q4"))

    def resolve_profile(
        self,
        *,
        host_state: HostThermalMemoryState | None = None,
        config_profile: ModelProfileId | None = None,
        env_override: str | None = None,
        omlx_models: list[str] | None = None,
        omlx_probe: Callable[[str], list[str]] | None = None,
    ) -> ModelProfileSpec:
        """Pick a profile independently of transient memory or thermal pressure."""
        raw_env = (
            env_override if env_override is not None else os.environ.get("DAHRI_MODEL_PROFILE")
        )
        if raw_env and raw_env not in self._profiles:
            raise ValidationDahriError(
                f"Invalid DAHRI_MODEL_PROFILE={raw_env!r}", param="DAHRI_MODEL_PROFILE"
            )
        selected = raw_env or config_profile
        if selected is None:
            return self.recommend_profile(
                host_state.ram_total_bytes if host_state else detect_host_ram_bytes(),
                omlx_models=omlx_models,
                omlx_probe=omlx_probe,
            )
        if selected == "balanced-qwen-8b-q4":
            return self._apply_overrides(
                self._resolve_balanced_8b(omlx_models=omlx_models, omlx_probe=omlx_probe)
            )
        return self._apply_overrides(self.get(selected))


class DahriConfig(BaseModel):
    """Runtime configuration rooted at disjoint sibling $DAHRI_DATA_DIR."""

    model_config = ConfigDict(frozen=True)

    data_dir: Path
    w1_managed_roots: list[Path] = Field(
        default_factory=lambda: [_expand("~/DahriDogfood/inbox")]
    )
    w1_screenshot_only_roots: list[Path] = Field(default_factory=list)
    w3_diagnostic_roots: list[Path] = Field(default_factory=list)
    git_observation_roots: list[Path] = Field(default_factory=list)
    canonical_destinations: dict[CanonicalDestId, Path] = Field(
        default_factory=lambda: {
            dest_id: _expand(path_str)
            for dest_id, path_str in DEFAULT_CANONICAL_DESTINATION_SUBDIRS.items()
        }
    )
    sacred_fences: SacredFences = Field(default_factory=SacredFences)
    deadlines: list[DeadlineSpec] = Field(default_factory=list)
    model_profile: ModelProfileId | None = None
    chat_provider: StoredChatProvider | None = None
    # Earlier "local" consent covered conversation only, not file analysis.
    qwen_features_enabled: bool = False
    chat_ollama: InferenceOverrides | None = None
    inference_overrides: InferenceOverrides | None = None
    profile_overrides: dict[ModelProfileId, InferenceOverrides] = Field(default_factory=dict)
    omlx_base_url: str = DEFAULT_OMLX_BASE_URL
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    organization_mode: OrganizationMode = "move_and_rename"
    root_organization_modes: dict[str, OrganizationMode] = Field(default_factory=dict)
    soft_organize_default: bool = False
    screenshot_habits_enabled: bool = True
    onboarding_completed: bool = False
    steward: StewardConfig = Field(default_factory=StewardConfig)

    @model_validator(mode="before")
    @classmethod
    def _sync_organization_mode_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        merged = dict(data)
        raw_root_modes = merged.get("root_organization_modes")
        if isinstance(raw_root_modes, dict):
            normalized_modes: dict[str, OrganizationMode] = {}
            for raw_k, raw_v in raw_root_modes.items():
                if raw_v in ("tag_in_place", "rename_in_place", "move_and_rename"):
                    canon_k = os.path.realpath(str(_expand(str(raw_k))))
                    normalized_modes[canon_k] = cast(OrganizationMode, raw_v)
            merged["root_organization_modes"] = normalized_modes

        if "organization_mode" in merged and merged["organization_mode"] is not None:
            merged["soft_organize_default"] = merged["organization_mode"] == "tag_in_place"
        elif merged.get("soft_organize_default") is True:
            merged["organization_mode"] = "tag_in_place"
            merged["soft_organize_default"] = True
        else:
            merged.setdefault("organization_mode", "move_and_rename")
            merged["soft_organize_default"] = merged["organization_mode"] == "tag_in_place"
        return merged

    def resolve_organization_mode_for_path(
        self,
        file_path: Path | str,
        *,
        override: OrganizationMode | None = None,
    ) -> OrganizationMode:
        """Resolve organization mode with precedence: override > best-matching root > global default."""
        if override is not None:
            return override
        if self.root_organization_modes:
            canon_file = os.path.realpath(str(_expand(file_path)))
            best_len = -1
            best_mode: OrganizationMode | None = None
            for root_str, mode in self.root_organization_modes.items():
                canon_root = os.path.realpath(str(_expand(root_str)))
                if (
                    canon_file == canon_root or canon_file.startswith(canon_root + os.sep)
                ) and len(canon_root) > best_len:
                    best_len = len(canon_root)
                    best_mode = mode
            if best_mode is not None:
                return best_mode
        return self.organization_mode

    @property
    def sample_inbox_dir(self) -> Path:
        return self.data_dir / "sample-inbox"

    @property
    def db_dir(self) -> Path:
        return self.data_dir / "db"

    @property
    def db_path(self) -> Path:
        return self.db_dir / "dahri.sqlite3"

    @property
    def run_dir(self) -> Path:
        return self.data_dir / "run"

    @property
    def session_path(self) -> Path:
        return self.run_dir / "session.json"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    @property
    def quarantine_dir(self) -> Path:
        return self.data_dir / "quarantine"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def debug_log_path(self) -> Path:
        return self.logs_dir / "dahri-debug.jsonl"

    @property
    def config_path(self) -> Path:
        return self.data_dir / "config.toml"

    @classmethod
    def from_data_dir(cls, data_dir: Path | str | None = None) -> DahriConfig:
        if data_dir is not None:
            resolved = _expand(data_dir)
        else:
            env_dir = os.environ.get("DAHRI_DATA_DIR")
            resolved = _expand(env_dir) if env_dir else _expand("~/.dahri")
        return cls(data_dir=resolved)

    def ensure_data_dirs(self) -> None:
        """Create disjoint sibling directories with 0700 permissions."""
        for directory in (
            self.data_dir,
            self.db_dir,
            self.run_dir,
            self.tmp_dir,
            self.quarantine_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
            os.chmod(directory, 0o700)

    @property
    def selection_source(self) -> Literal["environment", "saved", "auto"]:
        if os.environ.get("DAHRI_MODEL_PROFILE"):
            return "environment"
        return "saved" if self.model_profile else "auto"

    @property
    def first_chat_setup(self) -> bool:
        return not self.onboarding_completed and self.chat_provider != "off" and self.conversation_provider == "off"

    @property
    def conversation_provider(self) -> ChatProvider:
        return "local" if self.chat_provider == "local" and self.qwen_features_enabled else "off"

    def profile_registry(self) -> ModelProfileRegistry:
        return ModelProfileRegistry(
            omlx_base_url=self.omlx_base_url,
            ollama_base_url=self.ollama_base_url,
            overrides=self.inference_overrides,
            profile_overrides=self.profile_overrides,
        )


def _format_toml_str(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _render_override_lines(ov: InferenceOverrides) -> list[str]:
    ov_lines: list[str] = []
    if ov.backend is not None:
        ov_lines.append(f"backend = {_format_toml_str(ov.backend)}")
    if ov.base_url is not None:
        ov_lines.append(f"base_url = {_format_toml_str(ov.base_url)}")
    if ov.chat_model is not None:
        ov_lines.append(f"chat_model = {_format_toml_str(ov.chat_model)}")
    if ov.vlm_model is not None:
        ov_lines.append(f"vlm_model = {_format_toml_str(ov.vlm_model)}")
    if ov.embed_model is not None:
        ov_lines.append(f"embed_model = {_format_toml_str(ov.embed_model)}")
    if ov.num_ctx is not None:
        ov_lines.append(f"num_ctx = {ov.num_ctx}")
    if ov.concurrency is not None:
        ov_lines.append(f"concurrency = {ov.concurrency}")
    if ov.keep_alive is not None:
        ov_lines.append(f"keep_alive = {_format_toml_str(ov.keep_alive)}")
    return ov_lines


def detect_macos_screenshot_dir() -> Path:
    """Probe macOS com.apple.screencapture location, falling back to ~/Desktop."""
    fallback = _expand("~/Desktop")
    try:
        res = subprocess.run(
            ["/usr/bin/defaults", "read", "com.apple.screencapture", "location"],
            capture_output=True,
            text=True,
            timeout=1.0,
            check=False,
        )
        if res.returncode == 0:
            raw = res.stdout.strip()
            if raw:
                candidate = _expand(raw)
                if candidate.is_dir():
                    return candidate
    except (OSError, subprocess.TimeoutExpired):
        pass
    return fallback


def render_config_toml(config: DahriConfig) -> str:
    lines: list[str] = [
        "# Dahri v1 Configuration (100% macOS)",
        f"w1_managed_roots = [{', '.join(_format_toml_str(str(p)) for p in config.w1_managed_roots)}]",
        f"w1_screenshot_only_roots = [{', '.join(_format_toml_str(str(p)) for p in config.w1_screenshot_only_roots)}]",
        f"w3_diagnostic_roots = [{', '.join(_format_toml_str(str(p)) for p in config.w3_diagnostic_roots)}]",
        f"git_observation_roots = [{', '.join(_format_toml_str(str(p)) for p in config.git_observation_roots)}]",
        f"omlx_base_url = {_format_toml_str(config.omlx_base_url)}",
        f"ollama_base_url = {_format_toml_str(config.ollama_base_url)}",
        f"organization_mode = {_format_toml_str(config.organization_mode)}",
        f"soft_organize_default = {'true' if config.soft_organize_default else 'false'}",
        f"screenshot_habits_enabled = {'true' if config.screenshot_habits_enabled else 'false'}",
        f"qwen_features_enabled = {'true' if config.qwen_features_enabled else 'false'}",
        f"onboarding_completed = {'true' if config.onboarding_completed else 'false'}",
    ]
    if config.model_profile is not None:
        lines.append(f"model_profile = {_format_toml_str(config.model_profile)}")
    if config.chat_provider is not None:
        lines.append(f"chat_provider = {_format_toml_str(config.chat_provider)}")

    if config.root_organization_modes:
        lines.append("")
        lines.append("[root_organization_modes]")
        for root_str, mode in sorted(config.root_organization_modes.items()):
            lines.append(f"{_format_toml_str(root_str)} = {_format_toml_str(mode)}")

    lines.append("")
    lines.append("[canonical_destinations]")
    for dest_id, dest_path in config.canonical_destinations.items():
        lines.append(f"{dest_id} = {_format_toml_str(str(dest_path))}")

    if config.chat_ollama is not None:
        lines.extend(["", "[chat_ollama]", *_render_override_lines(config.chat_ollama)])

    if config.inference_overrides is not None:
        ov_lines = _render_override_lines(config.inference_overrides)
        if ov_lines:
            lines.append("")
            lines.append("[inference]")
            lines.extend(ov_lines)

    for pid, pov in config.profile_overrides.items():
        pov_lines = _render_override_lines(pov)
        if pov_lines:
            lines.append("")
            lines.append(f"[profiles.{_format_toml_str(pid)}]")
            lines.extend(pov_lines)

    for dl in config.deadlines:
        lines.append("")
        lines.append("[[deadlines]]")
        lines.append(f"course = {_format_toml_str(dl.course)}")
        lines.append(f"title = {_format_toml_str(dl.title)}")
        lines.append(f"due_date = {_format_toml_str(dl.due_date)}")

    st = config.steward
    lines.append("")
    lines.append("[steward]")
    lines.append(f"enabled = {'true' if st.enabled else 'false'}")
    lines.append(f"sample_interval_minutes = {st.sample_interval_minutes}")
    lines.append(f"volume_interval_minutes = {st.volume_interval_minutes}")
    lines.append(f"daily_notification_cap = {st.daily_notification_cap}")
    lines.append(f"quiet_hours = {_format_toml_str(st.quiet_hours)}")
    lines.append(f"cooldown_hours = {st.cooldown_hours}")
    lines.append(f"inactive_cache_days = {st.inactive_cache_days}")
    lines.append(f"sensitivity_preset = {_format_toml_str(st.sensitivity_preset)}")
    lines.append(f"proactive_screenshot_care = {'true' if st.proactive_screenshot_care else 'false'}")
    lines.append(f"trash_sentinel_enabled = {'true' if st.trash_sentinel_enabled else 'false'}")
    lines.append(f"trash_sentinel_watch_trash = {'true' if st.trash_sentinel_watch_trash else 'false'}")

    lines.append("")
    return "\n".join(lines)


def write_default_config(config: DahriConfig, *, overwrite: bool = False) -> Path:
    """Atomically persist config.toml inside data_dir (creates sibling directories first)."""
    with _CONFIG_LOCK:
        config.ensure_data_dirs()
        if overwrite or not config.config_path.exists():
            rendered = render_config_toml(config)
            fd, tmp_name = tempfile.mkstemp(dir=str(config.data_dir), prefix=".config-")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(rendered)
                os.replace(tmp_name, config.config_path)
            except BaseException:
                Path(tmp_name).unlink(missing_ok=True)
                raise
        return config.config_path


def load_config(data_dir: Path | str | None = None) -> DahriConfig:
    """Load DahriConfig from $DAHRI_DATA_DIR/config.toml if present, else defaults."""
    base = DahriConfig.from_data_dir(data_dir)
    if not base.config_path.exists():
        return base

    raw: dict[str, Any] = tomllib.loads(base.config_path.read_text(encoding="utf-8"))
    dest_table: dict[CanonicalDestId, Path] = dict(base.canonical_destinations)
    raw_dests = raw.get("canonical_destinations")
    if isinstance(raw_dests, dict):
        for key, val in raw_dests.items():
            if key in dest_table and isinstance(val, str):
                dest_table[key] = _expand(val)

    w1_roots = [
        _expand(p) for p in raw.get("w1_managed_roots", [str(p) for p in base.w1_managed_roots])
    ]
    w3_roots = [_expand(p) for p in raw.get("w3_diagnostic_roots", [])]
    deadlines = [
        DeadlineSpec.model_validate(item)
        for item in raw.get("deadlines", [])
        if isinstance(item, dict)
    ]

    raw_inference = raw.get("inference")
    inference_overrides = (
        InferenceOverrides.model_validate(raw_inference)
        if isinstance(raw_inference, dict) and raw_inference
        else None
    )

    valid_profile_ids = get_args(ModelProfileId)
    profile_overrides: dict[ModelProfileId, InferenceOverrides] = {}
    raw_profiles = raw.get("profiles")
    if isinstance(raw_profiles, dict):
        for key, val in raw_profiles.items():
            if key in valid_profile_ids and isinstance(val, dict) and val:
                profile_overrides[cast(ModelProfileId, key)] = InferenceOverrides.model_validate(val)

    raw_root_modes = raw.get("root_organization_modes")
    root_org_modes: dict[str, OrganizationMode] = {}
    if isinstance(raw_root_modes, dict):
        for rk, rv in raw_root_modes.items():
            if rv in ("tag_in_place", "rename_in_place", "move_and_rename"):
                root_org_modes[os.path.realpath(str(_expand(str(rk))))] = cast(
                    OrganizationMode, rv
                )

    raw_steward = raw.get("steward")
    steward_cfg = (
        StewardConfig.model_validate(raw_steward)
        if isinstance(raw_steward, dict) and raw_steward
        else StewardConfig()
    )

    cfg_payload: dict[str, Any] = {
        "data_dir": base.data_dir,
        "w1_managed_roots": w1_roots,
        "w1_screenshot_only_roots": [_expand(p) for p in raw.get("w1_screenshot_only_roots", [])],
        "w3_diagnostic_roots": w3_roots,
        "git_observation_roots": [_expand(p) for p in raw.get("git_observation_roots", [])],
        "canonical_destinations": dest_table,
        "deadlines": deadlines,
        "model_profile": raw.get("model_profile"),
        "chat_provider": raw.get("chat_provider"),
        "qwen_features_enabled": raw.get("qwen_features_enabled", False),
        "chat_ollama": raw.get("chat_ollama"),
        "inference_overrides": inference_overrides,
        "profile_overrides": profile_overrides,
        "omlx_base_url": str(raw.get("omlx_base_url", DEFAULT_OMLX_BASE_URL)),
        "ollama_base_url": str(raw.get("ollama_base_url", DEFAULT_OLLAMA_BASE_URL)),
        "root_organization_modes": root_org_modes,
        "screenshot_habits_enabled": raw.get("screenshot_habits_enabled", True),
        "onboarding_completed": bool(raw.get("onboarding_completed", False)),
        "steward": steward_cfg,
    }
    if "organization_mode" in raw and raw["organization_mode"] in (
        "tag_in_place",
        "rename_in_place",
        "move_and_rename",
    ):
        cfg_payload["organization_mode"] = raw["organization_mode"]
    if "soft_organize_default" in raw:
        cfg_payload["soft_organize_default"] = bool(raw["soft_organize_default"])
    return DahriConfig.model_validate(cfg_payload)


def update_profile_config(
    data_dir: Path | str | None = None,
    *,
    profile_id: ModelProfileId | Literal["auto"],
    override: InferenceOverrides | None = None,
    reset_overrides: bool = False,
    verified_profile: ModelProfileSpec | None = None,
) -> DahriConfig:
    """Persist selected profile and optional per-profile model override into config.toml."""
    with _CONFIG_LOCK:
        current = load_config(data_dir)
        next_profile: ModelProfileId | None = None if profile_id == "auto" else profile_id
        next_profile_overrides = dict(current.profile_overrides)

        if next_profile == "ollama-custom":
            saved = override or next_profile_overrides.get(next_profile)
            if reset_overrides or not saved or not saved.base_url or not saved.chat_model:
                raise ValidationDahriError("기존 Ollama 서버와 모델을 먼저 확인해 주세요.")
            next_profile_overrides[next_profile] = InferenceOverrides(
                base_url=validate_loopback_url(saved.base_url), chat_model=saved.chat_model
            )
        elif next_profile is not None:
            if reset_overrides:
                next_profile_overrides.pop(next_profile, None)
            elif override is not None:
                existing = next_profile_overrides.get(next_profile)
                backend = (
                    existing.backend
                    if existing and existing.backend
                    else current.profile_registry().get(next_profile).backend
                )
                if (
                    existing
                    and existing.base_url
                    and override.backend
                    and override.backend != backend
                    and not override.base_url
                ):
                    raise ValidationDahriError(
                        "기존 엔진의 사용자 지정 주소를 유지했어요. 새 엔진의 주소도 함께 지정해 주세요.",
                        param="base_url",
                    )
                merged_data = existing.model_dump(exclude_none=True) if existing else {}
                merged_data.update(override.model_dump(exclude_none=True))
                if "base_url" in merged_data:
                    merged_data["base_url"] = validate_loopback_url(
                        merged_data["base_url"],
                        require_v1_path=(override.backend or backend) == "openai_compat_local",
                    )
                if merged_data:
                    next_profile_overrides[next_profile] = InferenceOverrides.model_validate(
                        merged_data
                    )

        updated = current.model_copy(
            update={
                "model_profile": next_profile,
                "profile_overrides": next_profile_overrides,
            }
        )
        if verified_profile is not None and (
            updated.selection_source == "environment"
            or updated.profile_registry().resolve_profile(config_profile=next_profile)
            != verified_profile
        ):
            raise ValidationDahriError(
                "실행 환경이나 설정이 다른 모델을 지정해 연결을 바꾸지 않았어요.",
                param="chat_model",
            )
        write_default_config(updated, overwrite=True)
        return updated


def update_chat_provider(
    config: DahriConfig, provider: ChatProvider
) -> DahriConfig:
    with _CONFIG_LOCK:
        current = load_config(config.data_dir) if config.config_path.exists() else config
        updated = current.model_copy(update={
            "chat_provider": provider,
            "qwen_features_enabled": provider == "local",
        })
        write_default_config(updated, overwrite=True)
        return updated


def update_governance_config(
    data_dir: Path | str | None = None,
    *,
    w1_managed_roots: list[Path] | None = None,
    w3_diagnostic_roots: list[Path] | None = None,
    organization_mode: OrganizationMode | None = None,
    root_organization_modes: dict[str, OrganizationMode] | None = None,
    soft_organize_default: bool | None = None,
    screenshot_habits_enabled: bool | None = None,
    onboarding_completed: bool | None = None,
) -> DahriConfig:
    """Atomically persist governance settings with bidirectional organization_mode sync."""
    with _CONFIG_LOCK:
        current = load_config(data_dir)
        payload = current.model_dump()
        changed = False
        if w1_managed_roots is not None:
            payload["w1_managed_roots"] = [_expand(p) for p in w1_managed_roots]
            changed = True
        if w3_diagnostic_roots is not None:
            payload["w3_diagnostic_roots"] = [_expand(p) for p in w3_diagnostic_roots]
            changed = True
        if root_organization_modes is not None:
            payload["root_organization_modes"] = {
                os.path.realpath(str(_expand(k))): v
                for k, v in root_organization_modes.items()
            }
            changed = True
        if organization_mode is not None:
            payload["organization_mode"] = organization_mode
            payload["soft_organize_default"] = organization_mode == "tag_in_place"
            changed = True
        elif soft_organize_default is not None:
            if soft_organize_default:
                payload["organization_mode"] = "tag_in_place"
                payload["soft_organize_default"] = True
            else:
                if current.organization_mode == "tag_in_place":
                    payload["organization_mode"] = "move_and_rename"
                payload["soft_organize_default"] = False
            changed = True
        if screenshot_habits_enabled is not None:
            payload["screenshot_habits_enabled"] = screenshot_habits_enabled
            changed = True
        if onboarding_completed is not None:
            payload["onboarding_completed"] = bool(onboarding_completed)
            changed = True
        updated = DahriConfig.model_validate(payload) if changed else current
        write_default_config(updated, overwrite=True)
        return updated


def update_endpoints_config(
    data_dir: Path | str | None = None,
    *,
    omlx_base_url: str | None = None,
    ollama_base_url: str | None = None,
    exclude_port: int = 47821,
) -> DahriConfig:
    """Validate loopback inference endpoints and persist atomically to config.toml."""
    updates: dict[str, Any] = {}
    if omlx_base_url is not None:
        updates["omlx_base_url"] = validate_loopback_url(
            omlx_base_url,
            require_v1_path=True,
            exclude_port=exclude_port,
            param="omlx_base_url",
        )
    if ollama_base_url is not None:
        updates["ollama_base_url"] = validate_loopback_url(
            ollama_base_url,
            require_v1_path=False,
            exclude_port=exclude_port,
            param="ollama_base_url",
        )
    with _CONFIG_LOCK:
        current = load_config(data_dir)
        updated = current.model_copy(update=updates) if updates else current
        write_default_config(updated, overwrite=True)
        return updated


def update_steward_config(
    data_dir: Path | str | None = None,
    *,
    steward: StewardConfig,
) -> DahriConfig:
    """Atomically persist `[steward]` settings into config.toml under _CONFIG_LOCK."""
    validated = StewardConfig.model_validate(steward)
    with _CONFIG_LOCK:
        current = load_config(data_dir)
        updated = current.model_copy(update={"steward": validated})
        write_default_config(updated, overwrite=True)
        return updated


__all__ = [
    "BUDGET_4096",
    "BUDGET_8192",
    "ChatProvider",
    "DEFAULT_CANONICAL_DESTINATION_SUBDIRS",
    "DEFAULT_OLLAMA_BASE_URL",
    "DEFAULT_OMLX_BASE_URL",
    "DahriConfig",
    "DeadlineSpec",
    "InferenceOverrides",
    "ModelProfileRegistry",
    "SacredFences",
    "StewardConfig",
    "chat_model_installed",
    "detect_host_ram_bytes",
    "detect_macos_screenshot_dir",
    "load_config",
    "model_matches_installed",
    "probe_ollama_models",
    "probe_omlx_models",
    "render_config_toml",
    "update_chat_provider",
    "update_endpoints_config",
    "update_governance_config",
    "update_profile_config",
    "update_steward_config",
    "validate_loopback_url",
    "write_default_config",
]
