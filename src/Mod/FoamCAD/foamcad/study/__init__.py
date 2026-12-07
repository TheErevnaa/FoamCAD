# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamStudy contract: design variables, scheduling, isolation, results (18.5).

FoamCAD's half of the parametric-study contract. FoamStudy owns design
variables "across products", DOE and optimization (2.3); FoamCAD owns the
geometry, the semantic identity, and the answer to "may this design point be
published?".

Four modules, matching the order a study actually happens in:

    space      what may vary, and which variables are dangerous -- a variable
               that may change topology or invalidate names is flagged when it
               is declared, not discovered when a point fails
    schedule   design points, deduplicated, with refusals recorded rather than
               dropped: a point refused by screening is a result, and a study
               that silently ran 11 of 12 points has lied about its coverage
    plan       what one point does, including where its package lands
    result     what happened, with the provenance chain a report generator needs

**The isolation rule is the load-bearing one.** 3.12: design points "shall run
on child revisions or isolated working copies", and a worker "shall either
publish a validated result atomically or discard the failed copy without
changing the parent revision". `StudyResult.all_parents_untouched` exists so a
study can be *asked* whether that held, rather than assumed to have held.

**FC8's blocking rule is the other.** "Critical boundary names remain valid or
block the failed design point", and "invalid variants never reach the mesher". A
blocked point is a normal, expected outcome -- not an error -- and it must
still be reported, because a study that quietly dropped its blocked points
would present a partial sweep as a complete one.

Downstream consumers here are TEST DOUBLES. Real mesher, solver, study-driver
and report-generator integration is not claimed: `StudyResult.double_backed`
marks any result whose consumers were doubles, so no artifact this produces can
later be mistaken for real downstream evidence.

Pure Python: no kernel import, so the contract is testable on a bare
interpreter and runs in a Worker (19.5).
"""

from __future__ import annotations

from .plan import design_point_plan, encode_values, package_dir
from .result import (
    PointResult,
    PointStatus,
    ResultError,
    StudyResult,
    provenance_chain,
)
from .schedule import (
    DesignPoint,
    RefusedPoint,
    Schedule,
    explicit,
    full_factorial,
    point_id,
    schedule,
    sweep,
)
from .space import DesignSpace, DesignVariable, StudyError, VariableKind

__all__ = [
    "DesignPoint",
    "DesignSpace",
    "DesignVariable",
    "PointResult",
    "PointStatus",
    "RefusedPoint",
    "ResultError",
    "Schedule",
    "StudyError",
    "StudyResult",
    "VariableKind",
    "design_point_plan",
    "encode_values",
    "explicit",
    "full_factorial",
    "package_dir",
    "point_id",
    "provenance_chain",
    "schedule",
    "sweep",
]
