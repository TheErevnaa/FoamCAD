# SPDX-License-Identifier: LGPL-2.1-or-later
"""Standardized public error classification and structured errors (Master Plan §4).

Standard error codes required by §4:
- INVALID_INPUT: Malformed arguments, missing parameters, invalid units.
- UNSUPPORTED_OPERATION: Operation outside capability registry or outside CAD scope (e.g. meshing/solving).
- AMBIGUOUS_REFERENCE: Face/edge/body query matches multiple candidates without a unique match.
- MISSING_REFERENCE: Referenced topological or named entity does not exist or has been deleted.
- STALE_REVISION: Expected document revision does not match the active document head.
- INVALID_GEOMETRY: Kernel returned null, self-intersecting, non-solid or non-manifold shape.
- SEMANTIC_REVIEW_PENDING: The command committed, but the revision has blocking semantic findings
  and needs review (§12.15/§12.16). The message says which findings pre-date the command.
- BUSY_DOCUMENT: Another mutation is actively running on the CAD document owner thread.
- CANCELLATION_REQUESTED: Cooperative cancellation has been requested.
- CANCELLATION_COMPLETE: Operation safely terminated at an undoable boundary.
- EXPORT_FAILURE: STEP export or handoff validation/round-trip check failed, or a document save failed.
- INTERNAL_FAILURE: Uncaught kernel or runtime failure.

PLAN-022 R4 domain codes name what failed in the model (`agent/step_errors.py` classifies a failed step into one;
`DOMAIN_CODES` describes each). Codes are only ever added: changing or removing one is a breaking change.
"""

from __future__ import annotations

from enum import Enum
from typing import Any


class ErrorCode(str, Enum):
    """Standardized machine-readable error codes across all FoamCAD access methods (§4)."""

    INVALID_INPUT = "INVALID_INPUT"
    UNSUPPORTED_OPERATION = "UNSUPPORTED_OPERATION"
    AMBIGUOUS_REFERENCE = "AMBIGUOUS_REFERENCE"
    MISSING_REFERENCE = "MISSING_REFERENCE"
    STALE_REVISION = "STALE_REVISION"
    INVALID_GEOMETRY = "INVALID_GEOMETRY"
    SEMANTIC_REVIEW_PENDING = "SEMANTIC_REVIEW_PENDING"
    BUSY_DOCUMENT = "BUSY_DOCUMENT"
    CANCELLATION_REQUESTED = "CANCELLATION_REQUESTED"
    CANCELLATION_COMPLETE = "CANCELLATION_COMPLETE"
    EXPORT_FAILURE = "EXPORT_FAILURE"
    INTERNAL_FAILURE = "INTERNAL_FAILURE"
    # PLAN-022 R4: domain codes of a failed workflow step (see DOMAIN_CODES).
    LOFT_SECTIONS_INCOMPATIBLE = "LOFT_SECTIONS_INCOMPATIBLE"
    LOFT_SECTION_DEGENERATE = "LOFT_SECTION_DEGENERATE"
    LOFT_SECTION_SELF_INTERSECTING = "LOFT_SECTION_SELF_INTERSECTING"
    LOFT_STATION_SPACING = "LOFT_STATION_SPACING"
    LOFT_FAILED = "LOFT_FAILED"
    BOOLEAN_EMPTY_RESULT = "BOOLEAN_EMPTY_RESULT"
    BOOLEAN_REMOVES_BODY = "BOOLEAN_REMOVES_BODY"
    BOOLEAN_VOLUME_LOSS = "BOOLEAN_VOLUME_LOSS"
    FILLET_RADIUS_TOO_LARGE = "FILLET_RADIUS_TOO_LARGE"
    CHAMFER_SIZE_TOO_LARGE = "CHAMFER_SIZE_TOO_LARGE"
    PARAM_OUT_OF_RANGE = "PARAM_OUT_OF_RANGE"
    KERNEL_FAILURE = "KERNEL_FAILURE"
    # BUG-2721: the headless MCP server's kernel process died in a call (Host/mcp_supervisor.py).
    KERNEL_CRASH = "KERNEL_CRASH"


