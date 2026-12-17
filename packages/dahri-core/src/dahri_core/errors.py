"""Canonical 11-code 3-Tier Elm/Rust/Stripe ApiError and DahriError hierarchy."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ApiErrorType = Literal[
    "auth_error",
    "validation_error",
    "policy_error",
    "conflict_error",
    "permission_error",
    "local_inference_error",
    "service_unavailable",
    "internal_error",
]

ApiErrorCode = Literal[
    "E_UNAUTHORIZED",
    "E_CSRF_OR_ORIGIN_FORBIDDEN",
    "E_VALIDATION_ERROR",
    "E_POLICY_DENIED",
    "E_TOCTOU_ANCHOR_DRIFT",
    "E_BATCH_ALREADY_COMMITTING",
    "E_UNDO_CONFLICT",
    "E_MACOS_TCC_DENIED",
    "E_LOCAL_INFERENCE_UNAVAILABLE",
    "E_MOLE_UNAVAILABLE",
    "E_INTERNAL",
]

CANONICAL_ERROR_CODES: tuple[ApiErrorCode, ...] = (
    "E_UNAUTHORIZED",
    "E_CSRF_OR_ORIGIN_FORBIDDEN",
    "E_VALIDATION_ERROR",
    "E_POLICY_DENIED",
    "E_TOCTOU_ANCHOR_DRIFT",
    "E_BATCH_ALREADY_COMMITTING",
    "E_UNDO_CONFLICT",
    "E_MACOS_TCC_DENIED",
    "E_LOCAL_INFERENCE_UNAVAILABLE",
    "E_MOLE_UNAVAILABLE",
    "E_INTERNAL",
)

# Subcode constants carried inside ApiError.details["subcode"]
SUBCODE_INBOX_PATH_CHANGED = "E_INBOX_PATH_CHANGED"
SUBCODE_PATH_COLLISION = "E_PATH_COLLISION"
SUBCODE_UNDO_PATH_COLLISION = "E_UNDO_PATH_COLLISION"
SUBCODE_UNDO_HASH_MISMATCH = "E_UNDO_HASH_MISMATCH"
SUBCODE_NOT_FOUND = "E_NOT_FOUND"
SUBCODE_RECIPE_NONCE_INVALID = "E_RECIPE_NONCE_INVALID"
SUBCODE_RECIPE_PREVIEW_MISMATCH = "E_RECIPE_PREVIEW_MISMATCH"
SUBCODE_RECIPE_ANCHOR_DRIFT = "E_RECIPE_ANCHOR_DRIFT"
SUBCODE_STEWARD_BUSY = "E_STEWARD_BUSY"
SUBCODE_RECIPE_PATHS_REQUIRED = "E_RECIPE_PATHS_REQUIRED"
SUBCODE_RECIPE_PATHS_FORBIDDEN = "E_RECIPE_PATHS_FORBIDDEN"
SUBCODE_INSIGHT_ACTION_INVALID = "E_INSIGHT_ACTION_INVALID"
SUBCODE_RECIPE_UNAVAILABLE = "E_RECIPE_UNAVAILABLE"
SUBCODE_RECIPE_NOT_ALLOWLISTED = "E_RECIPE_NOT_ALLOWLISTED"
SUBCODE_RECIPE_BINARY_UNTRUSTED = "E_RECIPE_BINARY_UNTRUSTED"
SUBCODE_QUARANTINE_BUSY = "E_QUARANTINE_BUSY"
SUBCODE_QUARANTINE_STALE = "E_QUARANTINE_STALE"
SUBCODE_FIRMLINK_ESCAPE = "E_FIRMLINK_ESCAPE"
SUBCODE_ACTIVE_HANDLE = "E_ACTIVE_HANDLE"
SUBCODE_SCAN_PARTIAL = "E_SCAN_PARTIAL"
SUBCODE_SIBLING_BLOCKED = "E_SIBLING_BLOCKED"
SUBCODE_SUDO_HANDOFF_ONLY = "E_SUDO_HANDOFF_ONLY"
SUBCODE_SLIM_SEAL_PROTECTED = "E_SLIM_SEAL_PROTECTED"
SUBCODE_APP_RUNNING = "E_APP_RUNNING"
SUBCODE_TOKEN_INVALID = "E_TOKEN_INVALID"


class ApiError(BaseModel):
    """3-Tier structured error payload (HTTP / CLI / UI SSOT)."""

    model_config = ConfigDict(frozen=True)

    type: ApiErrorType
    code: ApiErrorCode
    message: str
    param: str | None = None
    retryable: bool
    fix_hint: str
    doc_url: str
    details: dict[str, Any] = Field(default_factory=dict)


class DahriError(Exception):
    """Base domain exception translating deterministically into ApiError."""

    error_type: ApiErrorType = "internal_error"
    code: ApiErrorCode = "E_INTERNAL"
    http_status: int = 500
    retryable: bool = False
    default_fix_hint: str = "Inspect local logs and run `dahri doctor --fast` to diagnose."
    doc_url: str = "docs/TROUBLESHOOTING.md#internal"

    def __init__(
        self,
        message: str,
        *,
        param: str | None = None,
        retryable: bool | None = None,
        fix_hint: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.param = param
        self.retryable = self.retryable if retryable is None else retryable
        self.fix_hint = self.default_fix_hint if fix_hint is None else fix_hint
        self.details: dict[str, Any] = dict(details) if details is not None else {}

    def to_api_error(self) -> ApiError:
        return ApiError(
            type=self.error_type,
            code=self.code,
            message=self.message,
            param=self.param,
            retryable=self.retryable,
            fix_hint=self.fix_hint,
            doc_url=self.doc_url,
            details=self.details,
        )


class UnauthorizedError(DahriError):
    error_type = "auth_error"
    code = "E_UNAUTHORIZED"
    http_status = 401
    retryable = False
    default_fix_hint = "Run `dahri ui` to bootstrap a fresh loopback session or supply a valid Bearer token."
    doc_url = "docs/TROUBLESHOOTING.md#6-loopback-ui-auth--csrf-e_unauthorized-e_csrf_or_origin_forbidden"


class CsrfOrOriginForbiddenError(DahriError):
    error_type = "auth_error"
    code = "E_CSRF_OR_ORIGIN_FORBIDDEN"
    http_status = 403
    retryable = False
    default_fix_hint = "Send mutating requests from http://127.0.0.1:47821 with header `X-Dahri-CSRF: 1`."
    doc_url = "docs/TROUBLESHOOTING.md#6-loopback-ui-auth--csrf-e_unauthorized-e_csrf_or_origin_forbidden"


class ValidationDahriError(DahriError):
    error_type = "validation_error"
    code = "E_VALIDATION_ERROR"
    http_status = 400
    retryable = False
    default_fix_hint = "Check the highlighted parameter against Dahri's schema constraints and retry."
    doc_url = "docs/TROUBLESHOOTING.md#5-policy-toctou--undo-conflicts"


class PolicyDeniedError(DahriError):
    error_type = "policy_error"
    code = "E_POLICY_DENIED"
    http_status = 403
    retryable = False
    default_fix_hint = "Verify the path is inside managed scope, outside Sacred Fences, and free of collisions."
    doc_url = "docs/TROUBLESHOOTING.md#5-policy-toctou--undo-conflicts"


class ToctouAnchorDriftError(DahriError):
    error_type = "conflict_error"
    code = "E_TOCTOU_ANCHOR_DRIFT"
    http_status = 409
    retryable = True
    default_fix_hint = "File changed on disk after observation; re-scan and approve a fresh plan."
    doc_url = "docs/TROUBLESHOOTING.md#5-policy-toctou--undo-conflicts"


class BatchAlreadyCommittingError(DahriError):
    error_type = "conflict_error"
    code = "E_BATCH_ALREADY_COMMITTING"
    http_status = 409
    retryable = False
    default_fix_hint = "Wait for the in-flight batch commit to finish and inspect `dahri ledger`."
    doc_url = "docs/TROUBLESHOOTING.md#5-policy-toctou--undo-conflicts"


class UndoConflictError(DahriError):
    error_type = "conflict_error"
    code = "E_UNDO_CONFLICT"
    http_status = 409
    retryable = False
    default_fix_hint = "Inspect modified files or path collisions in `dahri ledger` before manual recovery."
    doc_url = "docs/TROUBLESHOOTING.md#5-policy-toctou--undo-conflicts"


class MacOSTccDeniedError(DahriError):
    error_type = "permission_error"
    code = "E_MACOS_TCC_DENIED"
    http_status = 403
    retryable = False
    default_fix_hint = "Grant Files and Folders access in System Settings -> Privacy & Security and re-sign helper if needed."
    doc_url = "docs/TROUBLESHOOTING.md#2-macos-permissions--codesigning-e_macos_tcc_denied"


class LocalInferenceUnavailableError(DahriError):
    error_type = "local_inference_error"
    code = "E_LOCAL_INFERENCE_UNAVAILABLE"
    http_status = 503
    retryable = True
    default_fix_hint = "Start local oMLX (:8000) or Ollama (:11434); Dahri will never fall back to cloud APIs."
    doc_url = "docs/TROUBLESHOOTING.md#1-local-inference-e_local_inference_unavailable"


class MoleUnavailableError(DahriError):
    error_type = "service_unavailable"
    code = "E_MOLE_UNAVAILABLE"
    http_status = 503
    retryable = True
    default_fix_hint = "Run `dahri doctor --fast` to check native APFS storage permissions and helper status."
    doc_url = "docs/TROUBLESHOOTING.md#4-storage-x-ray--apfs"


class InternalDahriError(DahriError):
    error_type = "internal_error"
    code = "E_INTERNAL"
    http_status = 500
    retryable = False
    default_fix_hint = "Run `dahri doctor --fast` and check stderr trace logs for details."
    doc_url = "docs/TROUBLESHOOTING.md#3-sqlite-wal--sqlite-vec"


__all__ = [
    "ApiError",
    "ApiErrorCode",
    "ApiErrorType",
    "BatchAlreadyCommittingError",
    "CANONICAL_ERROR_CODES",
    "CsrfOrOriginForbiddenError",
    "DahriError",
    "InternalDahriError",
    "LocalInferenceUnavailableError",
    "MacOSTccDeniedError",
    "MoleUnavailableError",
    "PolicyDeniedError",
    "SUBCODE_INBOX_PATH_CHANGED",
    "SUBCODE_INSIGHT_ACTION_INVALID",
    "SUBCODE_NOT_FOUND",
    "SUBCODE_PATH_COLLISION",
    "SUBCODE_QUARANTINE_BUSY",
    "SUBCODE_QUARANTINE_STALE",
    "SUBCODE_RECIPE_ANCHOR_DRIFT",
    "SUBCODE_RECIPE_BINARY_UNTRUSTED",
    "SUBCODE_RECIPE_NONCE_INVALID",
    "SUBCODE_RECIPE_NOT_ALLOWLISTED",
    "SUBCODE_RECIPE_PATHS_FORBIDDEN",
    "SUBCODE_RECIPE_PATHS_REQUIRED",
    "SUBCODE_RECIPE_PREVIEW_MISMATCH",
    "SUBCODE_RECIPE_UNAVAILABLE",
    "SUBCODE_STEWARD_BUSY",
    "SUBCODE_UNDO_HASH_MISMATCH",
    "SUBCODE_UNDO_PATH_COLLISION",
    "ToctouAnchorDriftError",
    "UnauthorizedError",
    "UndoConflictError",
    "ValidationDahriError",
]
