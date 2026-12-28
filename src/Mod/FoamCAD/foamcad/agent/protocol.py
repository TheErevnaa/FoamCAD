# SPDX-License-Identifier: LGPL-2.1-or-later
"""Versioned public request and response protocol contract (Master Plan §4).

API version: 2026-09-17.
Normative schemas for all FoamCAD agent access methods (Named Pipe IPC, MCP, and CLI).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping

from .codec import decode, encode
from .errors import CadApiError, ErrorCode


API_VERSION = "2026-09-17"


@dataclass
class ApiRequest:
    """Standardized mutation or query request envelope (§4)."""

    operation_id: str
    params: dict[str, Any] = field(default_factory=dict)
    expected_revision: str = ""
    request_id: str = ""
    session_id: str = ""
    document_id: str = ""
    api_version: str = API_VERSION
    mode: str = "execute"  # "execute" | "dry_run" | "preview_only"
    #: Recorded-step label and model group (plan 2.1); not part of the receipt fingerprint.
    note: str = ""
    group: str | None = None
    #: BUG-5244: seconds each shown step is held, for this request only (None: the person's setting); not part of
    #: the receipt fingerprint.
    show_steps_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "api_version": self.api_version,
            "session_id": self.session_id,
            "document_id": self.document_id,
            "operation_id": self.operation_id,
            "expected_revision": self.expected_revision,
            "request_id": self.request_id,
            "mode": self.mode,
            "params": encode(self.params),
        }
        if self.note:
            payload["note"] = self.note
        if self.group is not None:
            payload["group"] = self.group
        if self.show_steps_seconds is not None:
            payload["show_steps_seconds"] = self.show_steps_seconds
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ApiRequest:
        params = decode(data.get("params", {}))
        return cls(
            operation_id=str(data.get("operation_id", "")),
            params=params if isinstance(params, dict) else {},
            expected_revision=str(data.get("expected_revision", "")),
            request_id=str(data.get("request_id", "")),
            session_id=str(data.get("session_id", "")),
            document_id=str(data.get("document_id", "")),
            api_version=str(data.get("api_version", API_VERSION)),
            mode=str(data.get("mode", "execute")),
            note=str(data.get("note") or ""),
            group=None if data.get("group") is None else str(data["group"]),
            show_steps_seconds=data.get("show_steps_seconds"),
        )


@dataclass
class ApiResponse:
    """Standardized result envelope across all access methods (§4)."""

    status: str  # "COMMITTED" | "REQUIRES_REVIEW" | "ROLLED_BACK" | "FAILED" | "CANCELLED"
    operation_id: str
    ok: bool = True
    before_revision: str = ""
    after_revision: str = ""
    created: list[dict[str, Any]] = field(default_factory=list)
    modified: list[dict[str, Any]] = field(default_factory=list)
    deleted: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    artifacts: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_id: str = ""
    receipt_id: str = ""
    message: str = ""
    api_version: str = API_VERSION
    #: Seconds per phase (SM-03): the facade's phases plus history_s, the recipe recording.
    timings: dict[str, float] = field(default_factory=dict)
    #: PLAN-022 R4: the structured error of a failed request (agent/step_errors.py); step_id is the request id.
    error: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_version": self.api_version,
            "ok": self.ok,
            "status": self.status,
            "operation_id": self.operation_id,
            "before_revision": self.before_revision,
            "after_revision": self.after_revision,
            "created": self.created,
            "modified": self.modified,
            "deleted": self.deleted,
            "warnings": self.warnings,
            "errors": self.errors,
            "artifacts": self.artifacts,
            "checkpoint_id": self.checkpoint_id,
            "receipt_id": self.receipt_id,
            "message": self.message,
            "timings": self.timings,
            **({"error": self.error} if self.error is not None else {}),
        }

    @classmethod
    def from_error(
        cls,
        operation_id: str,
        error: CadApiError | Exception,
        *,
        revision: str = "",
        request_id: str = "",
        request: Any = None,
    ) -> ApiResponse:
        err_dict = (
            error.to_dict()
            if isinstance(error, CadApiError)
            else {
                "code": ErrorCode.INTERNAL_FAILURE.value,
                "message": str(error),
                "retryable": False,
            }
        )
        from .step_errors import call_error  # noqa: PLC0415

        # BUG-2818: the request's own keys and parameters, so parameters/inputs name what the refusal is about
        args = ({"params": request.params if isinstance(request.params, dict) else {},
                 "expected_revision": request.expected_revision, "request_id": request.request_id}
                if request is not None else None)
        block = call_error(err_dict, error, args)
        block.update(step_id=block["step_id"] or request_id or operation_id, kind=block["kind"] or operation_id)
        return cls(
            status="FAILED",
            operation_id=operation_id,
            ok=False,
            before_revision=revision,
            after_revision=revision,
            errors=[err_dict],
            receipt_id=request_id,
            message=str(error),
            error=block,
        )