#: Every code a failing MCP result can carry, with its meaning: the published list (Host/MCP-WORKFLOW.md,
#: "Error codes"). A test keeps it equal to ErrorCode.
DOMAIN_CODES: dict[str, str] = {
    "INVALID_INPUT": "A parameter is malformed, missing, of the wrong unit or refused by the operation",
    "UNSUPPORTED_OPERATION": "The operation is not registered, not allowed here, or outside FoamCAD's CAD scope",
    "AMBIGUOUS_REFERENCE": "A face/edge/body query matches more than one candidate",
    "MISSING_REFERENCE": "A named object, face, edge, parameter or step output does not exist",
    "STALE_REVISION": "expected_revision (or the recipe's workflow version) is not the document's current one",
    "INVALID_GEOMETRY": "The operation produced, or was refused for, invalid geometry (no more specific code applies)",
    "SEMANTIC_REVIEW_PENDING": "The command committed, but the revision has blocking semantic findings to review",
    "BUSY_DOCUMENT": "Another mutation is running on the document; retry",
    "CANCELLATION_REQUESTED": "Cancellation was requested; retry",
    "CANCELLATION_COMPLETE": "The operation was cancelled at a safe boundary; nothing was applied",
    "EXPORT_FAILURE": "An export, its validation or a document save failed",
    "INTERNAL_FAILURE": "An unexpected runtime failure",
    "LOFT_SECTIONS_INCOMPATIBLE": "Loft sections cannot be lofted together: open and closed sections mixed, or a "
                                  "point section between other sections",
    "LOFT_SECTION_DEGENERATE": "A loft section has a zero-length edge or no size (e.g. a corner radius of half the "
                               "side leaves a zero-length straight edge)",
    "LOFT_SECTION_SELF_INTERSECTING": "A closed loft section crosses itself",
    "LOFT_STATION_SPACING": "Neighbouring loft sections lie at the same station or out of order (zero or negative "
                            "spacing along the loft's path), or two curves of a guided loft touch or cross",
    "LOFT_FAILED": "The kernel could not build the loft from sections that passed the pre-checks, or built it "
                   "folded through itself",
    "BOOLEAN_EMPTY_RESULT": "A fuse or common produced no solid; the operands do not overlap as expected",
    "BOOLEAN_REMOVES_BODY": "A cut removed the whole base body (the tool encloses it)",
    "BOOLEAN_VOLUME_LOSS": "A boolean result lost an operand's volume and could not be repaired",
    "FILLET_RADIUS_TOO_LARGE": "A fillet radius is too large for the selected edges and their faces",
    "CHAMFER_SIZE_TOO_LARGE": "A chamfer size is too large for the selected edges and their faces",
    "PARAM_OUT_OF_RANGE": "A parameter value is below its minimum or above its maximum",
    "KERNEL_FAILURE": "The geometry kernel refused the operation; `kernel` carries its message",
    "KERNEL_CRASH": "The kernel process of the headless MCP server crashed in this call and was restarted; the "
                    "document is back at the state before the call (see `details`); retry",
}


# Whether repeating the identical request is safe and may succeed without input changes.
_RETRYABLE_CODES: frozenset[ErrorCode] = frozenset(
    {
        ErrorCode.BUSY_DOCUMENT,
        ErrorCode.CANCELLATION_REQUESTED,
        ErrorCode.KERNEL_CRASH,
    }
)


class CadApiError(Exception):
    """Structured error returned by the FoamCAD CAD API and Session Service."""

    def __init__(
        self,
        code: ErrorCode | str,
        message: str,
        *,
        retryable: bool | None = None,
        details: dict[str, Any] | None = None,
        candidates: list[Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = ErrorCode(code) if isinstance(code, str) else code
        self.message = str(message)
        self.retryable = (
            retryable if retryable is not None else (self.code in _RETRYABLE_CODES)
        )
        self.details = dict(details) if details is not None else {}
        if candidates is not None:
            self.details["candidates"] = candidates

    def to_dict(self) -> dict[str, Any]:
        """Serializable structured error dictionary (§4)."""
        result: dict[str, Any] = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.details:
            result["details"] = self.details
        return result

    def __repr__(self) -> str:
        return f"CadApiError({self.code.value!r}, {self.message!r}, retryable={self.retryable})"


class StaleRevision(CadApiError, ValueError):
    """STALE_REVISION (PLAN-022 R4): an expected revision that is not the document's head.

    A ValueError as well, so callers that caught the plain ValueError these refusals used to be keep working."""

    def __init__(self, message: str, **details: Any) -> None:
        CadApiError.__init__(self, ErrorCode.STALE_REVISION, message, details=details or None)
