# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 4-D (BUG-3008): ``CAD.SKETCH.CONSTRAINT.AUTO``, the model effect of the Auto Constraints button.

FoamCAD_SketchAutoConstraints switches the Sketcher's auto constraints while drawing: with it on, endpoints drawn on
endpoints become coincident and near-axis lines horizontal or vertical. An agent does not draw with the mouse, so
the typed route adds those same constraints to geometry already in the sketch, with the Sketcher's own detectors
(``detectMissingPointOnPointConstraints`` / ``detectMissingVerticalHorizontalConstraints`` /
``detectMissingEqualityConstraints``) inside tolerances the caller sets.
"""

from __future__ import annotations

import math

from ..facade.dispatch import HandlerContext
from ..facade.params import input_error
from .handlers import GeometryError
from .sketch_edit import _finish
from .sketch_operations import _sketch
from .units import to_deg, to_mm

#: What the detectors add; the button's drawing-time set is coincident + horizontal_vertical (the default).
AUTO_KINDS = ("coincident", "horizontal_vertical", "equal")


def auto_constrain(ctx: HandlerContext) -> None:
    """CAD.SKETCH.CONSTRAINT.AUTO: add the missing ``kinds`` of constraint to ``sketch``; a sketch with nothing
    missing is refused rather than reported as a change."""
    sketch = _sketch(ctx)
    params = ctx.command.params
    raw = params.get("kinds", ["coincident", "horizontal_vertical"])
    kinds = [raw] if isinstance(raw, str) else list(raw or ())
    bad = [k for k in kinds if k not in AUTO_KINDS]
    if not kinds or bad:
        raise input_error(GeometryError(f"kinds must be some of {', '.join(AUTO_KINDS)}; got {raw!r}"))
    tolerance = to_mm(params["tolerance"]) if "tolerance" in params else 0.001
    angle = to_deg(params["angle_tolerance"]) if "angle_tolerance" in params else 1.0
    if not tolerance > 0 or not 0 < angle < 45:
        raise input_error(GeometryError("tolerance must be positive and angle_tolerance between 0 and 45 deg"))
    construction = params.get("include_construction", True)
    if not isinstance(construction, bool):
        raise input_error(GeometryError("include_construction must be true or false"))
    before = len(sketch.Constraints)
    found = {}
    if "coincident" in kinds:
        found["coincident"] = int(sketch.detectMissingPointOnPointConstraints(tolerance, construction))
        if found["coincident"]:
            sketch.makeMissingPointOnPointCoincident(True)
    if "horizontal_vertical" in kinds:
        found["horizontal_vertical"] = int(sketch.detectMissingVerticalHorizontalConstraints(math.radians(angle)))
        if found["horizontal_vertical"]:
            sketch.makeMissingVerticalHorizontal(True)
    if "equal" in kinds:
        found["equal"] = int(sketch.detectMissingEqualityConstraints(tolerance))
        if found["equal"]:
            sketch.makeMissingEquality(True)
    added = len(sketch.Constraints) - before
    if added <= 0:
        raise GeometryError(f"CAD.SKETCH.CONSTRAINT.AUTO: {sketch.Name} has no missing {', '.join(kinds)} "
                            f"constraints within {tolerance:g} mm / {angle:g} deg; nothing was added")
    _finish(ctx, sketch, "sketch_auto_constraints", kinds=kinds, detected=found, added=added,
            constraints=list(range(before, len(sketch.Constraints))))


SKETCH_AUTO_HANDLERS = {"CAD.SKETCH.CONSTRAINT.AUTO": auto_constrain}
