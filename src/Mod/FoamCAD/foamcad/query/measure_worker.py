# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2653: a query's shape measurements, taken in a preview worker instead of on the GUI thread.

The GUI writes each body's shape (``exportBinary``) and its change stamp into a ``shape_measure`` request;
the worker reads them back and answers the same ``shape_summary`` / ``face_rows`` records the read models
would have computed in place. Read-only: no document, no facade, no mutation.
"""
from __future__ import annotations

import json
from typing import Any, Callable

from .read_models import face_rows, shape_summary


def density_key(density: float) -> str:
    """BUG-2658: how a record's ``mass`` table names one density (kg/m3)."""
    return repr(float(density))


def measure_shape(shape: Any, densities: Any = (), summary: bool = True) -> dict:
    """The records `ReadModels` asks a measurements provider for, as JSON-safe data: ``summary`` and ``faces``
    (unless *summary* is False) and ``mass``, the mass properties at each of *densities* (BUG-2658)."""
    record = {"summary": shape_summary(shape), "faces": face_rows(shape)} if summary else {}
    if densities:
        from ..cad.handlers import _mass_properties  # noqa: PLC0415 - the read model's own computation

        record["mass"] = {density_key(rho): _mass_properties(shape, float(rho)) for rho in densities}
    # Round-tripped exactly as the worker answer is, so a provider hands back what a direct
    # computation would produce after the same encoding (tuples -> lists, no NaN).
    return json.loads(json.dumps(record, allow_nan=False))


def measure(request: dict, load: Callable[[str], Any]) -> dict:
    """Answer a ``shape_measure`` request: ``{"bodies": [{"stamp", "path", "summary"?, "densities"?}], "tag"}``.

    *load* reads one exported shape file (the worker passes ``Part.Shape().importBinary``; the kernel's query
    package stays off the CAD runtime, 3.2 adapter boundary)."""
    measured, errors = {}, {}
    for body in request.get("bodies", ()):
        stamp = str(body.get("stamp"))
        try:
            measured[stamp] = measure_shape(load(str(body["path"])), body.get("densities", ()),
                                            body.get("summary", True))
        except Exception as exc:  # noqa: BLE001 - one body that cannot be read is measured on the GUI
            errors[stamp] = str(exc)[:300]
    return {"status": "PLANNED", "kind": "shape_measure", "measured": measured, "errors": errors,
            "tag": request.get("tag"), "artifacts": []}
