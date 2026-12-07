# SPDX-License-Identifier: LGPL-2.1-or-later
"""Agent and headless automation (Master Plan §15.4-§15.7, FC10).

The surface FoamStudy, FoamAgent and a batch scheduler drive. Almost none of
it is new machinery: `ExecutionMode.DRY_RUN`, `CancellationToken`,
`Confirmation`, `Actor.AGENT`, the capability registry and the revision graph's
single-writer lock were all built earlier and had no caller. This is the caller.

Pure (except `worker`, the one kernel adapter), and that is what makes it
useful before a worker exists: a scheduler can discover what a build permits,
and dry-run a whole batch, without opening a document (§14.5).

**Delivered since the FC10 audit recorded the gaps:**

  * **Job-level atomicity** (§15.7): `JobManager.run(atomic=True)` undoes the
    committed steps of a failed job -- document, semantic state, and revision
    head (`RevisionGraph.rewind`). Opt-in, refused when the document cannot
    undo, and honest about what it cannot retract (files a committed publish
    wrote). `JobResult.atomic` still reports what happened, never asserts.
  * **Diagnostic bundles** (§15.7): a failed `run(bundle_dir=...)` writes the
    job spec, per-step outcomes, journal tail and semantic-state summary as
    files a bug report can carry.
  * **Working-copy isolation** (§3.12): `worker.run_isolated` runs a job
    against a byte-copy of the document in a fresh Facade; the live document
    is untouched by construction. What it is NOT is process isolation --
    the interpreter and kernel are shared, `subprocess` is outside the
    security boundary (§21.1, test_security.py), so an out-of-process worker
    is the HOST's to launch with this module as its entry point.

**Still not delivered, stated here rather than discovered:**

  * **Resource limits** (§15.7): nothing bounds a job's memory or time.
  * **GUI/headless contract equivalence** (FC10 exit criterion 2). That is RG5,
    which is open, and its evidence needs a GUI session to compare against.
"""

import importlib

# D-09: each name loads its module on first use, so importing one submodule
# (the GUI's persistence, at startup) no longer imports the whole surface.
_LAZY = {
    **dict.fromkeys(("CapabilityView", "discover", "summary", "view"), "discovery"),
    **dict.fromkeys(("CadApiError", "ErrorCode"), "errors"),
    "export_step": "handoff",
    "inspect_document": "inspection",
    **dict.fromkeys(("JobError", "JobManager", "JobResult", "JobStep", "StepOutcome"), "job"),
    **dict.fromkeys(("IntentFeature", "ModelIntent", "Planner"), "planner"),
    **dict.fromkeys(("API_VERSION", "ApiRequest", "ApiResponse"), "protocol"),
    "resolve_reference": "references",
    **dict.fromkeys(("SessionClient", "SessionEvent", "SessionServer", "SessionService",
                     "list_active_sessions"), "session"),
}


def __getattr__(name):
    if name not in _LAZY:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module("." + _LAZY[name], __name__), name)
    globals()[name] = value
    return value

__all__ = [
    "API_VERSION",
    "ApiRequest",
    "ApiResponse",
    "CadApiError",
    "CapabilityView",
    "ErrorCode",
    "IntentFeature",
    "JobError",
    "JobManager",
    "JobResult",
    "JobStep",
    "ModelIntent",
    "Planner",
    "SessionClient",
    "SessionEvent",
    "SessionServer",
    "SessionService",
    "StepOutcome",
    "discover",
    "export_step",
    "inspect_document",
    "list_active_sessions",
    "resolve_reference",
    "summary",
    "view",
]
