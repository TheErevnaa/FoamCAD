# SPDX-License-Identifier: LGPL-2.1-or-later
"""The §18.5 design-point plan, as command envelopes (Master Plan §18.5, §15.3).

§18.5's workflow, line by line, and where each line lands:

    FoamStudy selects design point       -> study/schedule.py
    FoamCAD sets geometry parameters     -\\
    Recompute geometry                    |- PARAM.REGENERATE (one command:
    Remap surfaces and volumes           -/   set, rebuild and reconcile are
                                              one transaction, §14.3)
    Rebuild/validate fluid domain        -> the caller's domain steps, then
                                            SEM.VALIDATE
    Reject ambiguous or invalid point    -> PUB.VALIDATE_PACKAGE, and the job
                                            stopping (study/runner.py)
    Publish valid geometry revision      -> PUB.PUBLISH_PACKAGE
    mesher / solver / report generator   -> not FoamCAD's, and not simulated
                                            here (see Test/*_test_*.py doubles)

**Ordering is the safety property, not a preference.** Publication is the last
step and the job stops at the first step that does not commit (`JobManager.run`,
§20.4), so a point whose names did not survive reconciliation, or whose package
did not validate, cannot physically reach `PUB.PUBLISH_PACKAGE`. FC8 exit
criterion 3 -- "invalid variants never reach the mesher" -- is therefore a
consequence of the plan's shape rather than a check somebody remembered to
write. The runner re-measures it anyway, because a structural guarantee that is
never observed is a comment.

Every step is a command ID and a parameter mapping. Nothing here can carry
code, which is §21.1's "no unrestricted Python in production automation" being
true of the surface rather than of a setting (FC10 exit criterion 3).

Pure.
"""

from __future__ import annotations

import posixpath

from ..agent.job import JobStep
from ..facade.envelope import Quantity
from .schedule import DesignPoint
from .space import DesignSpace

#: The commands a default design-point plan uses, in order. Named so a caller
#: can check them against capability discovery (§15.6) before a study starts,
#: rather than finding out at point 41 of 60.
PLAN_OPERATIONS: tuple[str, ...] = (
    "PARAM.REGENERATE",
    "SEM.VALIDATE",
    "PUB.VALIDATE_PACKAGE",
    "PUB.PUBLISH_PACKAGE",
)


def encode_values(space: DesignSpace, point: DesignPoint) -> dict:
    """Design values as `PARAM.REGENERATE` expects them.

    A dimensional variable becomes a `Quantity` carrying the unit the study
    contract declared. Contract A.3 forbids a bare number in a dimensional
    parameter, and the reason is not pedantry: a unit bug reaches geometry as a
    plausible-looking wrong answer and survives all the way into a report.

    A count, a flag, or a category has no unit and is passed through -- the
    same distinction the Facade itself draws when it rejects bare floats but
    accepts ints.
    """
    encoded = {}
    for name, value in point.values.items():
        variable = space.get(name)
        if variable.unit and isinstance(value, (int, float)) and not isinstance(value, bool):
            encoded[name] = Quantity(float(value), variable.unit)
        else:
            encoded[name] = value
    return encoded


def package_dir(output_root: str, point: DesignPoint) -> str:
    """Where this point's package goes: one directory per point, by point ID.

    By content ID rather than by ordinal, so two studies that scheduled the
    same point write to the same place and a stale directory from a renumbered
    schedule cannot be mistaken for the current point's output.
    """
    return posixpath.join(str(output_root).replace("\\", "/"), point.point_id)


def design_point_plan(
    point: DesignPoint,
    *,
    space: DesignSpace,
    output_root: str = "",
    domain_steps=(),
    publish: bool = True,
    validate_names: bool = True,
) -> list:
    """The command sequence for one design point (§18.5).

    `domain_steps` is where a study inserts §18.5's "rebuild/validate fluid
    domain": the CFD commands that rebuild an enclosure or re-extract a fluid
    volume for the new geometry. They are the caller's because only the caller
    knows the model; they run after the parameters land and before validation,
    which is the only order in which validating means anything.

    `publish=False` produces a plan that regenerates and validates without
    writing a package -- what a screening DOE wants, where most points exist
    only to be compared.
    """
    if publish and not output_root:
        raise ValueError(
            "a publishing plan needs an output_root; a package with nowhere "
            "to go is a point that will fail at its last step after doing all "
            "the work"
        )

    steps = [
        JobStep(
            "PARAM.REGENERATE",
            {"values": encode_values(space, point)},
            note=f"design point {point.point_id} ({point.index})",
        )
    ]

    for step in domain_steps:
        steps.append(step)

    if validate_names:
        steps.append(
            JobStep("SEM.VALIDATE", {}, note="§18.5: remap and validate names")
        )

    steps.append(
        JobStep(
            "PUB.VALIDATE_PACKAGE",
            {},
            note="Contract E.4: the gate an invalid variant does not pass",
        )
    )

    if publish:
        steps.append(
            JobStep(
                "PUB.PUBLISH_PACKAGE",
                {"output_dir": package_dir(output_root, point)},
                note="§18.5: publish valid geometry revision -- last, always",
            )
        )

    return steps
